// ============================================================
// housing_panel.js — Housing indicators: persons-per-home-slider zone
// styling and gauge/bar animation, for housing/partials/
// indicators_panel.html (htmx side-panel partial). There is no
// standalone housing page equivalent to water_page.js/heat.js —
// housing_indicators.html just includes this same partial directly.
// Wrapped in an IIFE with a guarded htmx listener so it's safe to
// re-run every time htmx swaps the panel back in.
// ============================================================
(function () {  // ← IIFE wrapper — all vars are local, no redeclaration

  // Persons per home: the NL average is ~2.1; the track is split in thirds (1-2, 2-3, 3-4).
  function zoneStyle(val) {
    if (val < 2)      return { col: '#f59e0b', label: 'Small households', cls: 'warn' };
    else if (val < 3) return { col: '#22c55e', label: 'Typical',          cls: 'ok'   };
    else              return { col: '#f59e0b', label: 'Large households', cls: 'warn' };
  }

  function applyZone(val) {
    const z    = zoneStyle(val);
    const sl   = document.getElementById('household-size-slider');
    const tag  = document.getElementById('zone-tag');
    const disp = document.getElementById('slider-display');
    if (disp) disp.textContent = val.toFixed(2);
    if (sl)   sl.style.setProperty('--thumb-col', z.col);
    if (tag)  { tag.textContent = z.label; tag.className = 'threshold-tag ' + z.cls; }
  }

  // Live read-outs of the sliders. The grid is swapped by htmx after every what-if, so the listeners are delegated
  // once on the body (listeners on the elements themselves would be lost with the swap and the sliders would freeze).
  const READOUTS = {
    'household-size-slider': v => applyZone(v),
    'alone-slider':          v => { const d = document.getElementById('alone-display'); if (d) d.textContent = v.toFixed(1); },
    'hpi-year-slider':       v => { const d = document.getElementById('hpi-year-display'); if (d) d.textContent = String(v); },
    'hpi-long-run-slider':   v => { const d = document.getElementById('hpi-long-run-display'); if (d) d.textContent = v.toFixed(2); },
    'mortgage-rate-slider':  v => { const d = document.getElementById('mortgage-rate-display'); if (d) d.textContent = v.toFixed(2); },
  };
  function showReadouts() {
    Object.entries(READOUTS).forEach(([id, show]) => {
      const el = document.getElementById(id);
      const v = el && parseFloat(el.value);
      if (el && !isNaN(v)) show(v);
    });
  }

  // What-ifs that outlive a year change (never written): {query name: value} of the rate and the long-run growth
  // while they differ from the year's default (data-default). Every housing panel request carries them, so the
  // year slider, the map's scenario year and the other sliders combine; set back to the default, a value is dropped.
  const WHATIF_SLIDERS = { 'mortgage-rate-slider': 'mortgage_rate', 'hpi-long-run-slider': 'hpi_long_run' };
  window.HOUSING_WHATIF = window.HOUSING_WHATIF || {};
  function rememberWhatIf(el) {
    const name = WHATIF_SLIDERS[el.id];
    if (!name) return;
    const value = parseFloat(el.value), base = parseFloat(el.dataset.default);
    if (isNaN(value) || (!isNaN(base) && Math.abs(value - base) < 0.005)) delete window.HOUSING_WHATIF[name];
    else window.HOUSING_WHATIF[name] = value;
  }

  // House Price Index year = the scenario year: dragging previews it, releasing sets it for the whole map
  // (setTime reloads the open panel, with the what-ifs above). Standalone page: opens that year's URL with them.
  function setYear(el) {
    const year = parseInt(el.value, 10);
    if (typeof window.setTime === 'function') { window.setTime({ year }); return; }
    const query = new URLSearchParams(window.location.search);
    Object.entries(window.HOUSING_WHATIF).forEach(([k, v]) => query.set(k, v));
    const qs = query.toString();
    window.location.href = el.dataset.urlTemplate.replace('9999', String(year)) + (qs ? '?' + qs : '');
  }

  // Projects tab: htmx 1.9 does not swap 4xx answers, but the project views answer a refused or invalid edit
  // (403/404/400) with the list or form carrying the message: show it.
  if (!window._housingProjectSwapAttached) {
    window._housingProjectSwapAttached = true;
    document.body.addEventListener('htmx:beforeSwap', function (evt) {
      const status = evt.detail.xhr && evt.detail.xhr.status;
      if (status >= 400 && status < 500 && evt.detail.target && evt.detail.target.closest('#housing-projects')) {
        evt.detail.shouldSwap = true;
        evt.detail.isError = false;
      }
    });
    // A saved or deleted project (HX-Trigger from housing/views.py): reload the map layers its generated
    // layout lives in (the same as GeneratorTool.js after Store) and the DSM.
    const PROJECT_LAYERS = ['housing.HousingProject', 'builtup.Building', 'builtup.Street', 'builtup.StreetCanyon',
      'builtup.Property', 'physicalEnv.LandCoverVector'];
    document.body.addEventListener('housing-project-changed', function () {
      PROJECT_LAYERS.forEach(function (key) {
        if (typeof loadedLayers !== 'undefined' && loadedLayers[key] && typeof reloadLayer === 'function') reloadLayer(key);
      });
      if (typeof refreshDsmAfterEdit === 'function') refreshDsmAfterEdit();
    });
  }

  if (!window._housingSliderListenersAttached) {
    document.body.addEventListener('input', function (evt) {
      const show = READOUTS[evt.target.id];
      if (show) show(parseFloat(evt.target.value));
    });
    document.body.addEventListener('change', function (evt) {
      if (evt.target.id === 'hpi-year-slider') setYear(evt.target);
      else rememberWhatIf(evt.target);
    });
    // "Reset": back to the year's default rate / growth, recalculated by the slider's own htmx request
    document.body.addEventListener('click', function (evt) {
      const btn = evt.target.closest('[data-whatif-reset]');
      if (!btn) return;
      const el = document.getElementById(btn.dataset.whatifReset);
      if (!el || el.dataset.default === '') return;
      el.value = el.dataset.default;
      el.dispatchEvent(new Event('change', { bubbles: true }));
    });
    // Carry the remembered what-ifs into every housing panel/grid request that does not set them itself
    document.body.addEventListener('htmx:configRequest', function (evt) {
      if (!/^\/housing\/indicators\//.test(evt.detail.path || '')) return;
      Object.entries(window.HOUSING_WHATIF).forEach(([k, v]) => {
        if (!(k in evt.detail.parameters)) evt.detail.parameters[k] = v;
      });
    });
    document.body.addEventListener('htmx:afterSwap', showReadouts);
    window._housingSliderListenersAttached = true;
  }
  showReadouts();

  // Recalculate the indicator grid, so the modelled-price card shows what was just written.
  function refreshCard() {
    if (!window.htmx) return;
    const slider = document.getElementById('household-size-slider') || document.getElementById('alone-slider');
    if (slider) { window.htmx.trigger(slider, 'input'); return; }
    // no slider of the input kind: any enabled what-if slider of the grid recalculates it on 'change'
    const other = document.querySelector('#indicators-grid input[hx-get]:not([disabled])');
    if (other) window.htmx.trigger(other, 'change');
  }

  // Staff buttons of the modelled-price card (fit / reprice) and of the rental card (assign rented dwellings). The card is swapped by htmx, so the
  // handler is delegated once on the body.
  if (!window._housingPriceModelListenerAttached) {
    document.body.addEventListener('click', function (evt) {
      const btn = evt.target.closest('[data-price-model-url]');
      if (!btn) return;
      if (btn.dataset.priceModelConfirm && !window.confirm(btn.dataset.priceModelConfirm)) return;
      const card = btn.closest('#modelled-price-card, #rental-card, #household-stress-card');
      const status = card && card.querySelector('.pm-status');
      const token = (document.cookie.match(/(?:^|; )csrftoken=([^;]*)/) || [])[1] || '';
      card.querySelectorAll('.pm-btn').forEach(b => { b.disabled = true; });
      if (status) status.textContent = 'Working…';
      const body = new URLSearchParams();
      if (btn.dataset.priceModelMode) body.set('mode', btn.dataset.priceModelMode);
      fetch(btn.dataset.priceModelUrl, { method: 'POST', body, headers: { 'X-CSRFToken': decodeURIComponent(token) } })
        .then(r => r.json().then(data => ({ ok: r.ok, data })))
        .then(({ ok, data }) => {
          if (!ok) throw new Error(data.detail || data.error || 'Failed');
          if (data.message) { if (status) status.textContent = data.message; return; }
          if (status) status.textContent = data.exploratory
            ? 'Exploratory fit ' + data.id + ' stored (n = ' + data.n + ', ' + data.terms_kept + ' of ' + data.terms_candidates + ' terms, Moran p ' + data.morans_p.toFixed(3) + '): not applied, not interpretable.'
            : 'Model ' + data.id + ' (' + data.terms_kept + ' of ' + data.terms_candidates + ' amenity terms kept): ' + data.repriced + ' dwellings repriced.';
          refreshCard();
        })
        .catch(err => { if (status) status.textContent = err.message; })
        .finally(() => { card.querySelectorAll('.pm-btn').forEach(b => { b.disabled = false; }); });
    });
    window._housingPriceModelListenerAttached = true;
  }

  // "Add amenity": switch the map to Edit mode, make the amenity layer editable (staff) and open the new-object
  // form, where the amenity is placed on the map. Saving it recomputes the accessibility around it and the
  // modelled prices inside the same request (builtup/signals.py -> housing/signals.py); the card then refreshes.
  if (!window._housingAddAmenityListenerAttached) {
    document.body.addEventListener('click', function (evt) {
      const btn = evt.target.closest('[data-add-amenity]');
      if (!btn) return;
      const card = btn.closest('#modelled-price-card');
      const status = card && card.querySelector('.pm-status');
      const say = text => { if (status) status.textContent = text; };
      if (typeof setMapMode !== 'function' || typeof startCreate !== 'function') {
        say('Open the map to place an amenity.');
        return;
      }
      const key = btn.dataset.addAmenity;
      const token = (document.cookie.match(/(?:^|; )csrftoken=([^;]*)/) || [])[1] || '';
      fetch('/map/settings/editable/', {
        method: 'POST', body: new URLSearchParams({ key, enabled: 'on' }),
        headers: { 'X-CSRFToken': decodeURIComponent(token) },
      })
        .then(r => {
          if (!r.ok || !r.headers.get('HX-Trigger')) throw new Error('Log in as a staff user to add amenities.');
          setMapMode('edit');
          startCreate(key);
          say('Pick the type, place the amenity on the map and save.');
        })
        .catch(err => say(err.message));
    });
    document.body.addEventListener('feature-saved', function (evt) {
      const layer = evt.detail && evt.detail.layer;
      if (layer === 'builtup.Facility' || layer === 'builtup.Building') refreshCard();
    });
    window._housingAddAmenityListenerAttached = true;
  }

  // initGauges needs to be global so htmx:afterSwap can call it
  window.initGauges = function() {
    document.querySelectorAll('[data-gauge-id]').forEach(card => {
      const val     = parseFloat(card.dataset.gaugeVal) || 0;
      const id      = card.dataset.gaugeId;
      const display = card.dataset.gaugeDisplay || '';
      const path    = document.getElementById(id);
      const txt     = document.getElementById(id + '-txt');
      if (!path) return;

      if (id === 'gauge-coverage') {
        const total  = 157.08;
        const capped = Math.min(val, 100);
        let col = '#22c55e';
        if (val < 60) col = '#ef4444'; else if (val < 90) col = '#f59e0b';
        path.setAttribute('stroke', col);
        requestAnimationFrame(() => {
          path.style.strokeDashoffset = total - (total * capped / 100);
        });
        if (txt) txt.textContent = Math.round(val) + '%';
        const displayEl = document.getElementById(id + '-txt');
        if (displayEl && display) displayEl.setAttribute('data-full', display);
      }
      // the price-to-income card is a server-rendered ruler (Demographia bands, chain.PTI_BANDS): no gauge to animate
    });
  };

  // Run on panel load
  window.initGauges();

  // Register listener only once
  if (!window._housingGaugeListenerAttached) {
    document.body.addEventListener('htmx:afterSwap', function(evt) {
      if (evt.detail.target.id === 'indicators-grid') window.initGauges();
    });
    window._housingGaugeListenerAttached = true;
  }

})();  // ← end IIFE
