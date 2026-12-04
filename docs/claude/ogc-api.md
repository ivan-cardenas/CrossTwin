# OGC API (pygeoapi at `/ogc/v1`)

CrossTwin publishes its data and calculations through OGC API standards, next to the map's own frontend endpoints under `/map/` (`api-routes.md`), which are unchanged. pygeoapi 0.24 runs **inside Django** (`ogcapi/` app); `ogcapi/urls.py` is a lazy catch-all for `/ogc/` (see `dependencies.md` for why nothing is imported at startup).

| Standard | What | Where |
|---|---|---|
| Common | landing page, `/conformance`, `/openapi` | `/ogc/v1/` |
| Features (Part 1, Part 2 CRS) | one collection per `VECTOR_REGISTRY` model (`builtup.Building` → `builtup-building`), CRS84 default, EPSG:28992/4326/3857/4258 via `crs=` / `bbox-crs=` / `Accept-Crs` | `/ogc/v1/collections/<id>/items` |
| Records | `catalogue` collection, DCAT-AP-NL properties: one record per collection, raster, process and cited source | `/ogc/v1/collections/catalogue/items` |
| Processes | read-only what-ifs (sync, open) and write calculations (async jobs, staff only) | `/ogc/v1/processes`, `/ogc/v1/jobs` |
| Tiles | vector tiles (MVT) per collection, cut on the fly by PostGIS `ST_AsMVT` | `/ogc/v1/collections/<id>/tiles/WebMercatorQuad/{z}/{row}/{col}?f=mvt`, `/ogc/v1/TileMatrixSets` |
| Raster tiles | COG tiles and tile matrix sets stay in TiTiler (:8001); raster catalogue records link to `/tileMatrixSets` there | `TITILER_BASE_URL` |

**Features Part 4 (transactions) is never exposed**: writes would bypass `save()` and the DAG receivers. `ogcapi/urls.py` drops the Part 4 conformance classes pygeoapi declares unconditionally.

## Generating the config

Nothing is hand-written. `uv run python manage.py ogc_config` reads the model registries and writes the gitignored `ogcapi/generated/` (`pygeoapi-config.yml`, `openapi.json`, `catalogue.tinydb`, `jobs/`). Same registry and data give the same files. Database credentials stay `${DATABASE_*}` placeholders. Server metadata comes from `settings.OGC_API` (env `OGC_API_*`, see `.env_template`). `start.bat` runs it; **restart the server after it**. Run `migrate` **before** `ogc_config` (the `jobs` table belongs to `ogcapi.Job`; otherwise pygeoapi creates its own and the migration fails).

Proxies whose manager filters rows (`housing.ResidentialProperty`, `housing.WOZValueLatest`, `builtup.UrbanisationCell*`) are not published: pygeoapi would read the parent table and leak the excluded rows.

## Finding your way (start here)

Everything is reachable from `/ogc/v1/?f=html` (header link **Data API**); every page also answers `?f=json`. Header link **Processes** opens `/ogc/v1/processes?f=html`.

| I want to… | Open |
|---|---|
| See what the API offers (links to everything below) | `/ogc/v1/?f=html` |
| Read the full OpenAPI description / try requests in Swagger UI | `/ogc/v1/openapi?f=html` (raw: `/ogc/v1/openapi?f=json`, same as `ogcapi/generated/openapi.json`) |
| List all calculations (processes) | `/ogc/v1/processes?f=html` |
| Read one process: inputs, outputs, description | `/ogc/v1/processes/<id>?f=html` |
| Run a read-only process | `POST /ogc/v1/processes/<id>/execution` with `{"inputs": {...}}` (open) |
| Run a write process (staff, async) | same URL + `Prefer: respond-async`, then poll `/ogc/v1/jobs/<job>` |
| List data layers | `/ogc/v1/collections?f=html`; features: `/ogc/v1/collections/<id>/items` |
| Search datasets, rasters, processes, sources | `/ogc/v1/collections/catalogue/items?q=<text>` |
| See which standards are implemented | `/ogc/v1/conformance` |

How the pieces map to the OpenAPI document: each standard above is a group of paths (`/collections…` Features/Records/Tiles, `/processes…` and `/jobs…` Processes, `/conformance`, `/openapi`); every process id becomes its own `/processes/<id>/execution` path with its input schema, so Swagger UI shows each calculation with a ready-to-edit request body. Process ids:

- Read-only (open): `watersupply-indicators`, `housing-indicators`, `urban-heat-indicators`, `builtup-indicators`, `climate-effects`, `neighbourhood-preview`.
- Write (staff, async): `sky-view-factor`, `land-surface-temperature`, `thermal-comfort`, `degree-of-urbanisation`, `network-accessibility`, `price-model-fit`, `price-model-reprice`, `climate-run-recalculate`.

The map's own endpoints live under `/map/` (see `api-routes.md`): frontend plumbing, not a public API.

## Feature provider (`ogcapi/provider.py`)

Collections use `CrossTwinProvider`, a subclass of pygeoapi's `PostgreSQLProvider`. A plain `/items` page (no `sortby`, `properties`, `skipGeometry`, `q`, `filter`, `datetime`, `resulttype=hits`; output CRS CRS84, EPSG:3857 or the storage CRS) is built by one PostGIS statement (`json_build_object` + `ST_AsGeoJSON`, `ST_Transform` to the output CRS) on pygeoapi's own connection and cached in the `geojson` cache, keyed by `core.cache.layer_version(model)`, so `bump_layer_version()` invalidates it together with the map's GeoJSON. Everything else, and tables over 50 columns, falls back to the stock provider. Same features as the stock provider (tested by comparison); measured on `builtup.Building`, 1 000 features: stock ~0.35 s, uncached ~0.13 s, cached ~0.07 s. The map keeps its own `/map/layers/.../geojson/` (FK display names, zoom simplification, no paging).

## Processes

`ogcapi/processes/` (`PROCESSORS`, `WRITE_PROCESS_IDS`). Each process calls the **same function as the map tool or dashboard** (`compute_*`, `*_payload`, `create_run`, `recalculate_run`), so results cannot drift (parity tests). Every result carries `provenance`: process id and version, inputs, git commit and whether the tree was dirty.

- **Read-only what-ifs** (6): `watersupply-indicators`, `housing-indicators`, `urban-heat-indicators`, `builtup-indicators`, `climate-effects`, `neighbourhood-preview`. Open `POST .../execution`, answered at once, **no job row, no write** (DAG contract rule 8; a test counts the SQL).
- **Staff-only writers** (8, async jobs): `sky-view-factor`, `land-surface-temperature`, `thermal-comfort`, `degree-of-urbanisation`, `network-accessibility`, `price-model-fit`, `price-model-reprice`, `climate-run-recalculate`.

A write job: `POST /ogc/v1/processes/<id>/execution` with `Prefer: respond-async` and either a logged-in staff session + the `X-CSRFToken` header, or `Authorization: Bearer <token>` (see Decisions). `201` + `Location: /ogc/v1/jobs/<id>`; poll the job, then `/jobs/<id>/results?f=json`. `DELETE /jobs/<id>` is staff only. `ogcapi/auth.py` returns 401 (not logged in) / 403 (not staff, or CSRF failed) as OGC exceptions. The job row (`ogcapi.Job`, table `jobs`) also stores the inputs, the process version and the submitting user. A `thermal-comfort` job links its `ThermalComfortRun` through `job_id`.

Jobs run in a thread of the web process (`ogcapi/manager.py`, one submission at a time), each with its own database connection. SOLWEIG keeps its one-GPU-run-at-a-time rule.

## Decisions (ADR)

- **pygeoapi inside Django, not a second service**: one login (the Django session), one deployment, direct use of the calculation code. Cost: pygeoapi's Django integration needs three workarounds in `ogcapi/urls.py` (prefix strip, lazy loading, `TileMatrixSets/<id>`); re-check them on every upgrade.
- **API design rules (NL API Design Rules)**: `/v1` path prefix, `API-Version` response header (`ogcapi/config.py::API_VERSION`), no trailing slashes. Every answer of `ogc_dispatch` (`ogcapi/urls.py::_finish`), including 401/403/404 and 304, carries `API-Version`.
- **CORS** is done in `ogc_dispatch`, not by pygeoapi (its `cors` switch only works in its Flask/Starlette apps, not under Django): `Access-Control-Allow-Origin` from `OGC_API_CORS_ORIGINS` (default `*`, an open data API, API Strategie 3.7.2), never with credentials; preflight `OPTIONS` answers 204. Staff writes are same-origin (session + CSRF). `OGC_API_CORS=false` switches it off.
- **Conditional GET**: every 200 GET/HEAD (except `/jobs`, `private, no-store`) gets a weak `ETag` (hash of the body), `Cache-Control: no-cache` and `Vary: Accept, Accept-Crs`; a matching `If-None-Match` gives 304 (API Strategie API-43). It saves bandwidth, not server work.
- **CRS negotiation (deviation from API-40)**: `crs=` / `bbox-crs=` (OGC Part 2) are primary; an `Accept-Crs` header (`EPSG:4258` or `<uri>`, allowed: CRS84, 4326, 3857, 4258, 28992) is mapped to `crs=` on `/items` when `crs` is absent; a CRS outside that list gives 406 (API-41). A request with neither gets CRS84, **not** 412 as API-40 says: the OGC default and the newer Geonovum profile agree. ETRS89 (EPSG:4258, API-39) is offered by every collection (`ogc_config.EXTRA_CRS`; served by the stock provider, not the fast path). Axis order for 4258 and 4326 follows the EPSG definition (lat/lon).
- **OpenAPI** is post-processed by `ogcapi/openapi_fix.py` (broken backslash `$ref`s from pygeoapi's Windows URL join, `securitySchemes` `sessionCookie` + `csrfToken` on write processes and `/jobs`, `API-Version` header, `/TileMatrixSets`). Re-lint after pygeoapi upgrades.
- **Authentication**: a staff session (as on the map; writes also need `X-CSRFToken`) **or a bearer token** for scripts (`Authorization: Bearer <token>`, API-13; header only, never the URL, API-58). Tokens are `ogcapi.ApiToken` rows holding only the SHA-256, issued once by `uv run python manage.py ogc_token create <staff user> --name <what for> [--days 90]` (`list`, `revoke <id>`); a token acts as its staff user, expires (default `OGC_API_TOKEN_DAYS`), needs no CSRF token and works only at `/ogc/v1`. This is not the OAuth 2.0 rights delegation of API-52: it is a static credential per script (comply-or-explain, revisit when third parties write). `X-Api-Key` for identifying anonymous clients is not used.
- **Rate limiting (API-44/45)**: `core/ratelimit.py`, fixed windows per client address on the Django cache: open what-if executions `OGC_API_RATE_PROCESSES` (30/m), every other `/ogc/` request `OGC_API_RATE_DEFAULT` (600/m), staff exempt. Answers carry `X-Rate-Limit-Limit/-Remaining/-Reset` (seconds left; names as the Strategie's table, which only summarises them in section 16, to be checked against the page) and 429 + `Retry-After`. **Production needs two settings** (`manage.py check --deploy` warns, `core/checks.py`): behind a reverse proxy every request has the proxy's address, so without `RATE_LIMIT_IP_HEADER=HTTP_X_FORWARDED_FOR` all visitors share one budget and get 429 together; the client is read from the *right* of that header, `RATE_LIMIT_TRUSTED_PROXIES` entries in (default 1: a proxy that appends or overwrites; 2 for CDN + proxy), so entries a visitor prepends are ignored; set it to the number of proxies of yours that really append, and make sure the outermost one does not pass a visitor-supplied header through unchanged. And `LocMemCache` counts per worker, so with several workers set `REDIS_URL` (`uv add redis`): the default cache, which also holds the layer versions, then is shared. Off with `RATE_LIMIT_ENABLED=false`; off in `settings_test`.
- **Versioning and deprecation (section 4, API-21)**: semantic `API_VERSION`, history and policy in `docs/API_CHANGELOG.md`; a deprecated path is registered in `ogcapi/deprecations.py` and then answers with `Warning: 299`, `Sunset` and `Link: rel=successor-version`. Nothing is deprecated yet.
- **Error format: OGC API exceptions, not RFC 9457 `application/problem+json`.** The NL rules ask for problem+json, but OGC API conformance (and the ETS) expects `{"code", "description"}`, and pygeoapi, QGIS and other clients rely on it. Our own errors (`ogcapi/auth.py`) follow the same shape. Revisit if Geonovum's profile for OGC APIs mandates problem+json.
- **Read-only what-ifs are open, writes are staff-only**, as on the map. Writers are asynchronous because they take minutes (SVF, LST, SOLWEIG, price model).
- **Large collections** (`naming.LARGE_COLLECTIONS`) skip the feature count (`count: false`).

## Production

- Serve over **HTTPS** and set `OGC_API_BASE_URL` to the public URL (e.g. `https://twin.example.org/ogc`): it ends up in every link, the OpenAPI `servers` and the catalogue records. Regenerate with `ogc_config` afterwards.
- Env-driven hardening in `DigitalTwin/settings.py` (all off by default): `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, `HTTPS_ONLY=true` (SSL redirect, secure cookies, HSTS), `SECURE_PROXY_SSL=true` behind a TLS proxy. Needed so staff POSTs to the write processes work over HTTPS. `tiler.py` reads `TITILER_CORS_ORIGINS` and `TITILER_ALLOWED_ROOTS` (`?url=file://` only inside `<repo>/cogs` plus these folders; `/docs` and `/openapi.json` only with `DEBUG=true`). See `.env_template`.
- `GET /ogc/v1/jobs*` is staff-only (a job row holds its inputs and submitter); the importer (`/importer/`) is staff-only (`importer/auth.py`).
- Keep `OGC_API_MAX_ITEMS` modest; tiles carry all columns of a collection and have no row cap yet (`TODO.md`).
- Run `uv run python tools/check_postgres.py`: it warns if PostGIS lacks `ST_AsMVT`.

## Conformance checks (run by hand)

The server must be running (`http://127.0.0.1:8000/ogc/v1`).

- **OGC ETS** (TEAM Engine, needs Docker or Java): Features `ogcapi-features-1.0` and Processes `ogcapi-processes-1.0` against `http://127.0.0.1:8000/ogc/v1`. Known caveat: the ETS posts to `/execution` without authentication, so the write processes answer 401; run it with the six read-only processes in mind.
- **NL API Design Rules**: lint `ogcapi/generated/openapi.json` with Spectral and the Geonovum ruleset (needs Node): `npx @stoplight/spectral-cli lint ogcapi/generated/openapi.json --ruleset https://static.developer.overheid.nl/adr/ruleset.yaml`.
- **Manual**: load `administrative-province` in QGIS (OGC API - Features, check the EPSG:28992 layer CRS); `curl` an async job as above; open the map and confirm nothing changed.

## Tests

`ogcapi/tests/`: `test_features.py`, `test_records.py`, `test_processes.py` (parity with the dashboards, descriptions, read-only SQL check), `test_jobs.py` (auth, async job, provenance), `test_tiles.py`, `test_api_rules.py` (CORS, API-Version, ETag/304, Accept-Crs, OpenAPI fixes). The base classes generate a config into a temp dir. They are `SimpleTestCase` (autocommit) because pygeoapi reads through its own connection; clean up what a test creates.
