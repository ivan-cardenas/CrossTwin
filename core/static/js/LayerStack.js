/**
 * Layer stack: the database layers of the current map view drawn as an
 * exploded pile of glass discs.
 *
 *  - Overall stack: one disc per layer group (Config.js::LAYER_STACK_GROUPS).
 *  - Group stack: one disc per layer of the chosen group.
 *
 * Each disc is a transparent snapshot of its layers over the view. They are
 * rendered one after another by a short-lived offscreen Mapbox map with a
 * blank style (own WebGL context, destroyed afterwards, so the visible map is
 * never touched), from the same GeoJSON / raster-tile endpoints and style
 * definitions the map uses, then stacked with CSS 3D transforms. The pile is
 * orbited by dragging, zoomed with the wheel; spacing is a slider.
 * Nothing is stored.
 */
(function () {
  const SNAPSHOT_PX = 1024;          // square offscreen map, CSS px
  const IDLE_TIMEOUT_MS = 20000;     // give up on one disc after this
  const DEFAULT_GAP_PX = 90;         // spacing between discs when exploded
  const DRAG_DEG_PER_PX = 0.4;       // orbit speed
  const KEY_STEP_DEG = 5;
  const TILT_MIN = 0, TILT_MAX = 85; // 0 = looking straight down
  const ZOOM_MIN = 0.4, ZOOM_MAX = 3;
  const WHEEL_ZOOM_RATE = 0.0012;
  const DEFAULT_RASTER_OPACITY = 0.7;
  const VIEWS = {                    // camera presets: rotation, tilt (deg)
    iso:  { rot: -38, tilt: 58 },
    top:  { rot: 0,   tilt: 0 },
    side: { rot: 0,   tilt: 80 },
  };
  // Style layers a blank offscreen map can draw (no glyphs, sprites or models).
  const DRAWABLE = new Set(['fill', 'line', 'circle', 'fill-extrusion']);
  const DRAW_ORDER = { raster: 0, polygon: 1, line: 2, point: 3 };

  const GROUP_ORDER_KEY = 'crosstwin_stack_group_order';  // lens ids, bottom to top

  let discs = [];                    // [{def, url, el}], bottom to top
  let shownChoice = 'all';           // the select's value the discs were made for
  let runId = 0;                     // a newer capture supersedes an older one
  const view = { rot: VIEWS.iso.rot, tilt: VIEWS.iso.tilt, zoom: 1 };

  const $ = id => document.getElementById(id);

  function setStatus(text, isError) {
    const el = $('layerstack-status');
    if (!el) return;
    el.textContent = text || '';
    el.classList.toggle('is-error', !!isError);
  }

  const esc = s => String(s).replace(/[&<>"']/g, c =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  // ── What goes on which disc ────────────────────────────────────────────

  function kindOf(cfg) {
    if (cfg.layer_type === 'raster') return 'raster';
    return cfg.geometry_type === 'point' ? 'point' : cfg.geometry_type === 'line' ? 'line' : 'polygon';
  }

  /** Catalog layers a stack can draw: vector (even with no rows yet) and rasters, not WMS. */
  function drawable(cfg) {
    if (cfg.layer_type === 'raster') return true;
    if (cfg.layer_type === 'wms') return false;
    return !!cfg.url;
  }

  /**
   * Layers bottom to top: the user's saved order (LayerOrder.js, shared with
   * the layers panel) once they have set one, else raster, polygon, line, point.
   */
  function sortForDrawing(layers) {
    if (LayerOrder.hasSaved(layers.map(l => l.key))) return LayerOrder.sortTopFirst(layers).reverse();
    return [...layers].sort((a, b) => DRAW_ORDER[kindOf(a)] - DRAW_ORDER[kindOf(b)]);
  }

  function savedGroupOrder() {
    try {
      const v = JSON.parse(localStorage.getItem(GROUP_ORDER_KEY));
      return Array.isArray(v) ? v : [];
    } catch (e) { return []; }
  }

  function saveGroupOrder(idsBottomFirst) {
    try { localStorage.setItem(GROUP_ORDER_KEY, JSON.stringify(idsBottomFirst)); } catch (e) { /* private mode */ }
  }

  /** [{id, name, color, layers}] for each lens group that has drawable layers, bottom to top. */
  function groups() {
    const saved = savedGroupOrder();
    const rank = g => { const i = saved.indexOf(g.id); return i < 0 ? Infinity : i; };
    const list = LAYER_STACK_GROUPS.map(g => {
      const lens = LENSES[g.lens];
      if (!lens) return null;
      const apps = lens.apps.filter(a => g.lens === 'administrative' || a !== 'administrative');
      const layers = availableLayers.filter(l => apps.includes(l.app_label) && drawable(l));
      return layers.length ? { id: g.lens, name: lens.label, color: g.color, layers } : null;
    }).filter(Boolean);
    return list.map((g, i) => ({ g, i })).sort((a, b) => (rank(a.g) - rank(b.g)) || a.i - b.i).map(x => x.g);
  }

  /** Discs (bottom to top) for the select's value: 'all' or a group id. */
  function planDiscs(choice) {
    const all = groups();
    if (choice === 'all') {
      return { discs: all.map(g => ({ ...g, layers: sortForDrawing(g.layers) })), more: 0 };
    }
    const g = all.find(x => x.id === choice);
    if (!g) return { discs: [], more: 0 };
    // A layer known to be empty gets no disc of its own (the overall stack keeps empty groups).
    const layers = sortForDrawing(g.layers).filter(l => Number(l.count) !== 0);
    return {
      // The topmost layers when there are more than fit.
      discs: layers.slice(-LAYER_STACK_MAX_DISCS).map(l => ({
        id: l.key, name: l.display_name, color: l.color || g.color, layers: [l],
      })),
      more: Math.max(0, layers.length - LAYER_STACK_MAX_DISCS),
    };
  }

  function fillSelect() {
    const sel = $('layerstack-group');
    const keep = sel.value || 'all';
    sel.innerHTML = '<option value="all">All groups</option>'
      + groups().map(g => `<option value="${esc(g.id)}">${esc(g.name)}</option>`).join('');
    sel.value = [...sel.options].some(o => o.value === keep) ? keep : 'all';
  }

  // ── Data: the same endpoints the map layers use ────────────────────────

  async function fetchJson(url) {
    const resp = await fetch(url);
    if (!resp.ok) throw new Error(`${url}: ${resp.statusText || resp.status}`);
    return resp.json();
  }

  async function fetchLayer(cfg, query) {
    if (cfg.layer_type === 'raster') {
      const id = cfg.raster_id ? `?id=${cfg.raster_id}` : '';
      const base = `/map/raster/${cfg.app_label}/${cfg.model_name}`;
      const [tiles, info] = await Promise.all([fetchJson(`${base}/tiles/${id}`), fetchJson(`${base}/info/${id}`)]);
      return { tiles, info };
    }
    return { geojson: await fetchJson(`${cfg.url}?${query}`) };
  }

  /** key -> data, or null for a layer that failed. Batches of LAYER_STACK_FETCH_BATCH. */
  async function fetchAll(cfgs, myRun) {
    const query = viewportQuery();
    const out = new Map();
    for (let i = 0; i < cfgs.length; i += LAYER_STACK_FETCH_BATCH) {
      if (myRun !== runId) return out;
      setStatus(`Loading layers ${Math.min(i + LAYER_STACK_FETCH_BATCH, cfgs.length)}/${cfgs.length}…`);
      await Promise.all(cfgs.slice(i, i + LAYER_STACK_FETCH_BATCH).map(async cfg => {
        try { out.set(cfg.key, await fetchLayer(cfg, query)); }
        catch (e) { console.warn(`Layer stack: ${cfg.key} skipped`, e); out.set(cfg.key, null); }
      }));
    }
    return out;
  }

  // ── Offscreen rendering ────────────────────────────────────────────────

  /** The map's own style layers, cut down to what a blank map can draw; flat. */
  function vectorStyleLayers(cfg) {
    const defs = (cfg.style_layers || []).filter(d => DRAWABLE.has(d.type)).map(d => {
      if (d.type !== 'fill-extrusion') return { type: d.type, paint: d.paint || {}, layout: d.layout || {}, filter: d.filter };
      const p = d.paint || {};   // seen from above, an extrusion is its roof colour
      return { type: 'fill', filter: d.filter, layout: {},
               paint: { 'fill-color': p['fill-extrusion-color'] || cfg.color || '#888',
                        'fill-opacity': p['fill-extrusion-opacity'] ?? 0.8 } };
    });
    if (defs.length) return defs;
    const c = cfg.color || '#888';
    if (cfg.geometry_type === 'point') {
      return [{ type: 'circle', paint: { 'circle-radius': 4, 'circle-color': c,
                                          'circle-stroke-width': 1, 'circle-stroke-color': '#fff' } }];
    }
    if (cfg.geometry_type === 'line') return [{ type: 'line', paint: { 'line-color': c, 'line-width': 2 } }];
    return [{ type: 'fill', paint: { 'fill-color': c, 'fill-opacity': 0.45 } },
            { type: 'line', paint: { 'line-color': c, 'line-width': 1 } }];
  }

  /** Add one catalog layer to the offscreen map; returns its style-layer ids ([] if nothing to draw). */
  function addToOffscreen(off, cfg, data) {
    const src = `ls-src-${cfg.key}`;
    if (cfg.layer_type === 'raster') {
      const { tiles, info } = data;
      off.addSource(src, { type: 'raster', tiles: [tiles.tile_url], tileSize: 256,
                           bounds: info.bounds, minzoom: info.minzoom, maxzoom: info.maxzoom });
      const id = `${src}-0`;
      off.addLayer({ id, source: src, type: 'raster',
                     paint: { 'raster-opacity': cfg.opacity ?? DEFAULT_RASTER_OPACITY },
                     layout: { visibility: 'none' } });
      return [id];
    }
    if (!data.geojson.features?.length) return [];
    off.addSource(src, { type: 'geojson', data: data.geojson });
    return vectorStyleLayers(cfg).map((def, i) => {
      const id = `${src}-${i}`;
      const layer = { id, source: src, type: def.type, paint: def.paint,
                      layout: { ...def.layout, visibility: 'none' } };
      if (def.filter) layer.filter = def.filter;
      off.addLayer(layer);
      return id;
    });
  }

  function waitIdle(offscreen) {
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error('Map tiles took too long to load.')), IDLE_TIMEOUT_MS);
      offscreen.once('idle', () => { clearTimeout(timer); resolve(); });
      offscreen.triggerRepaint();
    });
  }

  function toBlobUrl(canvas) {
    return new Promise((resolve, reject) => canvas.toBlob(
      blob => blob ? resolve(URL.createObjectURL(blob)) : reject(new Error('Snapshot failed.')),
      'image/png'));
  }

  /** Render the planned discs of the main map's current view; returns [{def, url}] or null if superseded. */
  async function capture(plan, myRun) {
    const cfgs = [...new Map(plan.flatMap(d => d.layers).map(l => [l.key, l])).values()];
    const data = await fetchAll(cfgs, myRun);
    if (myRun !== runId) return null;

    const main = map;
    const size = main.getContainer().getBoundingClientRect();
    const host = document.createElement('div');
    host.style.cssText = `position:fixed;left:-10000px;top:0;width:${SNAPSHOT_PX}px;height:${SNAPSHOT_PX}px;`;
    document.body.appendChild(host);

    let offscreen = null;
    const out = [];
    try {
      offscreen = new mapboxgl.Map({
        container: host,
        style: { version: 8, sources: {}, layers: [] },
        center: main.getCenter(),
        // Same ground width for the view's shorter side as on screen.
        zoom: main.getZoom() + Math.log2(SNAPSHOT_PX / Math.max(1, Math.min(size.width, size.height))),
        bearing: 0, pitch: 0,
        interactive: false, attributionControl: false,
        preserveDrawingBuffer: true, fadeDuration: 0,
      });
      await new Promise(resolve => offscreen.once('load', resolve));

      const idsByDisc = new Map();
      plan.forEach(def => idsByDisc.set(def.id, def.layers.flatMap(l => {
        const d = data.get(l.key);
        return d ? addToOffscreen(offscreen, l, d) : [];
      })));
      const everyId = [...idsByDisc.values()].flat();

      for (let i = 0; i < plan.length; i++) {
        if (myRun !== runId) return null;
        const def = plan[i];
        // Nothing to draw (no rows in the view, or the layers failed): a blank glass disc.
        if (!idsByDisc.get(def.id).length) { out.push({ def, url: null, empty: true }); continue; }
        setStatus(`Rendering ${def.name} (${i + 1}/${plan.length})…`);
        const mine = new Set(idsByDisc.get(def.id));
        everyId.forEach(id => offscreen.setLayoutProperty(id, 'visibility', mine.has(id) ? 'visible' : 'none'));
        await waitIdle(offscreen);
        out.push({ def, url: await toBlobUrl(offscreen.getCanvas()) });
      }
      return out;
    } catch (e) {
      out.forEach(u => URL.revokeObjectURL(u.url));
      throw e;
    } finally {
      offscreen?.remove();
      host.remove();
    }
  }

  // ── The pile ───────────────────────────────────────────────────────────

  function discHtml(def, index, empty) {
    const n = String(index + 1).padStart(2, '0');
    return `
      <div class="layerstack-disc${empty ? ' is-empty' : ''}" style="--i:${index}; --disc-color:${esc(def.color)}">
        ${empty ? '' : `<img class="layerstack-img" alt="${esc(def.name)} in the current view" draggable="false">`}
        <button type="button" class="layerstack-label" aria-pressed="true"
                title="${empty ? `${esc(def.name)}: no data in this view. ` : ''}Show or hide ${esc(def.name)}">
          <b>${n}</b> ${esc(def.name)}${empty ? ' <i>no data</i>' : ''}
        </button>
      </div>`;
  }

  function numberDiscs() {
    discs.forEach((d, i) => {
      d.el.style.setProperty('--i', i);
      d.el.querySelector('.layerstack-label b').textContent = String(i + 1).padStart(2, '0');
    });
  }

  function renderOrderList() {
    // Order list, top first, same rows as the discs.
    $('layerstack-order').innerHTML = [...discs].reverse().map(d => `
      <li class="layerstack-order-item" data-order-key="${esc(d.def.id)}" style="--disc-color:${esc(d.def.color)}">
        <button type="button" class="order-grip" aria-label="Reorder ${esc(d.def.name)}: drag, or press Alt and an arrow key"><span class="bi bi-grip-vertical" aria-hidden="true"></span></button>
        <span class="layerstack-order-name">${esc(d.def.name)}</span>
      </li>`).join('');
  }

  /** The order list was changed: restack the discs and remember it. */
  function onOrderChanged(idsTopFirst) {
    const byId = new Map(discs.map(d => [d.def.id, d]));
    discs = idsTopFirst.slice().reverse().map(id => byId.get(id)).filter(Boolean);
    discs.forEach(d => d.el.parentNode.appendChild(d.el));
    numberDiscs();
    if (shownChoice === 'all') {
      saveGroupOrder(discs.map(d => d.def.id));
    } else {
      LayerOrder.apply(idsTopFirst);   // the layers panel and the map follow
      LayerOrder.applyToMap();
      if (typeof renderLayerList === 'function') renderLayerList();
    }
  }

  function render(snapshots) {
    clear();
    shownChoice = $('layerstack-group').value;
    const scene = $('layerstack-scene');
    scene.innerHTML = snapshots.map((s, i) => discHtml(s.def, i, s.empty)).join('');
    $('layerstack').style.setProperty('--ls-count', snapshots.length);
    discs = snapshots.map((s, i) => ({ ...s, el: scene.children[i] }));
    discs.forEach(d => {
      if (d.url) d.el.querySelector('img').src = d.url;
      const label = d.el.querySelector('.layerstack-label');
      label.addEventListener('click', () => {
        const off = d.el.classList.toggle('is-off');
        label.setAttribute('aria-pressed', String(!off));
      });
      const focus = on => {
        d.el.classList.toggle('is-focus', on);
        if (on) scene.dataset.focus = d.def.id; else delete scene.dataset.focus;
      };
      label.addEventListener('mouseenter', () => focus(true));
      label.addEventListener('mouseleave', () => focus(false));
      label.addEventListener('focus', () => focus(true));
      label.addEventListener('blur', () => focus(false));
    });
    numberDiscs();
    renderOrderList();
    $('layerstack-order-wrap').hidden = false;
    // Next frame, so the discs start flat and the explode transition runs.
    requestAnimationFrame(() => requestAnimationFrame(() =>
      $('layerstack').classList.add('is-exploded')));
  }

  function clear() {
    discs.forEach(d => URL.revokeObjectURL(d.url));
    discs = [];
    const scene = $('layerstack-scene');
    if (scene) scene.innerHTML = '';
    if ($('layerstack-order')) $('layerstack-order').innerHTML = '';
    if ($('layerstack-order-wrap')) $('layerstack-order-wrap').hidden = true;
    $('layerstack')?.classList.remove('is-exploded');
  }

  async function refresh() {
    const myRun = ++runId;
    const root = $('layerstack');
    root.classList.add('is-loading');
    setStatus('Preparing view…');
    try {
      const { discs: plan, more } = planDiscs($('layerstack-group').value);
      if (!plan.length) { clear(); setStatus('No layers to show in this group.'); return; }
      const snapshots = await capture(plan, myRun);
      if (!snapshots || myRun !== runId) return;
      if (snapshots.every(s => s.empty)) { clear(); setStatus('None of these layers has data in the current view.'); return; }
      render(snapshots);
      const empty = snapshots.filter(s => s.empty).length;
      setStatus([
        more ? `Showing the top ${LAYER_STACK_MAX_DISCS} layers (${more} more in this group).` : '',
        empty ? `${empty} disc${empty > 1 ? 's have' : ' has'} no data in this view.` : '',
      ].filter(Boolean).join(' '));
    } catch (e) {
      if (myRun !== runId) return;
      setStatus(e.message || 'Could not render the layer stack.', true);
    } finally {
      if (myRun === runId) root.classList.remove('is-loading');
    }
  }

  // ── 3D controls: drag to orbit, wheel to zoom, presets, arrow keys ─────

  const clamp = (v, lo, hi) => Math.min(Math.max(v, lo), hi);

  function applyView() {
    const root = $('layerstack');
    root.style.setProperty('--ls-rot', `${view.rot}deg`);
    root.style.setProperty('--ls-tilt', `${view.tilt}deg`);
    root.style.setProperty('--ls-zoom', view.zoom);
    root.style.setProperty('--ls-gap', `${$('layerstack-gap').value}px`);
  }

  function setView(next) {
    Object.assign(view, next);
    view.tilt = clamp(view.tilt, TILT_MIN, TILT_MAX);
    view.zoom = clamp(view.zoom, ZOOM_MIN, ZOOM_MAX);
    view.rot = ((view.rot + 180) % 360 + 360) % 360 - 180;
    applyView();
  }

  function bindOrbit() {
    const vp = $('layerstack-viewport');
    let drag = null;
    vp.addEventListener('pointerdown', e => {
      if (e.button !== 0 || e.target.closest('.layerstack-label')) return;
      drag = { x: e.clientX, y: e.clientY };
      vp.setPointerCapture(e.pointerId);
      $('layerstack').classList.add('is-dragging');
    });
    vp.addEventListener('pointermove', e => {
      if (!drag) return;
      setView({ rot: view.rot + (e.clientX - drag.x) * DRAG_DEG_PER_PX,
                tilt: view.tilt - (e.clientY - drag.y) * DRAG_DEG_PER_PX });
      drag = { x: e.clientX, y: e.clientY };
    });
    const end = () => { drag = null; $('layerstack').classList.remove('is-dragging'); };
    vp.addEventListener('pointerup', end);
    vp.addEventListener('pointercancel', end);
    vp.addEventListener('wheel', e => {
      e.preventDefault();
      setView({ zoom: view.zoom * Math.exp(-e.deltaY * WHEEL_ZOOM_RATE) });
    }, { passive: false });
    vp.addEventListener('keydown', e => {
      const step = { ArrowLeft: [-KEY_STEP_DEG, 0], ArrowRight: [KEY_STEP_DEG, 0],
                     ArrowUp: [0, -KEY_STEP_DEG], ArrowDown: [0, KEY_STEP_DEG] }[e.key];
      if (!step) return;
      e.preventDefault();
      setView({ rot: view.rot + step[0], tilt: view.tilt + step[1] });
    });
    document.querySelectorAll('[data-layerstack-view]').forEach(btn =>
      btn.addEventListener('click', () => setView({ ...VIEWS[btn.dataset.layerstackView], zoom: 1 })));
  }

  // ── Open / close ───────────────────────────────────────────────────────

  function open() {
    const root = $('layerstack');
    if (!root) return;
    if (typeof availableLayers === 'undefined' || !availableLayers.length) {
      setStatus('The layer catalog is still loading.', true);
    }
    root.hidden = false;
    $('btn-layer-stack')?.classList.add('active');
    fillSelect();
    applyView();
    refresh();
  }

  function close() {
    runId++;                         // abandon a capture in flight
    clear();
    const root = $('layerstack');
    if (root) root.hidden = true;
    setStatus('');
    $('btn-layer-stack')?.classList.remove('active');
  }

  function toggle() { $('layerstack')?.hidden === false ? close() : open(); }

  document.addEventListener('DOMContentLoaded', () => {
    if (!$('layerstack')) return;
    $('layerstack-gap').value = DEFAULT_GAP_PX;
    applyView();
    bindOrbit();
    LayerOrder.sortable($('layerstack-order'), '.layerstack-order-item', keys => onOrderChanged(keys));
    $('btn-layer-stack')?.addEventListener('click', toggle);
    $('layerstack-close')?.addEventListener('click', close);
    $('layerstack-refresh')?.addEventListener('click', refresh);
    $('layerstack-group')?.addEventListener('change', refresh);
    $('layerstack-gap').addEventListener('input', applyView);
    document.addEventListener('keydown', e => {
      if (e.key === 'Escape' && $('layerstack').hidden === false) close();
    });
  });

  window.LayerStack = { open, close, toggle, refresh };
})();
