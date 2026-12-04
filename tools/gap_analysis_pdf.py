"""Regenerates docs/Geonovum_NLDT_gap_analysis.pdf (the PDF had no source).

    uv run python tools/gap_analysis_pdf.py out.html
    chrome --headless --no-pdf-header-footer --print-to-pdf=docs/Geonovum_NLDT_gap_analysis.pdf out.html

Statuses are the assessment of 1 December 2026, updated 3 December 2026 for the OGC API work.
"""
import html, sys
M, P, X = 'Match', 'Partial', 'Missing'
CL = {M: '#c8e6c9', P: '#fff2c0', X: '#f8cdc8'}
D = '-'

checklist = [
('Core values (CV1-CV10)', [
('CV1','Purpose-driven, for common good',P,'README and DPSIR framing give a scope.','No explicit common-good purpose statement.'),
('CV2','Actively open and transparent',P,'docs/DATA_SOURCES.md lists 87 datasets; calculations and model stamps documented. Data and calculations are now published through OGC API with a licence field (CC BY-NC-SA 4.0, configurable).','Code licence is CC BY-NC-SA, which forbids commercial use and is not open in Geonovum\'s sense.'),
('CV3','Fair, qualitative, and inclusive',P,'Importer stores source, measurement_method and method stamps; equations documented in functions_and_equations.tex.','No agreed quality levels, no periodic bias checks, no inclusivity review.'),
('CV4','Robust and secure',P,'Django login, staff gating of write actions, CSRF. OGC write processes are staff-only with CSRF enforced (401/403 as OGC exceptions).','No independent security review, no availability plan; read APIs are anonymous.'),
('CV5','People at the centre, human in the loop',P,'What-ifs never write; staff-only actions are gated; write jobs record who submitted them.','No independent trusted third party supervising compliance.'),
('CV6','Stakeholders actively involved',X,D,'No participatory design process or stakeholder input recorded in the repo.'),
('CV7','Effectively governed',P,'CITATION.cff names the authors.','No per-component ownership, governance or responsibility assignment.'),
('CV8','Federated',X,D,'Single central database; no federation or connection to other twins.'),
('CV9','Using open standards',M,'PDOK WFS/WCS/WMS and OGC API (BGT) in; COGs via TiTiler; GeoJSON, OGC API Features/Records/Processes/Tiles out; PostGIS/Django, no vendor lock-in.',D),
('CV10','Adaptive',M,'DAG with signal cascades recomputes dependents; importer refreshes data; what-if and climate scenario runs.',D),
]),
('Architecture principles (AP1-AP10)', [
('AP1','Aligned with related frameworks',M,'Builds on INSPIRE-harmonised sources: BAG, BGT, BRT, AHN, CBS, Natura 2000.','EU Data Act / AI Act / eGovERA alignment not assessed.'),
('AP2','Domain-oriented, decentralized system',P,'Apps separated by domain.','Ownership stays inside one monolith, not at the source.'),
('AP3','Data as a product',P,'Layer catalog at /map/layers/; OGC API Records catalogue with a DCAT-AP-NL record per dataset (licence, publisher, update date).','No SLAs, shelf-life or public-value fields.'),
('AP4','Self-service data infrastructure',X,D,'No federated catalogue, identity or access control for other parties to join.'),
('AP5','Federated computational governance',X,D,'No audit log, automated authorisation policy or access logging (the jobs table logs write-process runs only).'),
('AP6','Service Orientation',M,'/map/layers/..., /map/raster/..., /map/climate/... endpoints; /ogc/v1 OGC API services.',D),
('AP7','Open standards',M,'OGC services consumed and published; COG, GeoJSON and MVT produced.',D),
('AP8','Data sovereignty is safeguarded',X,D,'No per-dataset terms of use; owners cannot set consumption conditions.'),
('AP9','Data quality is known',P,'Method, source and year stored per row in many models.','No field-level lineage or reliability; urban_heat rasters (MRT, UTCI, SVF, LST) still lack source/method fields (TODO).'),
('AP10','The system is reliable',X,D,'No participant roles or conditional-sharing framework.'),
]),
('Implications (IM1-IM8)', [
('IM1','Self descriptions',P,'Layer catalog JSON; OGC API collection descriptions and Records (title, description, keywords, licence, publisher, bbox, update date).','No quality, terms of use or semantics returned with each product; schema titles and units incomplete (TODO).'),
('IM2','Lineage',P,'Importer rows store source key; Accessibility stores its network snapshot; every process result carries provenance (inputs, process version, git commit, dirty flag); jobs store inputs, version and submitter; records list prov:wasDerivedFrom sources.','Not uniform across stored rows; no provenance record of processing steps for the map\'s own tools.'),
('IM3','Quality framework',P,'Tests and reproducibility rules.','No framework defining quality standards and levels for data and models.'),
('IM4','Reuse',M,'Imports existing national datasets instead of building new ones.',D),
('IM5','Describe specific domain context',P,'Models and help text; records carry theme, keywords and DAG edges for processes.','No explicit per-product context or ontology.'),
('IM6','Ensure discoverability',P,'OGC API Records catalogue (/ogc/v1/collections/catalogue) with DCAT-AP-NL properties and free-text search; /map/layers/ and importer catalog.','No federated catalogue; no CSW; catalogue not yet harvested by another catalogue.'),
('IM7','Conscious choices in automation',M,'uv.lock pins dependencies; choices documented in docs/claude/* (docs/claude/ogc-api.md records the OGC API decisions).',D),
('IM8','API Designrules',P,'/ogc/v1 prefix, API-Version header, OpenAPI 3.0 document, strict trailing-slash rule, CORS, paged collections with links.','OGC API exceptions instead of RFC 9457 problem+json (documented deviation); OpenAPI not yet linted with the ADR Spectral ruleset; the map API (/api/...) is unversioned.'),
]),
('Appstore criteria (AS1-AS6)', [
('AS1','Technical compatibility and reliability',P,'Test suite; PostGIS pinning; /ogc/v1/conformance declares the implemented conformance classes.','OGC ETS (TEAM Engine) not yet run.'),
('AS2','Transparency and explainability of algorithms and logic',M,"DAG, DAG_COVERAGE.md, functions_and_equations.tex, '?' help on indicator cards.",D),
('AS3','Legal and ethical compliance',P,'Source terms respected (Funda/Pararius not scraped).','No AI Act, Data Act or GDPR assessment.'),
('AS4','Reproducibility and traceability of results',M,'Deterministic pure functions, named cited constants, pinned tests, uv.lock, CITATION.cff; OGC job results carry provenance.',D),
('AS5','Management aspects (lifecycle, maintenance)',M,'Migrations, versioned releases, tests, TODO.md.',D),
('AS6','User experience and feedback',X,D,'No feedback channel; no usability study in the repo.'),
]),
]

tech = [
('OGC API Features','Data building block (interface of the Data service)','OGC API Features Part 1 and Part 2 (CRS) at /ogc/v1/collections/<id>/items: one collection per vector model, CRS84 default, EPSG:28992/4326/3857 on request. Part 4 (transactions) deliberately not exposed. Proxies with filtering managers are not published. Own tests only; ETS not run.',M),
('OGC API Records','Foundation: catalogue service','Catalogue collection with record-core records (datasets, rasters, processes, cited sources) at /ogc/v1/collections/catalogue',M),
('OGC API Processes','Computational Models building block','/ogc/v1/processes: 6 open read-only what-ifs (sync) and 8 staff-only calculations (async jobs, /jobs). Same code as the map tools',M),
('OGC SensorThings API','Data building block: sensor service','None. Live weather comes from an Open-Meteo REST proxy; no sensor ingestion',X),
('Data service over API/HTTPS','Data building block','REST-style endpoints; production HTTPS/host settings documented (docs/claude/ogc-api.md) but ALLOWED_HOSTS still empty in settings',P),
('IDSA Dataspace Connector with Catalog, Contract Negotiation and Transfer Process protocols','Foundation / Data: dataspace infrastructure','None; single central instance',X),
('Federated catalogue or index','Foundation (AP4, IM6)','None (a local Records catalogue exists, nothing harvests or federates it)',X),
('Identification, authentication and authorisation facility','Foundation; capability Identification and Authorization','Django session login; staff vs anonymous only (also for OGC write processes); no SSO or per-user access rights',P),
('Registry of semantics, data models and ontologies, with linking between models','Foundation','None; semantics live in Django models and docs',X),
('API Design Rules (Kennisplatform API\'s)','Implication IM8','/v1 prefix, API-Version header, OpenAPI 3.0, strict slashes for /ogc/v1; OGC exception format instead of problem+json; Spectral lint not yet run; map API unversioned',P),
('NL-SBB vocabulary standard','Contract in the ArchiMate model (concept framework)','Not used; no concept or vocabulary mapping',X),
('LOD specification and sensor protocol','Contracts in the ArchiMate model','None; 2D geometries and AHN rasters, no LOD-based 3D',X),
('eGovERA 6.1.0 alignment: metadata management, audit, observability, monitoring','Foundation, alignment of all blocks','Per-request query stats middleware; job table for write processes; catalogue metadata; no audit log or monitoring',P),
('Capability Describe (metadata: meaning, origin, timeliness, use)','Capabilities chapter','Source/method/year fields on many rows; one DCAT-AP-NL record per dataset (description, licence, publisher, last update, source datasets); no terms of use or quality fields',P),
('Capability Find and Bind (discover, filter, retrieve)','Capabilities chapter','Records search (q=, filters) over the catalogue, then retrieval through Features, Tiles or Processes links; layer catalog and importer catalog in the UI',M),
('Capability Time travel','Capabilities chapter','Year-keyed records, population projections, stored climate runs; no general as-of view',P),
('Capability Reproduction (exact earlier state with model settings)','Capabilities chapter','Method stamps and stored run parameters; job rows keep inputs, process version and submitter; no restorable state snapshots beyond the what-if backup',P),
('Capability Manage (edits recorded: what, when, by whom)','Capabilities chapter','Map editing with backup/restore; no per-edit audit trail',P),
('Capability Integration (link by location or admin key)','Capabilities chapter','PostGIS spatial joins, admin hierarchy, CBS and PDOK codes',M),
('Capabilities Calculation, Simulation, Prediction (documented, transparent)','Capabilities chapter','DAG with documented equations, what-if sliders, SOLWEIG, hedonic price model, population projections',M),
('Capability Explainability','Capabilities chapter',"'?' help on indicator cards, functions_and_equations.tex, DAG coverage; process records list their DAG edges",M),
('Capability Orchestration (sequence of sense, calculate, analyse, visualise)','Capabilities chapter','Signal-driven DAG cascades; no workflow engine',P),
('Capability Visualisation: 2D/3D viewers, dashboards, AR/VR/XR','Visualisation building block','2D map plus indicator dashboards; deck.gl 3D only assessed',P),
('Appstore recipe / module packaging with assessment criteria','Appstore building block','Not packaged as a module; see AS1-AS6',X),
('Dataspace alignment (ZoN, FDS, EU dataspaces)','Ecosystem chapter','Consumes PDOK and CBS open data; not a dataspace participant',P),
('DCAT-AP-NL metadata (W3C DCAT, DCAT-AP 3.0, PROV, dcterms), as JSON and Turtle','AppStore: sample record, chapter 3','dct:/dcat:/prov: properties and distributions inside each Records record (JSON); no Turtle serialisation; not validated against the profile\'s SHACL shapes',P),
('OGC API Records as the App Store catalogue (record-core, GeoJSON records)','AppStore roadmap phase 1; sample record','record-core GeoJSON records for datasets, rasters, processes and sources; no module (recipe) records and not registered with an App Store',P),
('Data offered through OGC API *, WMS/WFS as interim','AppStore roadmap phase 1','Vector data through Features and vector Tiles (MVT); catalogue through Records; rasters only as TiTiler COG tiles linked from records (no OGC API Coverages)',P),
('OGC API Processes for calculation modules (/processes, POST /execution, async via 201/202, Location polling, subscriber callbacks)','AppStore roadmap phase 2; Cook, Recipe','Processes with descriptions and examples; async execution answers 201 with Location and /jobs polling; job results and DELETE. Subscriber callbacks are not enabled or tested',P),
('OGC API Common: landing page, /conformance, OpenAPI 3.0 at /api','CookBook and Cook servers','Landing page, /conformance and OpenAPI 3.0 (/ogc/v1/openapi) in place; the path is /ogc/v1/openapi, not /api',M),
('Recipe (OGC Recipe 0.3 draft, JSON): ingredients, processing nodes linking to processes, licence, semver version, tags','Recipe, CookBook','CrossTwin\'s DAG is internal (core/DAG.dot, signals); process records list DAG edges but there is no exportable recipe',X),
('CookBook: versioned REST service (/cookbook/v1) to list, upload, replace, delete recipes','CookBook','None',X),
('Cook: DAG execution engine over process nodes; Open Workflow Specification 1.0.3','Cook','Comparable idea (DAG of dependent calculations) but run by Django signals inside one database, not portable or federated',P),
('Data stays at the source; apps read from the source and publish results as standard data','AppStore chapter 5','Importer copies external data into the local PostGIS database; results published as standard data through OGC API',P),
('API-first, loose coupling, cloud-native containerised microservices, HTTP as base communication','AppStore chapter 5','HTTP APIs and a separate tiler service; monolithic Django app, no containers',P),
('Data stored within the EU','AppStore chapter 5 (sovereignty)','Not determined: deployment is local, no hosting statement',P),
('All App Store actions logged (logboek dataverwerking)','AppStore roadmap phase 3','No audit log (write-process jobs are stored, nothing else)',X),
('Federated catalogues (no-wrong-door search)','AppStore roadmap phase 3','None',X),
]

stack = [
('Spatial database','PostgreSQL + PostGIS (GeoDjango), EPSG:28992; PostGIS ST_AsMVT for vector tiles'),
('Backend','Django 5.2 on Python 3.12; pygeoapi 0.24 mounted at /ogc/v1; FastAPI + TiTiler for rasters'),
('Geospatial libraries','GDAL, GeoPandas, rasterio, pyogrio, OWSLib, rio-cogeo, pandana, statsmodels, pygeoapi (SQLAlchemy, GeoAlchemy2, TinyDB)'),
('Raster format','Cloud Optimized GeoTIFF, served as tiles by TiTiler'),
('Map client','Mapbox GL JS v3 (proprietary licence, token); deck.gl and MapLibre migration only assessed'),
('Import formats','GeoJSON, Shapefile, GeoTIFF; WFS, WCS, WMS, OGC API, CBS OData; export GeoJSON (map API) and OGC API Features/Tiles (GeoJSON, MVT)'),
('NLDT reference implementations','Node.js with Express (Cook, CookBook), Bruno API collections, ReSpec documents; informational, not required of other twins'),
('Environment','uv.lock pinned dependencies; no Dockerfile, no CI workflow, Windows .bat setup scripts'),
('Background jobs','In-process threads: core/background.py and the OGC API job manager (jobs table, ogcapi/manager.py); no queue'),
('Licence','CC BY-NC-SA 4.0 for the code; Mapbox GL JS proprietary; OGC API metadata licence configurable (default CC BY-NC-SA 4.0)'),
]

steps = [
'<b>Done (OGC API, v0.8.0):</b> Features, Records with DCAT-AP-NL properties, Processes (open what-ifs, staff-only async calculations), vector Tiles and Common under /ogc/v1, following the API Design Rules for paths and headers. See docs/claude/ogc-api.md.',
'1. Run the conformance checks: OGC ETS (Features, Processes) and the ADR Spectral ruleset on ogcapi/generated/openapi.json (IM8, AS1); decide on problem+json versus OGC exceptions.',
'2. Richer dataset descriptions (IM1, IM2, AP3, AP9): quality notes and terms of use per record; titles and units in the layer schemas; source/method fields on the urban_heat rasters.',
'3. Licence (CV2, CV9): decide whether CC BY-NC-SA fits the NLDT Appstore goal.',
'4. Governance and legal (CV4, CV7, AS3): short statements of purpose, component ownership, AI Act and GDPR scope.',
'5. Technical: per-user rights and an audit log (AP5, eGovERA), Turtle/SHACL validation of the DCAT-AP-NL records, OGC API Coverages for rasters, recipe export of the DAG, and a decision on a dataspace connector (IDSA).',
'Structural gaps needing an architecture decision: CV8, AP4, AP5, AP8, AP10 (federation, connector/data-space layer, access and audit logging).',
]

def counts(rows):
    c = {M:0,P:0,X:0}
    for r in rows: c[r[2]] += 1
    return c
allrows = [r for _, rs in checklist for r in rs]
cc = counts(allrows)
tc = {M:0,P:0,X:0}
for r in tech: tc[r[3]] += 1
assert len(allrows)==34 and len(tech)==38, (len(allrows), len(tech))
e = html.escape
def pill(s): return f'<td class="st" style="background:{CL[s]}">{s}</td>'
out = ['<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>CrossTwin vs Geonovum NLDT checklist</title><style>',
'@page{size:A4 landscape;margin:12mm}body{font-family:Arial,Helvetica,sans-serif;font-size:9pt;color:#111}',
'h1{text-align:center;font-size:20pt;margin:0 0 6px}h2{font-size:14pt;margin:18px 0 6px;break-after:avoid}',
'table{border-collapse:collapse;width:100%;margin-bottom:10px}th{background:#37474f;color:#fff;text-align:left;padding:4px 6px;font-size:9pt}',
'td{border:1px solid #777;padding:3px 6px;vertical-align:top}tr{break-inside:avoid}td.st{font-weight:bold;white-space:nowrap}',
'.sum{margin:10px auto;border-collapse:collapse;width:auto}.sum td{border:1px solid #999;padding:6px 18px;font-weight:bold;font-size:11pt;text-align:center}',
'.sec{break-before:page}p.s{margin:2px 0}',
'</style></head><body>',
'<h1>CrossTwin vs Geonovum NLDT checklist</h1>',
'<p>Checklist: Geonovum NLDT Architectuur v0.8.3, 34 items (27 November 2026). First assessment of the CrossTwin repository on 1 December 2026, from its docs, importer, API routes and settings. <b>Updated on 3 December 2026</b> after the OGC API publication (version 0.8.0: Features, Records, Processes, Tiles at /ogc/v1), from the code, tests and docs; the OGC ETS and the Spectral ruleset were not yet run, and the running app was not tested externally. <b>Partial</b> means a mechanism exists but is not systematic or user-facing.</p>',
f'<table class="sum"><tr><td style="background:{CL[M]}">Match: {cc[M]}</td><td style="background:{CL[P]}">Partial: {cc[P]}</td><td style="background:{CL[X]}">Missing: {cc[X]}</td><td style="background:#d3d3d3">Total: 34</td></tr></table>',
'<p>Changes since 1 December: IM8 moved from Missing to Partial; the other statuses are unchanged, with the evidence extended for CV2, CV4, CV5, AP3, AP5-AP7, IM1, IM2, IM5, IM6, AS1 and AS4. Technical table: 10 rows changed status (see the counts below).</p>']
for i,(title, rows) in enumerate(checklist):
    out.append(f'<h2>{e(title)}</h2><table><tr><th style="width:5%">#</th><th style="width:20%">Requirement</th><th style="width:7%">Status</th><th style="width:34%">What CrossTwin has</th><th style="width:34%">Gap</th></tr>')
    for n,req,st,has,gap in rows:
        out.append(f'<tr><td><b>{n}</b></td><td>{e(req)}</td>{pill(st)}<td>{e(has)}</td><td>{e(gap)}</td></tr>')
    out.append('</table>')
out.append('<h2 class="sec">Technical requirements: named by the NLDT repository vs CrossTwin</h2>')
out.append('<p><b>Source.</b> github.com/Geonovum/NLDT-Architectuur (main branch, read 3 December 2026): chapters 5 to 7 and the ArchiMate model; plus nLDT-AppStore, nLDT-Recipe, nLDT-Cook and nLDT-CookBook. The architecture is a reference architecture and names only a few concrete technologies: OGC API Features, Records and Processes, OGC SensorThings API, the IDSA dataspace connector and its protocols, API Design Rules, NL-SBB, and eGovERA 6.1.0. Generic eGovERA example text is excluded. The capability rows are the architecture\'s functions, judged here against CrossTwin; the status is my assessment, updated 3 December 2026 for the OGC API work.</p>')
out.append('<table><tr><th style="width:24%">Technology / capability named by NLDT</th><th style="width:17%">Where in NLDT</th><th style="width:51%">CrossTwin</th><th style="width:8%">Status</th></tr>')
for name,where,cw,st in tech:
    out.append(f'<tr><td><b>{e(name)}</b></td><td>{e(where)}</td><td>{e(cw)}</td>{pill(st)}</tr>')
out.append('</table>')
out.append(f'<p>Technical items: Match {tc[M]}, Partial {tc[P]}, Missing {tc[X]}, total {len(tech)} (1 December: Match 3, Partial 16, Missing 19).</p>')
out.append('<h2>CrossTwin stack not prescribed by NLDT (for reference)</h2><table><tr><th style="width:20%">Area</th><th>CrossTwin</th></tr>')
for a,v in stack: out.append(f'<tr><td><b>{e(a)}</b></td><td>{e(v)}</td></tr>')
out.append('</table><h2>Suggested first steps</h2>')
for s in steps: out.append(f'<p class="s">{s if s.startswith("<b>") else e(s)}</p>')
out.append('</body></html>')
open(sys.argv[1],'w',encoding='utf8').write('\n'.join(out))
print(cc, tc)
