"""
What-if slider positions shared across indicator panels.

Every slider of the indicator panels (consumption, rain, season, climate, weather,
mortgage, household size, energy price...) is remembered per visitor in the
Django session, so a panel that shows a number another panel's slider drives
(the water consumption in the Population panel's water cost, the climate
scenario in the water and heat panels) works at the same level. Only the HTML
panel views use it (`params(request)`); the JSON and OGC endpoints stay
stateless, an explicit query parameter always wins, and nothing is stored in the
database models. The sliders' own limits are applied by the views that read
them; the limits here only reject garbage. The population what-if
(pop_scenario, pop_growth) is already carried by every request from the map's
Population dock and is not stored here.

SPECS maps each remembered parameter to ("num", min, max) or ("token",): a value
outside the range or not a number or token is ignored. Add a key to share
another slider. `reset(request)` forgets them all (the Reset button of the
panel tabs).
"""
import re

SESSION_KEY = "whatif"

SPECS = {
    # water
    "consumption": ("num", 50.0, 300.0),      # L per person per day
    "rain_mm": ("num", 1.0, 200.0),
    "season": ("token",),                     # wet | dry (infiltration)
    "treatment_eff": ("num", 50.0, 100.0),    # water-quality game
    "wq_sensitivity": ("num", 0.0, 20.0),
    # climate scenarios (water and urban heat)
    "climate": ("token",),
    "climate_heat": ("token",),
    # urban heat
    "ta_c": ("num", -60.0, 70.0),
    "rh_pct": ("num", 0.0, 100.0),
    "wind_ms": ("num", 0.0, 100.0),
    "kdown_wm2": ("num", 0.0, 1500.0),
    "vegetation_pct": ("num", 0.0, 100.0),
    # housing
    "household_size": ("num", 0.5, 10.0),
    "alone_pct": ("num", 0.0, 100.0),
    "mortgage_rate": ("num", 0.0, 25.0),
    "hpi_long_run": ("num", -25.0, 25.0),
    # builtup
    "green_added_ha": ("num", 0.0, 100_000.0),
    # population
    "energy_price_pct": ("num", -100.0, 500.0),
    "tenure": ("token",),                       # renter | owner (the Population cost card)
}
KEYS = tuple(SPECS)

_TOKEN = re.compile(r"^[A-Za-z0-9_.-]{1,32}$")


def _session(request):
    return getattr(request, "session", None)


def read(request):
    """The remembered slider positions of this visitor, {key: float or str}."""
    session = _session(request)
    return dict(session.get(SESSION_KEY, {})) if session is not None else {}


def _valid(spec, value):
    if value in (None, ""):
        return None
    if spec[0] == "token":
        return value if isinstance(value, str) and _TOKEN.match(value) else None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if spec[1] <= number <= spec[2] else None   # NaN fails the comparison


def remember(request, params):
    """Store the slider positions present in `params` (a mapping, e.g. request.GET); returns what is stored."""
    session = _session(request)
    if session is None:
        return {}
    state = dict(session.get(SESSION_KEY, {}))
    for key, spec in SPECS.items():
        value = _valid(spec, params.get(key))
        if value is not None:
            state[key] = value
    session[SESSION_KEY] = state
    return state


def merged(request, params):
    """`params` as a dict, with the remembered slider positions for the keys it does not give."""
    result = dict(params.items())
    for key, value in read(request).items():
        if result.get(key) in (None, ""):
            result[key] = value
    return result


def params(request):
    """
    The query of a panel view: the request's own parameters (remembered as the visitor's
    slider positions) plus the remembered positions for the sliders it does not carry.
    """
    remember(request, request.GET)
    return merged(request, request.GET)


def reset(request):
    """Forget every remembered slider position."""
    session = _session(request)
    if session is not None:
        session.pop(SESSION_KEY, None)
