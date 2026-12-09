<!-- Moved verbatim from .claude/CLAUDE.md on 2026-11-23. CLAUDE.md points here. -->

> The `/map/*` routes (renamed from `/api/*`) are the map frontend's own endpoints, not a public API. The public, OpenAPI-described API is `/ogc/v1/` (see [ogc-api.md](ogc-api.md)).
>
> **Conventions of the `/map/*` and app JSON endpoints** (internal, unversioned, not covered by the NL API Strategie modules): WGS84 (EPSG:4326, lon/lat) in and out, `?bbox=minLng,minLat,maxLng,maxLat`, snake_case members, action URLs ending in `/`. Errors are RFC 9457 problem details (`application/problem+json`: `type`, `title`, `status`, `detail`) built by `core/http.py::problem`, which also repeats `detail` as `error`; never a 200 with an error, with one exception: the info endpoints (`solweig/info/`) report an unusable view as a normal state in the 200 body. JS reads errors through `core/static/js/Http.js` (`CrossTwinHttp.readJson`). HTMX endpoints answer HTML partials.

# API routes

| Path | Purpose |
|---|---|
| `/` | Main map view |
| `/welcome/` | Landing page (static, no queries) |
| `/ogc/v1/...` | OGC API (pygeoapi): Features, Records catalogue, Processes + jobs (writes staff only), vector Tiles. See [ogc-api.md](ogc-api.md) |
| `/map/layers/` | Layer catalog JSON |
| `/map/layers/<app>/<model>/geojson/` | GeoJSON for vector model (`?bbox=` WGS84, `?zoom=`; cached) |
| `/map/layers/<app>/<model>/bounds/` | Bounding box extent in WGS84 |
| `/map/layers/builtup/Building/mask/` | 50 m cells holding stored buildings (WGS84 GeoJSON; the map's clip mask; cached) |
| `/map/layers/<app>/<model>/features/new/`, `.../features/<pk>/`, `.../features/<pk>/delete/` | Map editing form / delete (staff, layers switched on in Map settings only) |
| `/map/settings/`, `/map/settings/editable/`, `/map/settings/style/` | Map settings panel: editable layers on/off, style form (`?target=vector:<key>|raster:<style key>`; POST saves, `action=reset` deletes) (staff) |
| `/accounts/login/`, `/accounts/logout/` | Header login / logout (POST) |
| `/map/editing/backup/` (+ `restore/`, `discard/`) | What-if backup bar: status, create, restore, discard (staff) |
| `/map/raster/<app>/<model>/tiles/` | TiTiler tile URL for raster |
| `/map/raster/<app>/<model>/info/` | Raster metadata |
| `/importer/` | File upload import |
| `/watersupply/` | Water supply indicators dashboard |
| `/urban_heat/` | Urban heat views |
| `/urban_heat/lst/scenes/`, `/urban_heat/lst/calculate/` | Map LST tool: Landsat scenes over `?bbox=` (ranked by clear share of the view); compute + store LST for the view (POST, staff) |
| `/urban_heat/solweig/info/`, `.../met/`, `.../calculate/`, `.../runs/<id>/`, `.../stale/` | Map Thermal Comfort tool: inputs + sun for `?bbox=&datetime=`; KNMI/ERA5 met prefill; start a background SOLWEIG run (POST, staff); run status + layers; results made stale by building edits |
| `/physicalEnv/dsm/edited/status/` | Whether map edits are still being written into the edited DSM COG (`{"busy": bool}`) |
| `/physicalEnv/svf/info/`, `/physicalEnv/svf/calculate/` | Map SVF tool: DSM, grid and existing SVF for `?bbox=`; compute + store SVF for the view (POST, staff) |
| `/map/climate/runs/` (GET list, POST create), `.../<id>/`, `.../<id>/recalculate/`, `.../<id>/heat/`, `.../<id>/delete/` | Stored climate scenario runs (POST staff) |
| `/map/climate/effects/` | Scenarios panel: water + heat indicators, current (2025) vs the scenario (`?climate=&heat=&level=&location=&pop_scenario=&pop_growth=`) |
| `/weather/live/` | Map weather pill: current weather at `?lat=&lng=` (Open-Meteo, cached per ~2 km cell) |
| `/watersupply/unserved/` | Homes no pipe reaches, as WGS84 GeoJSON points (`?bbox=`) |
| `/housing/` | Housing indicators dashboard |
| `/housing/projects/<level>/<location>/`, `…/<pk>/edit/` (GET form, POST save), `…/<pk>/delete/` (POST) | Projects tab of the housing panel: the unit's `HousingProject` rows (new areas) as an htmx partial; edit and delete are staff-only, journalled for the editor's Restore, and answer with the list plus `HX-Trigger: housing-project-changed` (map layers reload). A save or delete runs `housing/signals.py`, so a generated layout is rebuilt or removed |
| `/watersupply/extraction/<level>/<location>/`, `…/<pk>/edit/` (GET form, POST save), `…/basis/` (POST `basis=actual\|estimated`) | Extraction tab of the water panel: the unit's active `ExtractionWater` wells with the utility's actual extraction, the demand-driven estimate, permit and pump capacity (partials). Editing and the all-wells basis switch are staff only (403 otherwise); saves go through the model so production, OPEX and supply security follow |
| `/map/whatif/reset/` (POST) | Forget the visitor's remembered what-if slider positions (`core/whatif_state.py`); 204. The panel tabs' Reset sliders button |
| `/housing/price-model/fit/`, `/housing/price-model/reprice/`, `/housing/price-model/refreeze/` | Modelled price (staff, POST): fit the hedonic model (per amenity category, PC6 postcode areas) on the newest WOZ year available, make it the active fit and reprice the dwellings; reprice with the active fit (e.g. after a new WOZ year). `refreeze` freezes the accessibility baselines of every PC6 area again (after the accessibility was recomputed with other settings; fit afterwards). New amenities are added with the card's *Add amenity* button, which uses the map editor (`/map/layers/builtup/Facility/features/new/`) |
| `/builtup/` | Built-up fabric indicators dashboard |
| `/builtup/degurba/info/`, `/builtup/degurba/calculate/` | Map Degree of Urbanisation card: stored grid status; rebuild for the current population year (POST, staff) |
| `/builtup/accessibility/info/`, `/builtup/accessibility/calculate/` | Map Network Accessibility card: stored network and scores per mode; recompute every building (POST, staff; 409 without a stored network) |
| `/builtup/generator/projects/`, `.../preview/`, `.../commit/`, `.../remove/` | Map Neighbourhood generator: housing projects; layout of an outline as GeoJSON + metrics (POST, what-if, writes nothing); store on a project as completed / set back to planned (POST, staff) |
