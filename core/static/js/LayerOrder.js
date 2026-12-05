/**
 * Layer order: one saved, top-first list of layer keys shared by the layers
 * panel (row order = drawing order, top row on top) and the layer stack (disc
 * order), plus the drag-and-drop / Alt+Arrow helper both use.
 *
 * Nothing is saved until the user reorders something, so the defaults
 * (catalog order in the panel, raster → polygon → line → point in the stack)
 * stay as they were. Once saved, the order is applied to the map's drawing
 * order (applyToMap) and survives reloads (localStorage, this browser only).
 * Depends on: Layers.js globals (map, loadedLayers) at call time only.
 */
(function () {
  const STORAGE_KEY = 'crosstwin_layer_order';

  function load() {
    try {
      const v = JSON.parse(localStorage.getItem(STORAGE_KEY));
      return Array.isArray(v) ? v.filter(k => typeof k === 'string') : [];
    } catch (e) { return []; }
  }

  let order = load();                // layer keys, top of the map first

  function save() {
    try { localStorage.setItem(STORAGE_KEY, JSON.stringify(order)); } catch (e) { /* private mode */ }
  }

  /** Whether the user has ordered any of these keys. */
  function hasSaved(keys) {
    return keys.some(k => order.includes(k));
  }

  /**
   * Layers (objects with .key) top first. Layers never ordered (e.g. added
   * later, which the map draws on top) come first in their catalog order,
   * then the ordered ones.
   */
  function sortTopFirst(layers) {
    const rank = l => order.indexOf(l.key);
    return layers
      .map((l, i) => ({ l, i, r: rank(l) }))
      .sort((a, b) => (a.r < 0 && b.r < 0) ? a.i - b.i : a.r < 0 ? -1 : b.r < 0 ? 1 : a.r - b.r)
      .map(x => x.l);
  }

  /**
   * Record a new top-first order for a subset of the keys. The subset keeps
   * the slots it already had in the global list, so other groups' relative
   * order is untouched.
   */
  function apply(keysTopFirst) {
    keysTopFirst.forEach(k => { if (!order.includes(k)) order.push(k); });
    const slots = keysTopFirst.map(k => order.indexOf(k)).sort((a, b) => a - b);
    keysTopFirst.forEach((k, i) => { order[slots[i]] = k; });
    save();
  }

  /**
   * Put the loaded layers on the map in the saved order, as a block at the
   * position of the topmost of them (other layers such as the lens wash, the
   * building mask or drawing tools keep their place).
   */
  function applyToMap() {
    if (!order.length || typeof map === 'undefined' || !map.getStyle()) return;
    const loaded = Object.keys(loadedLayers).map(key => ({ key }));
    const bottomFirst = sortTopFirst(loaded).reverse();
    const ids = bottomFirst.flatMap(l => loadedLayers[l.key].layerIds).filter(id => map.getLayer(id));
    if (ids.length < 2) return;
    const managed = new Set(ids);
    const styleIds = map.getStyle().layers.map(l => l.id);
    let top = -1;
    styleIds.forEach((id, i) => { if (managed.has(id)) top = i; });
    const anchor = top >= 0 && top + 1 < styleIds.length ? styleIds[top + 1] : undefined;
    ids.forEach(id => map.moveLayer(id, anchor));
  }

  /**
   * Make the children of `container` that match `itemSel` (each with a
   * data-order-key and a `.order-grip` button) reorderable inside their own
   * parent: drag the grip, or focus it and press Alt+ArrowUp / Alt+ArrowDown.
   * `onReorder(keys, parent)` gets the keys of that parent's items, top first,
   * after a move. Delegated, so items added later work.
   */
  function sortable(container, itemSel, onReorder) {
    let dragged = null;
    const itemsOf = parent => [...parent.children].filter(el => el.matches(itemSel));
    const commit = parent => onReorder(itemsOf(parent).map(el => el.dataset.orderKey), parent);

    container.addEventListener('pointerdown', e => {
      const item = e.target.closest('.order-grip')?.closest(itemSel);
      if (item && container.contains(item)) item.draggable = true;
    });
    container.addEventListener('pointerup', () =>
      container.querySelectorAll(`${itemSel}[draggable="true"]`).forEach(el => { el.draggable = false; }));

    container.addEventListener('dragstart', e => {
      const item = e.target.closest(itemSel);
      if (!item || !container.contains(item)) return;
      dragged = item;
      item.classList.add('is-dragging-row');
      e.dataTransfer.effectAllowed = 'move';
      e.dataTransfer.setData('text/plain', item.dataset.orderKey || '');
    });
    container.addEventListener('dragover', e => {
      if (!dragged) return;
      const over = e.target.closest(itemSel);
      if (!over || over === dragged || over.parentNode !== dragged.parentNode) return;
      e.preventDefault();
      const r = over.getBoundingClientRect();
      over.parentNode.insertBefore(dragged, e.clientY > r.top + r.height / 2 ? over.nextSibling : over);
    });
    container.addEventListener('drop', e => { if (dragged) e.preventDefault(); });
    container.addEventListener('dragend', () => {
      if (!dragged) return;
      const parent = dragged.parentNode;
      dragged.classList.remove('is-dragging-row');
      dragged.draggable = false;
      dragged = null;
      commit(parent);
    });

    container.addEventListener('keydown', e => {
      if (!e.altKey || (e.key !== 'ArrowUp' && e.key !== 'ArrowDown')) return;
      const grip = e.target.closest('.order-grip');
      const item = grip?.closest(itemSel);
      if (!item || !container.contains(item)) return;
      e.preventDefault();
      const siblings = itemsOf(item.parentNode).filter(el => el.offsetParent !== null || el === item);
      const target = siblings[siblings.indexOf(item) + (e.key === 'ArrowUp' ? -1 : 1)];
      if (!target) return;
      item.parentNode.insertBefore(item, e.key === 'ArrowUp' ? target : target.nextSibling);
      commit(item.parentNode);
      grip.focus();
    });
  }

  // The layers panel: rows of one group reorder among themselves.
  document.addEventListener('DOMContentLoaded', () => {
    const list = document.getElementById('layer-list');
    if (!list) return;
    sortable(list, '.layer-item', keys => { apply(keys); applyToMap(); });
  });

  window.LayerOrder = { hasSaved, sortTopFirst, apply, applyToMap, sortable };
})();
