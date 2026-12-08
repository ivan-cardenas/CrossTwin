// ============================================================
// population.js — Population indicators: the energy price slider read-out.
// Shared by mainMap/population/population_indicators.html (standalone page)
// and mainMap/population/indicators_panel.html (htmx side-panel partial).
// Safe to re-run after every htmx swap: it only binds to the slider of the
// panel just rendered.
// ============================================================
(function () {
  const slider = document.getElementById('energy-price-slider');
  if (!slider || slider.dataset.bound) return;
  slider.dataset.bound = '1';
  const display = document.getElementById('energy-price-display');
  const show = () => {
    if (!display) return;
    const v = Number(slider.value);
    display.textContent = (v > 0 ? '+' : '') + v;
  };
  show();
  slider.addEventListener('input', show);
})();
