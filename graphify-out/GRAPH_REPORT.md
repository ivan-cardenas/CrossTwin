# Graph Report - CrossTwin  (2026-12-09)

## Corpus Check
- 248 files · ~377,258 words
- Verdict: corpus is large enough that graph structure adds value.

## Summary
- 4775 nodes · 9533 edges · 286 communities (213 shown, 60 thin omitted)
- Extraction: 92% EXTRACTED · 8% INFERRED · 0% AMBIGUOUS · INFERRED: 792 edges (avg confidence: 0.92)
- Token cost: 0 input · 0 output

## Community Hubs (Navigation)
- Builtup Signals and Canyons
- Water Supply Models and Signals
- Map Layers and Events
- PhysicalEnv Signals and DSM
- Map Views and Charts
- SOLWEIG Meteorology Inputs
- Map Editing Backup
- Green Spaces and Heat Indicators
- Water Supply Indicators
- Water Supply Chain Equations
- Landing City Builder
- Live Weather Service
- Core Console and Views
- Urban Heat Raster Models
- Soil Infiltration (SCS)
- Administrative Units
- Land Cover and Albedo
- Urbanisation Grid Refresh
- Building Heights and SVF Inputs
- SOLWEIG Views
- Housing Signals and Property
- PhysicalEnv Admin and Models
- Edited DSM COG
- Architecture Diagrams Tooling
- LST Grid
- Urbanisation Dashboard and What-if
- External Data Import Core
- SOLWEIG Pipeline
- Editable Layer Settings
- External Catalog and Console
- Housing Indicators
- Landing Plan Layout
- Spatial Parent Index
- Housing Models and Admin
- Map Style Overrides
- LST SMW Equations
- Builtup Indicators
- External Data Enrichment
- LST Pipeline and NDVI
- Landing Scroll Wiring
- Import Page UI
- Map Page Templates
- Population Projections
- File Upload Importer
- PhysicalEnv Views
- Example DB Packaging
- OSM Importer
- LST Earth Engine Inputs
- Indicator Help and Water JS
- Raster COG Export
- KNMI Importer
- Map Edit Journal Signals
- LST Views
- Thermal Comfort Tool JS
- Raster Styles
- Nature Models
- Interpolated Weather Rasters
- Map Initialisation
- Housing Chain Equations
- Population Cascade Signals
- Layer Cache Versioning
- Landing Scene Renderer
- Map Calculation Cards
- Map Editor JS
- Housing Panel JS
- LST Tool JS
- Bulk Import Finalizers
- Map Settings Models
- DSM Patch Overlay
- Heat Panel JS
- Landing Camera Stages
- Weather Pill
- Model Registry and Upload Form
- Map Frontend Config
- Map Page Wiring
- SVF Tool JS
- Postgres Check Tool
- Degree of Urbanisation Views
- Builtup Models
- Landing Page Docs
- Info Popover
- Population Dock Panels
- SOLWEIG Raster Inputs
- Weather Raster Views
- DEGURBA Classifier
- Builtup Indicator Cards
- Degree of Urbanisation Tool JS
- Sky View Factor
- Meteorology Model
- Bulk Writer
- Feature Editor Form
- Green Area Land Cover
- Population Projection Model
- Background Worker
- Earth Engine Auth
- Builtup Dashboard JS
- Console Feed JS
- Map Settings JS
- Indicator Help Tag
- Version Labels
- HILUCS Land Use Codes
- Architecture Export
- Non-Revenue Water
- Street Canyon Equations
- GEE Importer
- Layer and Tree Styles
- Fill Tree Heights Command
- DB Stats Command
- Query Stats Middleware
- Deferred Cascades
- Land Cover Styles
- Environmental Costs
- Supply Security Equations
- Upload Templates
- App Icon 512
- Energy Models
- Importer Geometry Utils
- Humidity Raster
- Precipitation Raster
- Temperature Raster
- Admin Unit Point Lookup
- App Icon 192
- Django Settings
- Housing App Config
- CBS Importer
- FK Lookup Resolution
- Manage Entry Point
- Style Suggestions
- Water Supply App Config
- Weather App Config
- Geo Area Helper
- Apple Touch Icon
- Favicon 16
- Favicon 32
- Energy App Config
- Importer App Config
- Nature App Config
- Request Profiler
- Urban Heat App Config
- Admin Unit Resolver
- City Name JS
- Draggable Overlays
- Model Selector JS
- ASGI Config
- WSGI Config
- Import Templates
- Setup and Example Data
- Housing Affordability Gaps
- Household Size Edges
- Water Loss Edges
- Province Raster Generation
- Core Admin
- HTTP Method Decorator
- Core Models
- URL Config
- Energy Views
- Importer Admin
- Importer Models
- Explore Filters
- MainMap Admin
- Feature Form Template
- Nature Views
- Project Package
- PostGIS Test Runner
- GET Decorator
- Style Suggestion Doc
- TiTiler App
- Infiltration Edge
- PET to NBS Gap
- Community 169
- Community 170
- Community 171
- Community 172
- Community 173
- Community 174
- Community 175
- Community 176
- Community 177
- Community 178
- Community 179
- Community 180
- Community 181
- Community 182
- Community 183
- Community 184
- Community 185
- Community 186
- Community 187
- Community 188
- Community 189
- Community 190
- Community 191
- Community 192
- Community 193
- Community 194
- Community 195
- Community 196
- Community 197
- Community 198
- Community 199
- Community 200
- Community 201
- Community 202
- Community 203
- Community 204
- Community 205
- Community 206
- Community 207
- Community 208
- Community 209
- Community 210
- Community 211
- Community 212
- Community 213
- Community 214
- Community 215
- Community 216
- Community 217
- Community 218
- Community 219
- Community 220
- Community 221
- Community 222
- Community 223
- Community 224
- Community 225
- Community 226
- Community 227
- Community 228
- Community 229
- Community 230
- Community 231
- Community 232
- Community 233
- Community 234
- Community 235
- Community 236
- Community 237
- Community 238
- Community 239
- Community 243
- Community 244
- Community 245
- Community 246
- Community 247
- Community 248
- Community 249
- Community 250
- Community 251
- Community 252
- Community 253
- Community 254
- Community 255
- Community 258
- Community 262
- Community 263
- Community 264
- Community 268
- Community 269
- Community 271
- Community 273
- Community 274
- Community 275
- Community 276
- Community 277
- Community 278
- Community 279
- Community 280
- Community 281
- Community 282
- Community 283
- Community 284
- Community 285

## God Nodes (most connected - your core abstractions)
1. `City` - 73 edges
2. `Neighborhood` - 72 edges
3. `Building` - 57 edges
4. `Property` - 46 edges
5. `neighborhoods_within()` - 43 edges
6. `ImportResult` - 41 edges
7. `problem()` - 40 edges
8. `Province` - 38 edges
9. `render()` - 37 edges
10. `LandCoverVector` - 36 edges

## Surprising Connections (you probably didn't know these)
- `New_Green_Area -> LandCover (editor green spaces)` --semantically_similar_to--> `Urban-fabric buffer around editor buildings (urbanize_around / release_ring)`  [INFERRED] [semantically similar]
  TODO.md → README.md
- `Importer system (file upload + external catalog)` --conceptually_related_to--> `earthengine-api / openeo`  [INFERRED]
  README.md → requirements.txt
- `build_landcover_style_and_legend()` --uses--> `LandCoverVector`  [INFERRED]
  mainMap/styles/landCoverStyles.py → physicalEnv/models.py
- `Actions menu (import, calculate for this view, year selector)` --references--> `Import Public Data page`  [INFERRED]
  mainMap/templates/mainMap.html → importer/templates/importer/external_data.html
- `Feature editor side-panel form` --conceptually_related_to--> `Signal-driven computation`  [INFERRED]
  mainMap/templates/mainMap/partials/feature_form.html → README.md

## Import Cycles
- None detected.

## Hyperedges (group relationships)
- **Climate scenario flow** — weather_templates_weather_partials_climate_panel_climate_scenarios_panel, mainmap_templates_mainmap_partials_climate_effects_climate_effects_table, mainmap_templates_mainmap_partials_climate_run_climate_scenario_run_partial, mainmap_templates_mainmap_partials_climate_run_list_stored_climate_runs_list [EXTRACTED 0.85]
- **Indicator side panels** — builtup_templates_builtup_partials_indicators_panel_built_up_indicators_panel, housing_templates_housing_partials_indicators_panel_housing_indicators_panel, urban_heat_templates_urban_heat_partials_indicators_panel_urban_heat_indicators_panel, watersupply_templates_watersupply_partials_indicators_panel_water_supply_indicators_panel [EXTRACTED 0.85]
- **Info help popover flow** — templates_partials_info_btn, core_indicator_help, core_static_js_info_popover, templates_indicators_base [EXTRACTED 1.00]
- **Map editing UI (feature form, backup bar, Editing.js, core.editing)** — mainmap_templates_mainmap_partials_feature_form, core_static_js_editing, core_editing [EXTRACTED 1.00]
- **Map settings panel (editable layers + style overrides)** — mainmap_templates_mainmap_settings_card, mainmap_templates_mainmap_partials_map_settings, mainmap_templates_mainmap_partials_settings_editable_row, mainmap_templates_mainmap_partials_settings_style_form, core_static_js_mapsettings [EXTRACTED 1.00]
- **CrossTwin icon composition: physical city, digital wireframe, orbit ring** — core_static_ico_android_chrome_512x512_isometric_city_block, core_static_ico_android_chrome_512x512_cyan_wireframe_grid, core_static_ico_android_chrome_512x512_orbit_ring [INFERRED 0.85]
- **Domain indicator side panels sharing grid + JS pattern** — readme_indicator_dashboard_pattern [INFERRED 0.85]
- **Landing fallback sketch generation flow** — core_static_js_landing_plan, tools_landing_fallback_svg, core_static_img_landing_city_blueprint, mainmap_templates_mainmap_landing [INFERRED 0.85]

## Communities (286 total, 60 thin omitted)

### Community 0 - "Builtup Signals and Canyons"
Cohesion: 0.02
Nodes (129): get_population(), Projected population of `unit` in `year` (its current population if `year` is…, EnvironmentalCosts, The most recent cost record (the model has no province/year), or None., WMSLayerAdmin, baseline_population(), consumption_m3_yr(), cost_per_user_EUR_yr() (+121 more)

### Community 1 - "Water Supply Models and Signals"
Cohesion: 0.03
Nodes (111): neighborhoods_within(), Neighborhood queryset covering the given administrative unit, at any level., Aggregate, mortgage_rate(), Database inputs of the affordability stress (HousingAffordability.save(), the…, (mean WOZ value in EUR, WOZ year) of the neighborhood: that of `year`, else the…, {year: mean % of the headline DNB series (chain.MORTGAGE_HEADLINE)} of the…, (rate %, year it belongs to) the median mortgage of `year` uses; (None, None)… (+103 more)

### Community 2 - "Map Layers and Events"
Cohesion: 0.04
Nodes (108): neighborhoods_near(), neighborhoods_with_residents(), The subset of the given neighborhoods that hold at least one property with…, Neighborhoods holding a property within distance_m of any of the geometries., AvailableFreshWater, OPEX, Water demand and supply security of a run's city in the scenario's population…, ScenarioWaterSecurity (+100 more)

### Community 3 - "PhysicalEnv Signals and DSM"
Cohesion: 0.04
Nodes (85): CityAdmin, DistrictAdmin, NeighborhoodAdmin, ProvinceAdmin, _anchor(), cities_within(), city_of(), province_of() (+77 more)

### Community 4 - "Map Views and Charts"
Cohesion: 0.05
Nodes (81): is_editor_change(), is_restoring(), True inside a map-editor save or delete. Receivers that must react to a user's…, True while restore_backup() runs. Receivers that undo an edit's side effects on…, height_from_dsm(), Height of one (possibly unsaved) building measured from the DSM, or None (no…, building_height(), Record an editor change of one tree or forest (DSMVegetationPatch). source:… (+73 more)

### Community 5 - "SOLWEIG Meteorology Inputs"
Cohesion: 0.05
Nodes (73): Property, dwelling_residents(), Persons in one dwelling (Property.residents): the CBS mean household size of…, building_terms(), city_centres(), dwelling_controls(), dwelling_inputs(), method_label() (+65 more)

### Community 6 - "Map Editing Backup"
Cohesion: 0.03
Nodes (73): access_transform(), annual_rent_series(), area_household_size(), average_household_size(), building_age(), building_age_factor(), class_factors(), class_means() (+65 more)

### Community 7 - "Green Spaces and Heat Indicators"
Cohesion: 0.05
Nodes (58): Look up a Province/City/District/Neighborhood instance by level + name., resolve_admin_unit(), population_params(), (scenario, growth_adjust_pct) from a request's query parameters `pop_scenario`…, params(), The query of a panel view: the request's own parameters (remembered as the…, Pure equations of the Energy sector shared by stored models and dashboards.…, The price fields of an Energy.EnergyTariff (or None) as a plain dict, for the… (+50 more)

### Community 8 - "Water Supply Indicators"
Cohesion: 0.05
Nodes (64): is_extrapolated(), True when the population of `unit` in `year` is not a published CBS value but…, (data, indicators) of one unit and year for the query `params` (population…, calculate_available_freshwater(), calculate_co2_emission(), calculate_collection_ratio(), calculate_coverage(), calculate_drought_area() (+56 more)

### Community 9 - "Water Supply Chain Equations"
Cohesion: 0.06
Nodes (65): allocate(), _background(), _background_job(), _bump(), cell_code(), _cells_over(), _class_population_sql(), classify_grid() (+57 more)

### Community 10 - "Landing City Builder"
Cohesion: 0.06
Nodes (61): _fill(), fill_from_dsm(), fill_under_dsm(), footprint_heights(), _label(), measure(), Building heights from the DSM, for buildings whose source gives none. BAG…, Fill height_m of the stored buildings without one inside the extent of `dsm`… (+53 more)

### Community 11 - "Live Weather Service"
Cohesion: 0.05
Nodes (61): Point-in-polygon lookup: find the smallest administrative unit (Neighborhood >…, resolve_admin_unit_at_point(), Registry key -> override data of every restyled vector layer (one query)., vector_overrides(), admin_unit_at_point(), available_layers(), building_mask(), _building_mask_sql() (+53 more)

### Community 12 - "Core Console and Views"
Cohesion: 0.06
Nodes (58): calculate_canyon_aspect(), calculate_nbs_coverage(), calculate_urban_morphology(), calculate_vegetation_coverage(), classify_pet(), classify_utci(), classify_wbgt(), get_latest_meteorology() (+50 more)

### Community 13 - "Urban Heat Raster Models"
Cohesion: 0.06
Nodes (56): _adds_nothing(), apply_to_daily_rain(), apply_to_day_values(), apply_to_et(), apply_to_weather(), change_tone(), default_analysis_date(), deltas() (+48 more)

### Community 14 - "Soil Infiltration (SCS)"
Cohesion: 0.08
Nodes (50): climate_run_create(), _heat_inputs(), The observed hour (local, aware) of a run; the season's default day when empty., Create a stored scenario run for the selected unit (staff): see the module…, (area, observed met dict) of the heat model: the SOLWEIG plan of the view and…, _when(), Map the tool's expected failures to 400 and anything else to 502., plan() (+42 more)

### Community 15 - "Administrative Units"
Cohesion: 0.05
Nodes (44): Pure function: takes DB data dict, returns flat indicators dict.…, affordability_rent(), alone_demand_factor(), annuity_payment(), cost_to_income(), housed_residents(), household_distribution(), household_split() (+36 more)

### Community 16 - "Land Cover and Albedo"
Cohesion: 0.07
Nodes (39): change_tone(), _bad(), climate_run_delete(), climate_run_detail(), climate_run_heat(), climate_run_list(), climate_run_recalculate(), climate_runs() (+31 more)

### Community 17 - "Urbanisation Grid Refresh"
Cohesion: 0.08
Nodes (38): _body(), compute_preview(), _feature(), generator_commit(), generator_preview(), generator_projects(), generator_remove(), _json() (+30 more)

### Community 18 - "Building Heights and SVF Inputs"
Cohesion: 0.08
Nodes (39): NamedTuple, Area-weighted albedo of an editor building's urban-fabric ring: the footprint…, ring_albedo(), _buffer_sql(), convert_area(), green_area(), _green_area_class(), _land_cover_class() (+31 more)

### Community 19 - "SOLWEIG Views"
Cohesion: 0.07
Nodes (30): GEEImporter, prepare(), get_model_class(), _heights_after_dsm(), import_dataset(), _keep_existing(), load_raster_into_target_model(), PDOKImporter (+22 more)

### Community 20 - "Housing Signals and Property"
Cohesion: 0.10
Nodes (35): alongPath(), buildCity(), update(), geometryFrom(), HEAT_STOPS, heatColor(), heatMaterial(), HOUSE_COLORS (+27 more)

### Community 21 - "PhysicalEnv Admin and Models"
Cohesion: 0.09
Nodes (33): LandCoverRaster, calculate_lst(), default_window(), grid_for(), LSTError, LSTResult, ndvi_layer(), ndvi_layers_in() (+25 more)

### Community 22 - "Edited DSM COG"
Cohesion: 0.08
Nodes (35): _build_graph(), buildings_near(), compute(), compute_points(), facility_category(), get_graph(), _key(), load_pois() (+27 more)

### Community 23 - "Architecture Diagrams Tooling"
Cohesion: 0.10
Nodes (39): neighborhoods_at(), Neighborhood ids containing these points / footprints (point on surface)., building_canyon_deleted(), building_canyon_presave(), building_canyon_saved(), building_urbanisation_deleted(), building_urbanisation_presave(), building_urbanisation_saved() (+31 more)

### Community 24 - "LST Grid"
Cohesion: 0.08
Nodes (36): apply_patches(), _apply_vegetation(), _box(), _building_mask(), burn(), _clear_around_buildings(), clearance_zone(), crown_heights() (+28 more)

### Community 25 - "Urbanisation Dashboard and What-if"
Cohesion: 0.07
Nodes (30): builtup_indicators.html (standalone dashboard), Help texts behind the "?" buttons of the indicator dashboards and side panels.…, anyTouched(), applyZone(), resetWeather(), showValue(), syncResetButton(), weatherInputs() (+22 more)

### Community 26 - "External Data Import Core"
Cohesion: 0.06
Nodes (25): CoreConfig, AppConfig, add(), clear(), FeedHandler, install(), NotDjango, Console feed: the server's own progress lines, shown under the map loader. The… (+17 more)

### Community 27 - "SOLWEIG Pipeline"
Cohesion: 0.08
Nodes (22): OSMImporter, Import handler for OpenStreetMap through the Overpass API. The Overpass JSON is…, Overpass QL for `dataset` inside bbox [west, south, east, north] (WGS84)., Leading number of an OSM tag value: '12 m' -> 12.0, '7,5' -> 7.5, '40 ft' ->…, (Multi)polygon of a multipolygon relation from its member ways. A ring may be…, GeoJSON geometry of one Overpass element (out center or out geom)., Overpass elements -> GeoJSON features whose properties are the OSM tags plus…, OSM tags are strings ('12 m'); give numeric model fields a number, or drop the… (+14 more)

### Community 28 - "Editable Layer Settings"
Cohesion: 0.11
Nodes (35): active_backup(), backup(), _backup_bar(), backup_discard(), backup_restore(), _build_form(), _check_constraints(), _editable_model() (+27 more)

### Community 29 - "External Catalog and Console"
Cohesion: 0.07
Nodes (31): problem(), One error shape for the JSON endpoints of the map and the domain apps. NL API…, A problem-details response. ``extra`` members are added as they are (e.g.…, console_feed(), The server's recent console lines for the map loader (core/console.py).…, The fit in use: the newest active one, None before the first fit., household_assign(), _model_summary() (+23 more)

### Community 30 - "Housing Indicators"
Cohesion: 0.16
Nodes (34): init(), calculate(), calculateScenario(), checkedGarments(), chooseSelect(), csrfToken(), duration(), fetchMet() (+26 more)

### Community 31 - "Landing Plan Layout"
Cohesion: 0.07
Nodes (28): GEOSGeometry, default_wms_legend_url(), ensure_multipolygon(), _fill_building_heights(), _gml_multipolygon(), _import_atom_gml_features(), _import_feature_rows(), _legend_url_from_capabilities() (+20 more)

### Community 32 - "Spatial Parent Index"
Cohesion: 0.10
Nodes (33): editable_keys(), enable_blocker(), Why the layer `key` may not be switched on, or None when it may. A model whose…, Registry keys of the layers switched on in the settings panel (one query)., _colormaps(), _editable_row(), _forbidden(), _layer_name() (+25 more)

### Community 33 - "Housing Models and Admin"
Cohesion: 0.11
Nodes (32): accessibility_raster_id(), calculate_accessibility(), calculate_building_age(), calculate_building_mix(), calculate_building_stock(), calculate_facilities(), calculate_green_space(), calculate_street_network() (+24 more)

### Community 34 - "Map Style Overrides"
Cohesion: 0.09
Nodes (30): cpi_index(), inflation_factor(), project_value(), Household tariffs projected to any year with the consumer price index (pure…, CPI of `year` from {year: index}: the published value, the last one compounded…, Price level of `to_year` over that of `from_year` (1.0 for the same year); None…, `value` (a price of `from_year`) in the prices of `to_year`; unchanged without…, The energy tariff of `year` from the observed tariff dicts (each with its… (+22 more)

### Community 35 - "LST SMW Equations"
Cohesion: 0.07
Nodes (28): ElectricityCost, EUR/kWh for `province_id` in `year`: the province's record, else a national…, allocate_extraction_Mm3_yr(), default_capex_EUR_m3(), extraction_limit_Mm3_yr(), pump_energy_EUR_m3(), Physical yearly capacity of a well station in Mm3/year: its maximum pump flow…, Most a well can extract in a year: the lower of its legal extraction permit and… (+20 more)

### Community 36 - "Builtup Indicators"
Cohesion: 0.08
Nodes (28): HeatInputChange, One SOLWEIG thermal-comfort calculation for a map view and hour…, Heat stress of a stored KNMI'23 climate scenario run…, DAG edges: Climate_Change -> Meteorology -> Tmrt, UTCI, PET, WBGT met_scenario…, When an input of the heat model last changed (land cover, soil, the DSM,…, ScenarioHeat, ThermalComfortRun, climate_run_saved() (+20 more)

### Community 37 - "External Data Enrichment"
Cohesion: 0.09
Nodes (29): _background(), cog_window(), edited_cog_name(), enqueue(), _job(), _patch_extents(), patch_window(), Buildings -> DSM, Vegetation_Coverage -> DSM: the editor's patches written into… (+21 more)

### Community 38 - "LST Pipeline and NDVI"
Cohesion: 0.17
Nodes (31): init(), afterStore(), blockingReason(), buildStyleCards(), clearLayers(), close(), commit(), editableOutline() (+23 more)

### Community 39 - "Landing Scroll Wiring"
Cohesion: 0.07
Nodes (29): age_band_dummies(), age_effect(), curve_variables(), has_age_bands(), partial_residual_points(), (mode, category) of a term name., {control name: 1.0 or 0.0} of the age bands of a building age (years); the…, True when the stored equation carries the construction-era bands (fits made… (+21 more)

### Community 40 - "Import Page UI"
Cohesion: 0.09
Nodes (28): Form fields of a vector style: default value, current value, input kind., _vector_fields(), Map styling of the vector layers: Mapbox GL style layers, legend entries and…, apply_raster_override(), apply_vector_override(), base_vector_style(), is_color_match(), is_scalar() (+20 more)

### Community 41 - "Map Page Templates"
Cohesion: 0.09
Nodes (18): bag_usage_labels(), _BikeRows, BuildingEnergyLabel, _CurrentCells, _LocalCells, _ModeRows, NeighborhoodClimateRisk, _OriginalCells (+10 more)

### Community 42 - "Population Projections"
Cohesion: 0.14
Nodes (30): addToOffscreen(), applyView(), bindOrbit(), capture(), clear(), close(), discHtml(), drawable() (+22 more)

### Community 43 - "File Upload Importer"
Cohesion: 0.12
Nodes (24): _sql(), street_inputs(), streets_near(), _journal_if_backup(), materialise(), Store a generated neighbourhood layout (builtup/calculations/generative.py) as…, core.editing.journal, or a no-op when there is no restore point (one query…, Delete the streets, buildings and dwellings generated for a project… (+16 more)

### Community 44 - "PhysicalEnv Views"
Cohesion: 0.13
Nodes (27): updateCityName(), add3DBuildingEdges(), add3DBuildings(), addBuildingMask(), addExternalLayers(), ADMIN_LEVELS, bindBuildingMaskEvents(), BUILDING_EDGE_LAYER_IDS (+19 more)

### Community 45 - "Example DB Packaging"
Cohesion: 0.11
Nodes (26): ADMIN_PANEL_TOOLS, classicPref, clearTourHighlight(), CLIMATE_HORIZONS, CLIMATE_PUBLISHED, climateChipLabel(), climateKey(), endTour() (+18 more)

### Community 46 - "OSM Importer"
Cohesion: 0.10
Nodes (29): PET, Wet Bulb Globe Temperature (WBGT) - heat-stress measure combining air…, Physiological Equivalent Temperature (PET) measurements, WetBulbGlobeTemperature, MetError, ValueError, An expected failure the map tool shows as-is (no station data, ERA5 not yet…, The UMEP met file of one run: the hour before and the analysed hour, both with… (+21 more)

### Community 47 - "LST Earth Engine Inputs"
Cohesion: 0.08
Nodes (16): BaseCommand, _fill_tree_heights(), Measures the height of bulk-written trees that have none from the DSM (it…, Forests, GreenSpacesQuerySet, Meta, ProtectedArea, ProtectionType (+8 more)

### Community 48 - "Indicator Help and Water JS"
Cohesion: 0.10
Nodes (23): fetch(), parse_rows(), CBS StatLine 83131NED "Consumentenprijzen; prijsindex 2015=100" ->…, {year: {index, change_pct}} of the annual all-spending rows that carry an index., Import every annual value of the national consumer price index., _result(), fetch(), parse_rows() (+15 more)

### Community 49 - "Raster COG Export"
Cohesion: 0.09
Nodes (16): MeanRadiantTemperature, _measurement_label(), Meta, NatureBasedSolutionPoint, NatureBasedSolutionPolygon, NeighborhoodHeat, Surface Urban Heat Island Intensity (SUHII)) measurements, Nature-Based Solutions (NBS) for urban heat mitigation (+8 more)

### Community 50 - "KNMI Importer"
Cohesion: 0.09
Nodes (28): Layers panel, Legend stack, Main map page template, Map loader + console feed, mainMap.html map page, Edit backup bar, Restore point backup, dashboard_summary.html (population KPI card) (+20 more)

### Community 51 - "Map Edit Journal Signals"
Cohesion: 0.12
Nodes (25): atomic, gpd_read_any(), Read an uploaded file (GeoJSON, Shapefile zip, etc.) into a GeoDataFrame.…, _build_mapping_form(), _cast_value(), _generic_import(), _get_expected_geom_type(), _get_model_spec() (+17 more)

### Community 52 - "LST Views"
Cohesion: 0.15
Nodes (23): _attachEditor(), _bindDrawEvents(), _cancelEdit(), _drawModeFor(), _featureUrl(), _hideOriginal(), _openEditorPanel(), _removeDrawControl() (+15 more)

### Community 53 - "Thermal Comfort Tool JS"
Cohesion: 0.11
Nodes (22): layer_extent_wgs84(), (west, south, east, north) of a model's layer in WGS84, or None when it has no…, base_config(), Server + metadata block, built only from ``settings.OGC_API`` (env-driven). The…, catalogue_resource(), Command, db_block(), epsg_uri() (+14 more)

### Community 54 - "Raster Styles"
Cohesion: 0.10
Nodes (25): access_minutes(), accessibility_score(), aspect_ratio(), canyon(), canyon_height(), canyon_width(), category_value(), classify_unit() (+17 more)

### Community 55 - "Nature Models"
Cohesion: 0.08
Nodes (26): expense_quote_pct(), household_energy_cost(), {'gas', 'electricity', 'total'} EUR a year of a mean dwelling, None without a…, Yearly cost as % of the yearly income; None without either., area_income(), choose_tenure(), equivalence_scale(), household_income() (+18 more)

### Community 56 - "Interpolated Weather Rasters"
Cohesion: 0.09
Nodes (15): BulkWriter, Collects rows and writes them `batch_size` at a time. With a unique field, rows…, A writer when `Model` can safely be bulk-written, otherwise None (use the row…, Write what is left, replay the skipped signals and invalidate the layer cache., Point-in-polygon lookup against a fixed set of parent rows. Each parent's…, Load only what the lookup needs: pk, geom and any attributes read off the…, The parent containing `geom`'s representative point, or None., SpatialParentIndex (+7 more)

### Community 57 - "Map Initialisation"
Cohesion: 0.11
Nodes (23): curve_number(), group_rate_mm_h(), impervious_fraction(), infiltration_coefficient(), is_drained(), _matches(), Soil hydrology: hydrologic soil groups of the Dutch soil map (Bodemkaart 1:50…, TR-55 curve number for a land-cover class name and soil group, or None if… (+15 more)

### Community 58 - "Housing Chain Equations"
Cohesion: 0.11
Nodes (24): deferred_canyon_refresh(), _flush(), Refresh these streets' canyons now, or when the enclosing deferral ends., Recompute and upsert the StreetCanyon of every street in `street_ids`. Returns…, DAG edge: Streets -> Canyon_Aspect. A saved street (line, width, class)…, Postpone canyon refreshes until the block ends, then run them once over the…, Streets within canyon.SEARCH_M of the box around all `extents` (one box:…, _refresh() (+16 more)

### Community 59 - "Population Cascade Signals"
Cohesion: 0.17
Nodes (22): city_blueprint.svg (landing no-WebGL city sketch), blueprintSegments(), boundaries(), buildPlan(), canalX(), circleLine(), crossing(), inDisc() (+14 more)

### Community 60 - "Layer Cache Versioning"
Cohesion: 0.12
Nodes (22): _cog_version(), displayed_cog_path(), get_raster_blocks(), get_raster_info(), get_raster_tiles(), Return TiTiler tile URL for a given raster layer., The COG the map shows for a raster row: a DSM's edited copy (the map editor's…, Block-averaged grid of a raster for the 3D view… (+14 more)

### Community 61 - "Landing Scene Renderer"
Cohesion: 0.12
Nodes (23): Constants of the Statistical Mono-Window (SMW) LST algorithm for Landsat 8/9.…, apply_qa_emissivity(), bare_ground_emissivity(), _bit_set(), cloud_mask(), fractional_vegetation_cover(), interpolate_tpw(), land_surface_temperature() (+15 more)

### Community 62 - "Map Calculation Cards"
Cohesion: 0.13
Nodes (21): WMSLayer, _fetch_with_retry(), _find_dimension_values(), _last_n_time_steps(), _local_tag(), _parse_iso8601(), _parse_iso8601_duration(), Return the raw text of the <Dimension name="time"> for a given layer. (+13 more)

### Community 63 - "Map Editor JS"
Cohesion: 0.12
Nodes (20): _points(), Accessibility as a raster (map view of builtup.Accessibility): a smooth 0-100…, (data, origin_x, origin_y, cell) of the smoothed score surface: float32 array…, Rebuild builtup.AccessibilityRaster for `modes` from the stored building…, rebuild(), smooth_grid(), AccessibilityRaster, Map view of the network accessibility: a smooth 0-100 raster of the stored… (+12 more)

### Community 64 - "Housing Panel JS"
Cohesion: 0.15
Nodes (22): effects, fallBack(), followScrollPlainly(), followScrollWithGsap(), gl, hudFigure, hudHeading, loadScript() (+14 more)

### Community 65 - "LST Tool JS"
Cohesion: 0.09
Nodes (18): HILUCSLandUseAdmin, LandCoverClassesAdmin, SoilTypeAdmin, SurfaceMaterialPropertiesAdmin, classify_soil_group(), Hydrologic soil group 'A'-'D' of a Dutch soil map name, or None if it names no…, DigitalSurfaceModelWMS, _exactly_one_owner() (+10 more)

### Community 66 - "Bulk Import Finalizers"
Cohesion: 0.18
Nodes (23): _check_target_db(), _clear_user_references(), _connection_args(), _crosstwin_version(), _db_settings(), _django(), dump(), load() (+15 more)

### Community 67 - "Map Settings Models"
Cohesion: 0.13
Nodes (22): addCategoricalLegend(), addCoordinatesToBounds(), addRasterLegend(), addWmsLayer(), addWmsLegend(), _dateFmt, _dateTimeFmt, fetchAvailableLayers() (+14 more)

### Community 68 - "DSM Patch Overlay"
Cohesion: 0.10
Nodes (22): area_scaled_rent(), market_rent(), Monthly rent of a dwelling from the asking rent per m2 of its city, EUR; None…, The unit's typical dwelling, m2: the mean over its neighborhoods of each…, Monthly market rent of the unit's typical dwelling in the scenario year, EUR:…, Rent of a dwelling relative to the city's asking rent per m2: its modelled…, Rent of a dwelling from the CBS mean rent of its group: the mean times the…, (annual rent, price-to-rent ratio) of a rental; the ratio is 0 without a price… (+14 more)

### Community 69 - "Heat Panel JS"
Cohesion: 0.14
Nodes (15): bbox_text(), ClimateRunRecalculate, DegreeOfUrbanisation, form_data(), LandSurfaceTemperature, NetworkAccessibility, PriceModelFit, PriceModelReprice (+7 more)

### Community 70 - "Landing Camera Stages"
Cohesion: 0.15
Nodes (21): busy(), True while edits are queued or being written into an edited COG (this process)., BadRequest, _bbox(), dsm_edited_status(), _dsm_json(), _error(), _existing_json() (+13 more)

### Community 71 - "Weather Pill"
Cohesion: 0.16
Nodes (20): as_multipolygon(), _block_depth(), _bowed(), _concentric_streets(), _grid_streets(), _lines(), _polygons(), _radial_streets() (+12 more)

### Community 72 - "Model Registry and Upload Form"
Cohesion: 0.13
Nodes (18): Command, BaseCommand, _cog_filename(), cog_overview_level(), export_all_rasters(), export_geotiff_to_cog(), export_raster_to_cog(), get_raster_field_name() (+10 more)

### Community 73 - "Map Frontend Config"
Cohesion: 0.13
Nodes (13): _raster_statistics(), Band-1 min/max of the stored raster itself (GDAL skips nodata cells). The…, apps(), Diagram, editing(), importer(), infiltration(), on_demand() (+5 more)

### Community 74 - "Map Page Wiring"
Cohesion: 0.14
Nodes (18): material = the class's default material for a city's polygons without one (bulk…, set_default_materials(), percentage = polygon area / city area_km2 * 100, in one UPDATE: for the given…, refresh_percentages(), LandCoverClasses, LandCoverVector, Measured or estimated albedo, else the albedo of the polygon's material (class…, _area_sql() (+10 more)

### Community 75 - "SVF Tool JS"
Cohesion: 0.18
Nodes (21): BadRequest, _bbox(), _coverage_warning(), _date(), _error(), _grid_json(), lst_calculate(), lst_calculate_payload() (+13 more)

### Community 76 - "Postgres Check Tool"
Cohesion: 0.17
Nodes (17): check_download_size(), _collections(), download_bytes(), fetch_scene_inputs(), find_scenes(), GEEError, get_scene(), RuntimeError (+9 more)

### Community 77 - "Degree of Urbanisation Views"
Cohesion: 0.14
Nodes (20): daily_values(), distance_km(), parse_knmi(), radiation_w_m2(), rain_mm(), KNMI station data from daggegevens.knmi.nl (validated climatological data; no…, Meteorology field values of one KNMI daggegevens row., KNMI RH (0.1 mm; -1 = less than 0.05 mm) -> mm. (+12 more)

### Community 78 - "Builtup Models"
Cohesion: 0.17
Nodes (16): applyPopulationControls(), climateCsrf(), climateRunPost(), initPopulationHover(), lensToolIds(), loadDashboardPopulation(), loadPopulationPanel(), populationRequestParams() (+8 more)

### Community 79 - "Landing Page Docs"
Cohesion: 0.16
Nodes (19): csrf_exempt, exception(), An OGC API exception body (application/json)., accept_crs_uri(), _cors_origin(), _drop_unoffered_conformance(), _finish(), _inner_resolver() (+11 more)

### Community 80 - "Info Popover"
Cohesion: 0.14
Nodes (15): dict, _build_api_rules(), lazy_api_rules(), lazy_config(), lazy_openapi(), LazyApiRules, LazyDict, method() (+7 more)

### Community 81 - "Population Dock Panels"
Cohesion: 0.16
Nodes (17): MainmapConfig, AppConfig, journal_created_canyon(), journal_created_dsm_patch(), journal_created_landcover(), journal_rewritten_canyon(), journal_rewritten_dsm_patch(), journal_rewritten_landcover() (+9 more)

### Community 82 - "SOLWEIG Raster Inputs"
Cohesion: 0.15
Nodes (19): anytext(), bbox_polygon(), build_records(), dag_edges(), _dataset_properties(), dataset_record(), process_record(), OGC API Records catalogue (DCAT-AP-NL properties) of what CrossTwin publishes.… (+11 more)

### Community 83 - "Weather Raster Views"
Cohesion: 0.11
Nodes (16): availableLayers, BASEMAPS, BUILDING_COLOR_BY_TOOL, BUILDING_COLOR_DEFAULT, CONFIG, HIDES_3D_BUILDINGS_APPS, HIDES_3D_BUILDINGS_KEYS, LAYER_STACK_GROUPS (+8 more)

### Community 84 - "DEGURBA Classifier"
Cohesion: 0.12
Nodes (19): Date Range panel, Import button handler (start_external_import), Import first notice and confirm, Import Public Data page, Copernicus openEO credentials panel, CrossTwin README, deferred_cascades bulk import batching, External Data Sources (PDOK, CBS, KNMI, BIS, OSM, Sentinel-2, GEE, Klimaateffectatlas) (+11 more)

### Community 85 - "Builtup Indicator Cards"
Cohesion: 0.13
Nodes (18): clear_network_cache(), _destination_category(), facility_access_deleted(), facility_access_saved(), network_edge_deleted(), network_edge_saved(), Refresh the buildings around these geometries now, or when the enclosing…, DAG edge: Facilities -> Accessibility. A facility added, moved or re-typed… (+10 more)

### Community 86 - "Degree of Urbanisation Tool JS"
Cohesion: 0.14
Nodes (11): datetime, _kea_building(), _kea_neighborhood(), Mapping for a per-buurt KEA layer: one row per stored neighborhood, keyed on…, Mapping for a per-pand KEA layer: attributes written onto existing BAG…, KNMIImporter, KNMI Data Platform (Open Data API v1). Flow: list the newest file of a dataset…, Daily precipitation (RH), Makkink reference ET (EV24), mean wind (FG),… (+3 more)

### Community 87 - "Sky View Factor"
Cohesion: 0.16
Nodes (12): fill_urban_soil_gaps(), get_urban_soil_type(), Urban land as part of the soil map. The BIS soil map (Bodemkaart 1:50 000) has…, Polygons (storage CRS) of built-up land inside `region` that no soil-map…, Replace the "Urban land" SoilAreas inside `region` (a geometry in the storage…, urban_gap_geometries(), DigitalElevationModelWMS, Meta (+4 more)

### Community 88 - "Meteorology Model"
Cohesion: 0.16
Nodes (16): absorbed_radiation_w_m2(), apparent_temperature_c(), globe_temperature_c(), Heat stress from the weather alone, for the heat panel's weather what-if. Pure…, Psychrometric wet-bulb temperature (°C), Stull (2011); scalars or numpy arrays., Globe temperature (°C) that gives `tmrt_c` (ISO 7726 forced convection), per…, Outdoor WBGT (°C) per cell from the met (scalars), the 1.2 m wind and SOLWEIG's…, Q of the apparent temperature: shortwave absorbed per unit body surface. (+8 more)

### Community 89 - "Bulk Writer"
Cohesion: 0.21
Nodes (15): createLanding(), applyTier(), crossfadeTo(), dispose(), draw(), frame(), invalidate(), resize() (+7 more)

### Community 90 - "Feature Editor Form"
Cohesion: 0.28
Nodes (15): animate(), bboxParam(), bindInteractions(), ensureLayers(), init(), reload(), reportAdvisor(), scheduleReload() (+7 more)

### Community 91 - "Green Area Land Cover"
Cohesion: 0.13
Nodes (16): affordability_burdens(), affordability_stress_level(), household_stress(), housing_cost_burden(), monthly_housing_cost(), Monthly housing cost of a mean household in an area, from its neighborhoods'…, (renter burden, owner burden, combined burden), shares of the income (0.3 = 30…, Share of the annual income spent on housing (None without both inputs). (+8 more)

### Community 92 - "Population Projection Model"
Cohesion: 0.15
Nodes (15): _coefficients(), _folds(), morans(), _prediction(), Hedonic price model (Phase 4 of docs/ACCESSIBILITY_PLAN.md): how much of the…, (Moran's I, pseudo p-value) of the residuals; two-sided permutation test with a…, Term name of a regression coefficient name ('x_walk__supermarket' ->…, {name: {coef, se, p}} of a fit; a term's coefficient is stored under the term… (+7 more)

### Community 93 - "Background Worker"
Cohesion: 0.16
Nodes (14): get_catalog_grouped(), Return the catalog grouped by category. Structure: { category: [datasets] }…, get_admin_areas_geojson(), get_external_data(), _import_first_status(), _order_import_first(), require_POST, views_external.py ================= View for the External Data Import page.… (+6 more)

### Community 94 - "Earth Engine Auth"
Cohesion: 0.17
Nodes (13): default_material_for(), material(), material_code_for(), measure(), measure_missing(), Surface albedo of land-cover polygons. Two sources, in order of preference…, Zonal mean of an ALBEDO raster over the latest-year land-cover polygons it…, Albedo for a city's polygons without one, from the newest ALBEDO raster first… (+5 more)

### Community 95 - "Builtup Dashboard JS"
Cohesion: 0.15
Nodes (15): body_surface_area(), clothing_clo(), describe(), options(), PersonError, pet_kwargs(), ValueError, The person PET is felt by (urban_heat/solweig/pipeline.py::urban_pet): body,… (+7 more)

### Community 96 - "Console Feed JS"
Cohesion: 0.30
Nodes (14): init(), calculate(), commonParams(), csrfToken(), findScenes(), open(), pct(), readJson() (+6 more)

### Community 97 - "Map Settings JS"
Cohesion: 0.16
Nodes (11): Mean monthly rent of the tenants of a municipality and year, per landlord type…, Share of the tenant households that rent from a housing corporation, %., Rent of a landlord type ('corporation' / 'private'), else the all-tenant mean., RentLevel, fetch(), _number(), parse_rows(), CBS StatLine 85950NED "Woonlasten, woonquote" -> housing.RentLevel and… (+3 more)

### Community 98 - "Indicator Help Tag"
Cohesion: 0.17
Nodes (13): _era5_day(), era5_day_from_values(), era5_from_values(), era5_hourly(), Meteorological forcing of one SOLWEIG run: one hour, uniform over the view.…, RH (%) from air and dew-point temperature (Magnus, Alduchov & Eskridge 1996)., Speed (m/s) and meteorological direction the wind blows FROM (0 = N, 90 = E) of…, ERA5 hourly band values (K, Pa, m/s, J/m2 per hour) -> Met. (+5 more)

### Community 99 - "Version Labels"
Cohesion: 0.22
Nodes (14): _alongside(), check(), _close_pairs(), daylight_spacing(), _finding(), fire_spread(), min_unit_gfa_m2(), Indicative checks of a generated layout against Dutch building rules (Besluit… (+6 more)

### Community 100 - "HILUCS Land Use Codes"
Cohesion: 0.32
Nodes (13): applyPrecipEffect(), fmt(), init(), load(), openHeatPanel(), precipKind(), radarLayer(), radarVisible() (+5 more)

### Community 101 - "Architecture Export"
Cohesion: 0.16
Nodes (12): _label(), line_chart(), nice_step(), Geometry of the small SVG line charts of the housing indicators (pure: no ORM,…, A round gridline step (1, 2 or 5 x 10^n) giving about `ticks` lines over `span`., Chart geometry for the series that have points, or None when none has. Returns…, hpi_window(), price_chart() (+4 more)

### Community 102 - "Non-Revenue Water"
Cohesion: 0.18
Nodes (13): cell_std(), Zonal statistics of a raster over the PC6 postcode areas of the hedonic price…, (population standard deviation, number of cells) of the finite values; (None,…, [(std or None, cells)] of the DSM at `raster_path` for each geometry (shapely…, The measured surface models that have a readable raster file, newest first…, Provider, year and acquisition date of a surface model: what a stored value is…, Write dsmSd_m, dsmCells, dsmSource and dsmMethod on the housing.PostcodePrice…, refresh_dsm_variability() (+5 more)

### Community 103 - "Street Canyon Equations"
Cohesion: 0.19
Nodes (14): Re-save the affordability records of `from_year` and later (all when None),…, refresh_mortgage_affordability(), clean(), fetch(), load_file(), load_rows(), parse(), DNB MFI interest rate statistics -> housing.MortgageRate (catalog entry… (+6 more)

### Community 104 - "GEE Importer"
Cohesion: 0.16
Nodes (7): BaseProcessor, CrossTwinProcessor, The inputs checked against the declared schemas; ValueError with a readable…, Round-trip through JSON so the result holds only JSON types (Decimal, dates,…, The functions whose docstrings list the process's ``DAG edges:`` (for its…, to_plain_json(), ClimateEffects

### Community 105 - "Layer and Tree Styles"
Cohesion: 0.14
Nodes (14): layout_metrics(), Dwellings in a building of that gross floor area: whole units, at least one., Spacematrix-style metrics of a generated layout (areas in m², lengths in m)., units_in(), dwellings(), generate(), Layout, main_angle() (+6 more)

### Community 106 - "Fill Tree Heights Command"
Cohesion: 0.14
Nodes (14): Building Stock card, Building Type Mix card, Built-up Coverage gauge (FAR), Construction Period card, Built-up indicators grid partial, info_help template tag usage, Park Area per Inhabitant gauge (WHO thresholds), Street Network density card (+6 more)

### Community 107 - "DB Stats Command"
Cohesion: 0.25
Nodes (13): cameraAt(), CAMERAS, fitFactor(), HOLD_END, LAST_STAGE, layersAt(), locate(), mix() (+5 more)

### Community 108 - "Query Stats Middleware"
Cohesion: 0.25
Nodes (14): applyLensToNewLayers(), closeLens(), filterLayersByLens(), focusCardLayers(), isWeatherPillLayer(), layerModelKey(), lensApps(), lensShows() (+6 more)

### Community 109 - "Deferred Cascades"
Cohesion: 0.27
Nodes (12): baselineYear(), isBaselinePopulation(), isBaselineTime(), leaveEdit(), MAP_MODES, panelWhatifMoved(), planWhatifs(), POP_VARIANT_LABELS (+4 more)

### Community 110 - "Land Cover Styles"
Cohesion: 0.30
Nodes (12): init(), calculate(), csrfToken(), loadInfo(), open(), params(), readJson(), refreshButton() (+4 more)

### Community 111 - "Environmental Costs"
Cohesion: 0.20
Nodes (13): POST: forget the visitor's remembered what-if slider positions…, whatif_reset(), merged(), What-if slider positions shared across indicator panels. Every slider of the…, Forget every remembered slider position., The remembered slider positions of this visitor, {key: float or str}., Store the slider positions present in `params` (a mapping, e.g. request.GET);…, `params` as a dict, with the remembered slider positions for the keys it does… (+5 more)

### Community 112 - "Supply Security Equations"
Cohesion: 0.16
Nodes (13): control_collinearity(), _num(), A JSON-safe number: None for NaN and infinity (a JSON column cannot hold them)., Dwelling-weighted correlation matrix of the columns (a constant column gets 0…, {term: VIF} of the terms among themselves (dwelling-weighted); inf when a term…, Choose the terms the price model keeps among `candidates` (the steps 2a-2d of…, The residual of the stored fit against one variable, in `bands` dwelling-…, How much each control overlaps with the amenity terms and the other controls… (+5 more)

### Community 113 - "Upload Templates"
Cohesion: 0.15
Nodes (9): GeoUploadForm, get_target_model_choices(), MappingForm, Get choices for target model field., Dynamic form for field mapping. Fields are added dynamically in the view based…, (field, its unit select or None) for the column-mapping grid., Form for uploading geodata files (GeoJSON or Shapefile)., Validate uploaded file has correct extension. (+1 more)

### Community 114 - "App Icon 512"
Cohesion: 0.18
Nodes (9): EditableLayer, EditBackup, EditBackupRow, LayerStyleOverride, Meta, The state of one object when the backup was made. `original` holds the row as…, A vector layer staff may edit on the map, switched on in the map's settings…, Restore point for what-if edits made with the map editor (core/editing.py,… (+1 more)

### Community 115 - "Energy Models"
Cohesion: 0.18
Nodes (8): authenticate(), Resolve ``Authorization: Bearer <token>`` to ``request.user``. None when the…, Bearer tokens for scripts that call the staff-only operations of /ogc/v1. uv…, ApiToken, Job, Meta, The OGC API - Processes job table and the bearer tokens of machine clients.…, A bearer token a staff user's script sends as ``Authorization: Bearer <token>``…

### Community 116 - "Importer Geometry Utils"
Cohesion: 0.14
Nodes (14): Anthropogenic_Heat -> Meteorology gap, Climate_Change -> Meteorology partial edge, DPSIR causal graph DAG.dot, Housing demand from household size, SOLWEIG thermal comfort pipeline, TODO unimplemented DAG edges, Info help: heat.pet, utci, wbgt, svf, lst, suhii, nbs, Urban heat indicators grid (+6 more)

### Community 117 - "Humidity Raster"
Cohesion: 0.32
Nodes (13): _connect(), _create_extensions_help(), _diagnose_connection_error(), _install_postgis_help(), _install_postgres_help(), main(), _postgres_binaries(), Check that PostgreSQL is reachable with the .env settings and has PostGIS. Run… (+5 more)

### Community 118 - "Precipitation Raster"
Cohesion: 0.15
Nodes (7): HumidityRaster, Determine bounds for interpolation, Convert extent tuple to Polygon, Extract point data from measurements Args: measurements: QuerySet of…, Generate raster by interpolating measurements Must be implemented by child…, Generic interpolation method - works for all child classes, Interpolated relative humidity raster layer

### Community 119 - "Temperature Raster"
Cohesion: 0.15
Nodes (13): Built-up indicators grid, Indicator cards, Info help: builtup.age, coverage, degurba, facilities, streets, stock, Additional park area what-if slider, Built-up indicators panel, Housing indicators grid, Info help: housing.affordability, hpi, mortgage, zoning, stress, Average persons per home what-if slider (+5 more)

### Community 120 - "Admin Unit Point Lookup"
Cohesion: 0.27
Nodes (12): _col(), _cv_r2(), _fit(), fit_hedonic(), _formula(), Column of a term in the fit frame: 'walk:supermarket' -> 'walk__supermarket' (a…, Column of the transformed term T(A) the regression uses., Weighted out-of-fold R2 of the model without municipality effects; None when it… (+4 more)

### Community 121 - "App Icon 192"
Cohesion: 0.21
Nodes (11): fill_areas(), mean_dwelling_area(), Neighborhood input of the WOZ value per m2 (housing.WOZValue): the mean BAG…, {neighborhood_id: (mean area m2, dwellings counted)} for the neighborhoods that…, Set meanArea_sqm / areaDwellings on unsaved or stored WOZValue rows (one query…, fetch(), parse_rows(), CBS "Kerncijfers wijken en buurten" -> housing.WOZValue (catalog entries… (+3 more)

### Community 122 - "Django Settings"
Cohesion: 0.18
Nodes (6): CrossTwinManager, pygeoapi's PostgreSQL job manager, adapted to CrossTwin. * Read-only what-ifs…, Run a read-only process in the request: no job row. job_id None (the dispatcher…, Inputs, process version and submitting user, through the manager's own…, The job thread: the sync handler (records success or failure), then release…, PostgreSQLManager

### Community 123 - "Housing App Config"
Cohesion: 0.24
Nodes (12): current_weather(), current_weather_or_none(), describe(), enabled(), LiveWeatherError, parse_current(), Live weather at a point from Open-Meteo's forecast API (current conditions, a…, Current weather at (lat, lon), WGS84. Raises LiveWeatherError. (+4 more)

### Community 124 - "CBS Importer"
Cohesion: 0.24
Nodes (11): dependency_ratios(), per_thousand(), profile(), Demographic profile of an administrative unit from the CBS Wijken en Buurten…, Count per 1 000 residents; None without both., {'young', 'old', 'total'} dependency ratios in % from the age shares {field:…, Pure: the demographic profile of a group of neighborhoods, each a dict with…, The demographic profile of an administrative unit (any level) from its… (+3 more)

### Community 125 - "FK Lookup Resolution"
Cohesion: 0.24
Nodes (10): client_id(), exempt(), forwarded_client(), hit(), parse_rate(), Fixed-window rate limiting on the Django cache (NL API Strategie API-44/45).…, ``'60/m'`` -> (60, 60); ``'10/30s'`` -> (10, 30). ValueError for anything else., The client address in an ``X-Forwarded-For``-style list, or None. Counted from… (+2 more)

### Community 126 - "Manage Entry Point"
Cohesion: 0.18
Nodes (10): auto_export_cog(), invalidate_layer_cache(), One console line about the COG export, e.g. [cog] LandSurfaceTemperature id=3:…, (Re)create the COG whenever a raster row is saved, so the map never shows a…, Orphan the cached GeoJSON of a vector layer whenever one of its rows changes., _say(), build_model_registry(), The queryset with its RasterField columns deferred. The map reads raster rows… (+2 more)

### Community 127 - "Style Suggestions"
Cohesion: 0.24
Nodes (12): addLayer(), addRasterLayer(), addRasterLayerFromConfig(), bindViewportReload(), reloadLayer(), reloadViewportLayer(), selectNoLayers(), showLoader() (+4 more)

### Community 128 - "Water Supply App Config"
Cohesion: 0.24
Nodes (11): fetch(), _json_after(), match_cities(), normalise(), parse_embed(), Pararius asking rent per m2 per city and quarter -> housing.MarketRent (catalog…, A city name as a match key: lower case, no parenthesised province code…, [(region, year, quarter, EUR per m2)] from the Flourish embed page. The chart… (+3 more)

### Community 129 - "Weather App Config"
Cohesion: 0.26
Nodes (9): json_output(), literal(), process_metadata(), Shared plumbing of the CrossTwin processors. A processor declares…, One input description; ``schema`` is the JSON Schema the value is validated…, Climate-effects process: the Scenarios panel's table (current climate vs a…, unit_inputs(), Neighbourhood-preview process: the generator's what-if for an outline (nothing… (+1 more)

### Community 130 - "Geo Area Helper"
Cohesion: 0.24
Nodes (9): BuiltupIndicators, HousingIndicators, IndicatorsProcessor, number(), population_inputs(), What-if indicator processes: the dashboards of watersupply, housing, urban_heat…, Base of the four: ``views_module`` holds compute_indicators; ``with_year`` its…, UrbanHeatIndicators (+1 more)

### Community 131 - "Apple Touch Icon"
Cohesion: 0.17
Nodes (6): Grid, The one raster grid every LST input is put on before the equations run., Smallest grid with corners on multiples of `resolution` that covers the extent., Affine in Earth Engine's order: [xScale, xShear, xOffset, yShear, yScale,…, [west, south, east, north] in EPSG:4326, for filtering image collections., North-up grid: (x0, y0) is the top-left corner, cells are `resolution` m square.

### Community 132 - "Favicon 16"
Cohesion: 0.18
Nodes (6): InterpolatedRasterBase, Calculate bounds polygon from the raster's extent, Get measurements within time window for a specific field Args:…, Convenience method to generate raster for a Province Args: Province: Province…, Override in child classes to specify which measurement field to use, Override in child classes to specify metadata keys Returns tuple: (min_key,…

### Community 133 - "Favicon 32"
Cohesion: 0.24
Nodes (11): create_latest_view(), create_raster_view(), delete_raster_view(), on_raster_deleted(), on_raster_saved(), receiver, Create a view that always shows the latest raster, Create a database view for a single raster (+3 more)

### Community 134 - "Energy App Config"
Cohesion: 0.44
Nodes (10): _border(), classify(), _component_sums(), _components(), density(), _fill_holes(), _keep(), _smooth() (+2 more)

### Community 135 - "Importer App Config"
Cohesion: 0.24
Nodes (10): block_mean(), BlockGridError, ground_cell_size_m(), ValueError, raster_blocks(), Block-averaged raster grids for the map's 3D view (deck.gl columns). A raster…, The request cannot be served (too large, no overlap); the message is user-…, Mean of ``values`` over ``block`` x ``block`` containers, ignoring cells where… (+2 more)

### Community 136 - "Nature App Config"
Cohesion: 0.25
Nodes (9): Implementation status of every edge of core/DAG.dot, for the DAG viewer.…, build(), causal_levels(), main(), parse(), Write docs/dag_view.html: an interactive view of core/DAG.dot with the…, Nodes (id -> label, category, comment) and edges (a, b, attrs, comment), legend…, Longest path from a source over the non-lagged edges (the graph is acyclic… (+1 more)

### Community 137 - "Request Profiler"
Cohesion: 0.38
Nodes (10): init(), afterEdit(), calculate(), csrfToken(), loadInfo(), open(), readJson(), render() (+2 more)

### Community 138 - "Urban Heat App Config"
Cohesion: 0.42
Nodes (10): init(), afterEdit(), calculate(), csrfToken(), loadInfo(), open(), readJson(), render() (+2 more)

### Community 139 - "Admin Unit Resolver"
Cohesion: 0.29
Nodes (11): addAnimatedWmsLayer(), applyWmsFrame(), fetchWmsTimeSteps(), mercatorTileBbox(), prefetchWmsFrames(), renderWmsScrubberDock(), scheduleWmsTimeRefresh(), scrubWmsAnimation() (+3 more)

### Community 140 - "City Name JS"
Cohesion: 0.24
Nodes (11): createMultiFeaturePopupContent(), createPopupContent(), _featureTitleKey(), _formatValue(), initFeaturePopup(), _popupEditButton(), _popupHead(), _popupTable() (+3 more)

### Community 141 - "Draggable Overlays"
Cohesion: 0.24
Nodes (6): CrossTwinProvider, output_srid(), pygeoapi feature provider that reads a collection the way the map does.…, SRID the response geometries must be in, or None when the fast path cannot give…, ``PostgreSQLProvider`` with a PostGIS-built, version-cached ``/items`` page., PostgreSQLProvider

### Community 142 - "Model Selector JS"
Cohesion: 0.27
Nodes (8): degurba_calculate(), degurba_calculate_payload(), degurba_info(), _json(), require_GET, require_POST, Map card for the Degree of Urbanisation (core/static/js/DegurbaTool.js). GET…, Rebuild the Degree of Urbanisation and return the card's JSON body, or None…

### Community 143 - "ASGI Config"
Cohesion: 0.31
Nodes (9): bump_layer_version(), get_cache(), _label(), layer_version(), Versioned cache keys for data that only changes when rows are written. Every…, caches[alias], falling back to the default cache when the alias isn't…, Current cache version of a model's data. A missing version is seeded with the…, Invalidate every cached response built from these models' rows. (+1 more)

### Community 144 - "WSGI Config"
Cohesion: 0.44
Nodes (8): bind(), clear(), click(), position(), render(), run(), set(), setOpen()

### Community 145 - "Import Templates"
Cohesion: 0.22
Nodes (4): BackgroundWorker, Coalescing background workers for derived data that a map edit must not wait…, Queue `item`; start the thread when it is idle., True while items are queued or a batch is running (this process).

### Community 146 - "Setup and Example Data"
Cohesion: 0.44
Nodes (8): armGroup(), halfWidth(), head(), legGroup(), limb(), render(), ruler(), torsoShape()

### Community 147 - "Housing Affordability Gaps"
Cohesion: 0.31
Nodes (8): decile_of(), fetch(), parse_rows(), CBS StatLine 83739NED "Welvaart van huishoudens; kerncijfers" ->…, Decile 1-10 of a `KenmerkenVanHuishoudens` code, None for any other group., {(year, decile): mean income in EUR} from CBS rows; only annual periods…, Import the national mean income of every decile and year., _result()

### Community 148 - "Household Size Edges"
Cohesion: 0.28
Nodes (5): GEEAuthManager, Manages Google Earth Engine authentication., Initialize GEE for the given Cloud project. `ee.Authenticate()` is a one-time-…, initialize(), Authenticate once per process, like the importer's GEE sources.

### Community 149 - "Water Loss Edges"
Cohesion: 0.25
Nodes (9): Climate effects table, Quick what-if effects table, Climate scenario run partial, ClimateScenarioRun, Heat model SOLWEIG status, Stored climate runs list, Calculate effects stored scenario run, Climate scenarios panel (+1 more)

### Community 150 - "Province Raster Generation"
Cohesion: 0.25
Nodes (7): check(), Who may run what at /ogc/v1. Reading is open (every GET) except ``/jobs``…, True for the requests only staff may make; ``path`` is relative to the API root…, None when the request may go on, else the error response., The submitting user for the job manager, which runs in the same request thread., requires_staff(), set_current_user()

### Community 151 - "Core Admin"
Cohesion: 0.22
Nodes (3): Command, BaseCommand, Create a token; returns ``(row, raw token)``. ``days`` None/0 = no expiry.

### Community 152 - "HTTP Method Decorator"
Cohesion: 0.33
Nodes (8): _add_security(), _add_tile_matrix_sets(), _add_version_header(), apply(), fix_refs(), Corrections applied to the OpenAPI document pygeoapi generates…, Fix ``oas`` in place and return it., Replace backslashes in URL-valued ``$ref`` strings, in place; returns the…

### Community 153 - "Core Models"
Cohesion: 0.44
Nodes (8): contrast(), delta_e(), lab(), linear_rgb(), luminance(), main(), Check the architecture diagram palette (tools/arch_diagrams.py PALETTE) for…, simulate()

### Community 154 - "URL Config"
Cohesion: 0.29
Nodes (8): Degree of Urbanisation card, Degree of Urbanisation card, Urban-fabric buffer around editor buildings (urbanize_around / release_ring), Sentinel-2 broadband albedo on LandCoverVector (RS_Imagery -> LandCover partial), Degree of Urbanisation, Gaps: New_Units -> Buildings -> Streets -> LandCover, New_Green_Area -> LandCover (editor green spaces), Urbanization DAG node replaced by Degree_Urbanisation

### Community 155 - "Energy Views"
Cohesion: 0.50
Nodes (7): begin(), busy(), end(), poll(), render(), schedule(), settle()

### Community 156 - "Importer Admin"
Cohesion: 0.32
Nodes (4): apply(), applyToMap(), save(), sortTopFirst()

### Community 157 - "Importer Models"
Cohesion: 0.46
Nodes (6): applyEditable(), applyStyle(), catalogEntry(), init(), preview(), readdLayer()

### Community 158 - "Explore Filters"
Cohesion: 0.50
Nodes (7): getObserver(), init(), reveal(), scan(), setTheme(), syncHeaderHeight(), syncToggle()

### Community 159 - "MainMap Admin"
Cohesion: 0.25
Nodes (8): candidate_terms(), The name of one accessibility term of the price model: 'walk:supermarket'., Every term the price model can use: each mode x each amenity category of the…, {term: value 0-100} of one building and mode from its stored…, term_key(), term_values(), mean_terms(), {code: {term: mean value 0-100}} of each price-model term over the buildings…

### Community 160 - "Feature Form Template"
Cohesion: 0.25
Nodes (8): building_controls(), {code: {"constructionYear", "energyLabel"}}: means over the buildings that hold…, area_coverage(), build_rows(), Dwellings the mean area is taken over / the CBS dwelling stock of the area;…, (kept rows, [{"id", "coverage", "area_dwellings", "dwellings"}]): rows under…, (rows, kept price rows, excluded) for one statistics year, from the stored WOZ…, split_by_coverage()

### Community 161 - "Nature Views"
Cohesion: 0.32
Nodes (6): fetch(), parse_rows(), CBS "Kerncijfers wijken en buurten" ->…, {buurt code: (annual income in EUR, % of households in the national low 40 %, %…, Import the income of every stored neighborhood of the cities inside `bbox`…, _result()

### Community 162 - "Project Package"
Cohesion: 0.29
Nodes (8): Actions menu (import, calculate for this view, year selector), Bottom bar (indicator pills, camera buttons), LST tool card, Thermal Comfort (SOLWEIG) card, SVF tool card, LST -> PET edge removed from DAG, DSM -> SVF -> Tmrt/PET/UTCI chain (SOLWEIG on demand), Vegetation_Coverage -> DSM (DSMVegetationPatch)

### Community 163 - "PostGIS Test Runner"
Cohesion: 0.29
Nodes (7): hilucs_lookup(), hilucs_q(), parse_hilucs_href(), INSPIRE HILUCS (Hierarchical INSPIRE Land Use Classification System) helpers. A…, (code, label) of a HILUCS URI, or None if it is not one. The label is spelled…, __fk_lookup__ parser for HILUCS URIs (importer/external_data.py): returns…, Q matching rows whose HILUCS FK `field` is one of `codes` or below it in the…

### Community 164 - "GET Decorator"
Cohesion: 0.43
Nodes (7): browser(), main(), page(), Export docs/architecture/latest/*.svg to PNG and PDF with headless Chrome/Edge.…, One page per SVG, each page sized to its diagram (named @page rules)., run(), size()

### Community 165 - "Style Suggestion Doc"
Cohesion: 0.39
Nodes (7): _cell(), _endpoint(), main(), Write docs/DATA_SOURCES.md: every importer catalog dataset (grouped by…, Where a catalog dataset comes from: URL + layer, Earth Engine asset, CBS table…, render(), _setup()

### Community 166 - "TiTiler App"
Cohesion: 0.25
Nodes (8): capacity_charge_EUR_yr(), capacity_cost_per_km_EUR_yr(), published_tariff(), The published tariff of `year`, or of the latest listed year before it; None…, Cost the fixed charge recovers per km of mains in a year, EUR/km/yr, excl. VAT:…, Fixed charge per connection, EUR/yr excl. VAT, when the network is…, Top-down retail bill of a connection in `year`, EUR/yr, split in the cost…, retail_tariff_breakdown()

### Community 167 - "Infiltration Edge"
Cohesion: 0.25
Nodes (8): Info help: water.coverage, nrw, opex, recharge, supply_demand, Water supply indicators grid, Consumption per capita slider, Water supply indicators panel, Groundwater season switch, Rain event slider, SCS curve number infiltration what-if, KNMI23 climate scenarios

### Community 168 - "PET to NBS Gap"
Cohesion: 0.33
Nodes (6): _perimeter(), _place(), The block ring building_depth deep (chamfered corners), cut into segments of…, Rows of slabs or point towers (one kind per row, drawn with the RNG), each…, (plots, [(footprint, floors, typology)]) of every block, blocks in south-west…, _slabs()

### Community 169 - "Community 169"
Cohesion: 0.29
Nodes (5): The urban canyon of one street: height-to-width ratio H/W. H = mean of the…, Set every field from the street and its street_inputs() row…, StreetCanyon, DAG edge: Streets -> Canyon_Aspect. A deleted street takes its canyon with it…, street_deleted()

### Community 170 - "Community 170"
Cohesion: 0.33
Nodes (5): Scroll-driven Three.js City Landing, Landing stages (overview to what-if editing), CrossTwin digital twin platform, DPSIR framework (core/DAG.dot), Gohlke GDAL wheel on Windows

### Community 172 - "Community 172"
Cohesion: 0.29
Nodes (7): fit_and_store(), latest_woz_year(), PriceModelError, Exception, Newest postcode statistics year with PostcodePrice rows that have a value per…, Fit on `woz_year` (default: the newest year available), store a…, The fit cannot be made (too few neighborhoods, no variation); the message is…

### Community 173 - "Community 173"
Cohesion: 0.29
Nodes (6): Deprecation, headers_for(), Announcing a deprecated part of /ogc/v1 (NL API Strategie 4, API-21). Nothing…, Response headers announcing the first deprecation matching ``path`` ({} when…, _announce(), Rate-limit headers and, for a deprecated path, Warning/Sunset/Link. Returns the…

### Community 174 - "Community 174"
Cohesion: 0.29
Nodes (7): tools/check_postgres.py PostGIS check, Raster to COG pipeline, Two-server setup (Django + TiTiler), requirements.txt (uv export), earthengine-api / openeo, GDAL 3.13.3 Gohlke Windows wheels, titiler-core / rio-tiler / rio-cogeo

### Community 175 - "Community 175"
Cohesion: 0.43
Nodes (5): is_startup_module(), main(), Claude Code PostToolUse hook: project checks after an edit. Wired in…, run(), top_level_heavy_imports()

### Community 176 - "Community 176"
Cohesion: 0.29
Nodes (6): knmi_day_values(), _knmi_hour(), knmi_hourly(), The day's values of one station's hourly KNMI rows: {tmax_c, tmin_c,…, Met of the KNMI station closest to (lon, lat) that measured temperature,…, KNMI date + hour field: HH (1-24) is the UT hour the observation ends, 24 =…

### Community 177 - "Community 177"
Cohesion: 0.33
Nodes (5): A year of daily precipitation and reference evapotranspiration at the station…, {'station': WeatherStation, 'year', 'daily_rain_mm': [...], 'daily_months':…, yearly_water_balance(), Meteorology, Time-series weather measurements from stations. `period` says what a row's…

### Community 178 - "Community 178"
Cohesion: 0.29
Nodes (4): climate_panel(), The four pathways' temperature change against the year, as SVG geometry for the…, The map's Scenarios panel: the KNMI'23 climate scenarios of the…, _scenario_curve()

### Community 179 - "Community 179"
Cohesion: 0.33
Nodes (6): _edges(), _low_rise(), _quad(), (start, unit along, inward normal, length) of each edge of the block's…, Rectangle from s0 to s1 along u and d0 to d1 along n, from origin., Plots along every block edge and the building on each (row, semi, detached).…

### Community 180 - "Community 180"
Cohesion: 0.33
Nodes (6): green_access_deleted(), green_access_saved(), is_park_space(), GreenSpaces.type of a public park: 'park' or a BGT recreation area…, DAG edge: Green_Area -> Accessibility. A park drawn, reshaped or (un)typed…, DAG edge: Green_Area -> Accessibility. A removed park lowers the scores around…

### Community 181 - "Community 181"
Cohesion: 0.33
Nodes (3): Command, BaseCommand, Show the most expensive SQL statements recorded by pg_stat_statements…

### Community 183 - "Community 183"
Cohesion: 0.60
Nodes (5): facilityIconUrl(), facilityLegend(), loadImage(), registerFacilityIcons(), svg()

### Community 184 - "Community 184"
Cohesion: 0.47
Nodes (4): getLayerLegendIcon(), markActiveLens(), renderLayerList(), renderLensRail()

### Community 185 - "Community 185"
Cohesion: 0.60
Nodes (5): clearHighlight(), end(), enter(), render(), start()

### Community 187 - "Community 187"
Cohesion: 0.33
Nodes (4): CBSImporter, Import handler for CBS StatLine OData datasets., Fetch tabular data from CBS OData API and import to Django model. Args:…, Fetch column definitions and units for a CBS table. Useful for building field…

### Community 188 - "Community 188"
Cohesion: 0.40
Nodes (5): build_landcover_style_and_legend(), get_landcover_color(), Color scheme for LandCoverVector.land_cover_type…, Resolve a stable hex color for a LandCoverClasses.class_name value., Build a Mapbox `match` fill-color expression plus a legend for every class_name…

### Community 189 - "Community 189"
Cohesion: 0.47
Nodes (5): middleware, cache_versioned_tiles(), Tile and info responses whose URL carries `v=` (the COG's mtime, added by…, restrict_source_url(), _url_allowed()

### Community 190 - "Community 190"
Cohesion: 0.40
Nodes (5): collection_id(), Stable OGC collection ids, shared by Features, Records and Processes. A…, ``'builtup.Building'`` -> ``'builtup-building'``., Inverse of :func:`collection_id` against a registry; ``None`` if unknown., registry_key()

### Community 191 - "Community 191"
Cohesion: 0.33
Nodes (5): Status of a run for the map tool; a run left 'running' by a dead process reads…, run_state(), _run_json(), solweig_run(), Display data: climate.describe() plus the heat mode's label.

### Community 192 - "Community 192"
Cohesion: 0.33
Nodes (3): Meta, Interpolated wind speed raster layer, WindSpeedRaster

### Community 193 - "Community 193"
Cohesion: 0.40
Nodes (5): deferred_accessibility_refresh(), _flush_accessibility(), Recompute both modes for the buildings a change at these extents (xmin, ymin,…, Postpone accessibility refreshes until the block ends, then run them once over…, refresh_accessibility()

### Community 194 - "Community 194"
Cohesion: 0.40
Nodes (5): Refresh the canyons around these footprints now, or when the enclosing deferral…, schedule_footprints(), deferred_building_heights(), _flush_building_heights(), Collect the buildings building_height_from_dsm would measure inside the block…

### Community 195 - "Community 195"
Cohesion: 0.50
Nodes (5): CrossTwin App Icon (android-chrome-512x512), Cyan wireframe/grid half representing geospatial digital model, Digital twin concept: real city (left) mirrored by wireframe model (right), Isometric city block with buildings, trees, park and river, Green-to-cyan orbit ring linking physical and digital halves

### Community 196 - "Community 196"
Cohesion: 0.60
Nodes (4): message(), messageFromText(), readJson(), RFC-9457

### Community 197 - "Community 197"
Cohesion: 0.40
Nodes (4): BBOX_FROM_LEVEL picker level (coarsest wins), Area of Interest bbox map panel, initBboxMap(), toggleArea()

### Community 199 - "Community 199"
Cohesion: 0.40
Nodes (4): _code_state(), provenance(), (commit, dirty) of the running code; commit is None when git is unavailable.…, What produced a result: the process and its version, the code (commit,…

### Community 200 - "Community 200"
Cohesion: 0.40
Nodes (5): fetch_daily(), KNMIError, ValueError, Raw CSV of the DAILY_VARS for every KNMI station between two dates (inclusive)., An expected failure shown to the user as-is (KNMI unreachable, no station data).

### Community 203 - "Community 203"
Cohesion: 0.50
Nodes (4): postcodes_at_point(), Built once per process: creating a GDAL/PROJ transformation is the slow part of…, {'postcode4': Postcode4 or None, 'postcode6': Postcode6 or None} containing a…, _wgs84_to_storage()

### Community 207 - "Community 207"
Cohesion: 0.50
Nodes (3): rate_limit_deployment(), Deployment checks: ``uv run python manage.py check --deploy``. The rate limits…, register

### Community 208 - "Community 208"
Cohesion: 0.67
Nodes (4): CrossTwin App Icon (192x192), Isometric digital twin city motif (solid buildings blending into wireframe buildings), Green park/land base with trees and blue water/street edge, Teal orbit rings and clouds on navy rounded-square background

### Community 209 - "Community 209"
Cohesion: 0.50
Nodes (3): initializeUI(), selectAllLayers(), toggleLayersDrawer()

### Community 211 - "Community 211"
Cohesion: 0.50
Nodes (4): (rental share %, source) of a neighborhood: its own social profile's, else the…, rental_share(), mean_rental_share(), Mean rental share (%, 0-100) of the other neighborhoods' records; None without…

### Community 212 - "Community 212"
Cohesion: 0.50
Nodes (3): calculate_supply_demand(), Housing supply vs demand for a city and year. DAG edges: Total_Population ->…, HousingSupplyDemand

### Community 213 - "Community 213"
Cohesion: 0.50
Nodes (4): queen_neighbors(), {i: [j, ...]} of the polygons that share at least a point with polygon i (queen…, Row-standardised queen weights (libpysal.weights.W), ids 0..n-1 in the order of…, spatial_weights()

### Community 214 - "Community 214"
Cohesion: 0.50
Nodes (4): External data import page, PDOK CBS Sentinel-2 GEE sources, Column mapping step 2, Importer field mapping page

### Community 215 - "Community 215"
Cohesion: 0.50
Nodes (3): Resolve FK by name (case-insensitive) or id. Works for City-like foreign keys.…, _resolve_fk(), The material an imported value names: its code, its name (case-insensitive;…

### Community 217 - "Community 217"
Cohesion: 0.50
Nodes (3): main(), Run administrative tasks., Django's command-line utility for administrative tasks.

### Community 218 - "Community 218"
Cohesion: 0.50
Nodes (3): .venv/Scripts/python.exe, context7, postgres

### Community 220 - "Community 220"
Cohesion: 0.50
Nodes (4): Design anti-patterns (glow, hover-lift, shimmer gradients), Civic Cartography Dashboard design system, Palette (ink neutrals, cyanotype accent, traffic-light status), Typography (Archivo, Inter, IBM Plex Mono)

### Community 226 - "Community 226"
Cohesion: 1.00
Nodes (3): CrossTwin App Icon (apple-touch-icon), Isometric digital twin city block (solid buildings beside wireframe buildings), Urban environment elements: green park, water/canal, street grid, clouds, orbit rings

### Community 227 - "Community 227"
Cohesion: 0.67
Nodes (3): CrossTwin favicon 16x16, Browser tab icon (branding), Teal/blue cube-like glyph on light background

### Community 228 - "Community 228"
Cohesion: 0.67
Nodes (3): CrossTwin favicon (32x32), Blue rounded-square app icon with city skyline motif, CrossTwin brand identity (digital twin platform)

### Community 232 - "Community 232"
Cohesion: 0.67
Nodes (3): Weather pill, Live weather pill and weather what-if, Mapbox rain effect + KNMI radar toggle

## Knowledge Gaps
- **187 isolated node(s):** `TpwSource`, `Vegetation_Coverage -> DSM (DSMVegetationPatch)`, `Delete confirmation`, `Sentinel-2 broadband albedo on LandCoverVector (RS_Imagery -> LandCover partial)`, `Vegetation Coverage what-if slider` (+182 more)
  These have ≤1 connection - possible missing edges or undocumented components. (Counts symbols only; 2030 node(s) total have ≤1 connection when file, concept and rationale nodes are included.)
- **60 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `City` connect `PhysicalEnv Signals and DSM` to `Water Supply App Config`, `Water Supply Models and Signals`, `Builtup Signals and Canyons`, `Map Layers and Events`, `Map Views and Charts`, `SOLWEIG Meteorology Inputs`, `Green Spaces and Heat Indicators`, `Water Supply Chain Equations`, `Land Cover and Albedo`, `SOLWEIG Views`, `PhysicalEnv Admin and Models`, `Landing Plan Layout`, `Housing Models and Admin`, `Nature Views`, `Map Page Templates`, `LST Earth Engine Inputs`, `Raster COG Export`, `Map Edit Journal Signals`, `Community 187`, `Community 198`, `Map Page Wiring`, `Map Settings JS`, `App Icon 192`?**
  _High betweenness centrality (0.068) - this node is a cross-community bridge._
- **Why does `Neighborhood` connect `PhysicalEnv Signals and DSM` to `Builtup Signals and Canyons`, `Water Supply Models and Signals`, `Nature Views`, `Map Layers and Events`, `Map Views and Charts`, `SOLWEIG Meteorology Inputs`, `Green Spaces and Heat Indicators`, `Map Page Templates`, `Water Supply Chain Equations`, `File Upload Importer`, `Map Page Wiring`, `Urbanisation Grid Refresh`, `Raster COG Export`, `Edited DSM COG`, `Architecture Diagrams Tooling`, `App Icon 192`?**
  _High betweenness centrality (0.039) - this node is a cross-community bridge._
- **Why does `Building` connect `File Upload Importer` to `Builtup Signals and Canyons`, `Water Supply Models and Signals`, `Map Layers and Events`, `PhysicalEnv Signals and DSM`, `Map Views and Charts`, `SOLWEIG Meteorology Inputs`, `Green Spaces and Heat Indicators`, `Water Supply Chain Equations`, `Landing City Builder`, `Core Console and Views`, `Edited DSM COG`, `Architecture Diagrams Tooling`, `LST Grid`, `Landing Plan Layout`, `Feature Form Template`, `Housing Models and Admin`, `Map Page Templates`, `Map Editor JS`, `LST Tool JS`, `Community 193`, `Community 194`, `Earth Engine Auth`?**
  _High betweenness centrality (0.032) - this node is a cross-community bridge._
- **Are the 44 inferred relationships involving `City` (e.g. with `CityAdmin` and `cities_within()`) actually correct?**
  _`City` has 44 INFERRED edges - model-reasoned connections that need verification._
- **Are the 44 inferred relationships involving `Neighborhood` (e.g. with `NeighborhoodAdmin` and `cities_within()`) actually correct?**
  _`Neighborhood` has 44 INFERRED edges - model-reasoned connections that need verification._
- **Are the 32 inferred relationships involving `Building` (e.g. with `buildings_near()` and `compute()`) actually correct?**
  _`Building` has 32 INFERRED edges - model-reasoned connections that need verification._
- **Are the 26 inferred relationships involving `Property` (e.g. with `remove()` and `_tables()`) actually correct?**
  _`Property` has 26 INFERRED edges - model-reasoned connections that need verification._