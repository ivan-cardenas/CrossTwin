# TODO — Unimplemented DAG Edges

The DPSIR causal graph in [`core/DAG.dot`](core/DAG.dot) defines 108 distinct edges (109 edge lines; `Total_Water_Prod -> OPEX` is listed twice; recount 2026-12-08, `core/test_dag.py::parse_dag`). **69 are backed by real derivation logic** (15 partial, 22 gaps, 2 lagged) (count as in `docs/claude/DAG_COVERAGE.md`) — a `save()` method or a `calculations.py` function that actually reads the source field, not just a docstring claiming the edge. The rest are either flat stored fields with no computation, or `calculations.py` functions whose docstring claims an edge the code doesn't implement.

This file tracks the gaps, grouped by app. When one is closed, move it to the "Done" note at the bottom (or delete the line) and add the `# DAG edges:` comment to the implementing function per the convention in `CLAUDE.md`.

## Import bugs

- [X] `uv run` / `uv sync` fail on this machine: the `crosstwin[graphify]` extra asks for `graphify>=0.8.0`, which has no resolvable version, so only `uv run --no-sync` works. Fix the extra's pin in `pyproject.toml` (or drop it) and re-lock.
- [x] GEE importer verified against the actual configuration of each layer in the catalog (https://developers.google.com/earth-engine/datasets/catalog), 2026-11-09, retrieval tested over Enschede: SMAP moved to `/008`; CHIRPS (50°S–50°N only, all zeros over NL) replaced by ERA5-Land `DAILY_AGGR` precipitation in mm/day; MODIS LST scaled to °C (`scale_factor`/`offset`); wind is √(u²+v²) per hour (`expression`); Dynamic World uses the most frequent class (`reducer: mode`) at 10 m with nearest resampling (`categorical`); downloads use each entry's `resolution_m` (default 30 m); JRC surface water entries and Hansen forest gain (2000–2012 only) removed; Hansen moved to `2025_v1_13`
- [x] GEE single-image assets (Hansen forest cover / loss) failed: `GEEImporter.export_raster` wrapped every asset in `ee.ImageCollection`, which is lazy and never raises, so the `ee.Image` fallback never ran. It now branches on `ee.data.getAsset(asset_id)["type"]`
- [x] GEE downloads carried masked pixels as 0, so missing data read as a valid value (and Dynamic World's class 0 = water looked like no data). Now `toFloat().unmask(-9999)` before download and the GeoTIFF is tagged with nodata -9999; `clip()` dropped (the download region already crops, and clip masked coarse ERA5 cells whose centre lies outside the bbox)
- [ ] Coarse GEE layers (ERA5 precipitation/wind, SMAP) come back as ~2×2 px over a city bbox at their native resolution; check that loading such a raster into the DB/COG works end to end from the importer UI

## administrative

- [x] `City.popGrowthRate` — now derived in `City.save()` from `population.annual_growth_rate()` (CBS compound annual growth rate over the city's imported projection years)
- [x] Population curve moves with change, it should be a static curve for bounds and the change can move, the bounds work as comparative 
- [x] `urbanizationRate` — now the growth of the Degree of Urbanisation urban area (classes 21–30, 100 m grid) between stored CrossTwin population years (`builtup.Urbanisation`, mirrored to `City.urbanizationRate`). GHSL GHS-SMOD / GHS-POP epochs are importable as reference layers only (scales do not match), never used in the rate. `docs/DEGREE_OF_URBANISATION.md`

- [x] Housing demand depends on the projected population — `HousingSupplyDemand.demand_units` is derived in `save()` (baseline population ÷ CBS persons per home, `housing/calculations/chain.py`) and refreshed by `housing/signals.py` when the city population, the median `PopulationProjection` or the `HouseholdSize` changes (see builtup / housing)
- [x] `urban_area` — now cascades Neighborhood → District → City → Province via `administrative/signals.py::_recompute_population()` (generalized to also sum `urban_area`), sourced at the Neighborhood level from `physicalEnv.LandCoverVector` spatial intersection area (`physicalEnv/signals.py`)
- [x] `Urbanization` node removed from `core/DAG.dot` (2026-11-10, `docs/DAG_REVISIONS.md`): urbanisation is measured as the State node `Degree_Urbanisation` (`Total_Population/Buildings/LandCover -> Degree_Urbanisation`, implemented) and the growth chain is explicit: `New_Units -> Buildings -> Streets -> LandCover -> CityArea` (`Buildings -> LandCover` and `LandCover -> CityArea` implemented; `Buildings -> Streets` flipped to `Streets -> Buildings` on 2026-11-12)
- [x] `New_Units -> Buildings` (a completed housing project with a generated layout becomes streets, buildings and dwellings, `builtup/calculations/materialise.py`), `Streets -> LandCover` (editor streets as road land cover, `landcover.street_area`) — 2026-11-12, map Actions menu → Neighbourhood generator
- [ ] `Streets -> Buildings` is partial (flipped from `Buildings -> Streets` on 2026-11-12): editing a generated street does not re-place its buildings; `Streets` has no parent (`New_Units -> Streets` not in the DAG)
- [ ] Generator: connect the generated street grid to the nearest existing streets
- [ ] `Total_Population -> Anthropogenic_Heat`: no anthropogenic-heat model or calculation exists (feeds `Anthropogenic_Heat -> Meteorology`, see urban_heat)
- [x] `Total_Population -> NumberUsers` and `Coverage_WS_Area -> NumberUsers` — a users location is each property (home): `UsersLocation.save()` (one per neighborhood) derives `usersTotal` = Σ residents of its properties and `populationServed` = Σ residents of the properties within `buffer_m` of a pipe (`watersupply/calculations/users.py`); coverage % = served / users. Refreshed when residents, properties, pipes or the coverage buffer change (2026-11-12)
- [ ] `CityArea -> Network` is partial (2026-11-13): `CoverageWaterSupply.save()` stores the city's urban land cover outside the pipe service area (`urban_area_km2`, `uncovered_urban_km2`, `uncovered_urban_pct`; `watersupply/calculations/network_gap.py`), refreshed by `physicalEnv.signals.urban_area_changed` and pipe changes, shown on the Network Coverage card. Still open: the network is flagged, not extended (no proposed pipe routes)



## physicalEnv

- [ ] `RS_Imagery -> LandCover` is partial: only the Sentinel-2 albedo attribute is derived (`physicalEnv/calculations/albedo.py::measure`); the land-cover classes are still plain imports. (`RS_Imagery -> LST` is done: `urban_heat/lst/`)
- [x] `LandCover/Soil_Type -> Infiltration -> Available_FW`, `Meteorology -> Available_FW` — the dashboard card computes event infiltration (SCS); `AvailableFreshWater.save()` now stores `infiltrationRate_cm_h` (soil group x unsealed share) and, with a year of daily KNMI rain + Makkink ET (catalog `knmi_daily_water_balance`), `infiltrationDepth_cm` and the yield; receivers on soil, land cover, groundwater and daily meteorology refresh it
- [x] `New_Green_Area -> LandCover` — any green space (`nature.GreenSpaces`, parks = type `park`) drawn in the map editor becomes *Green urban areas* (`physicalEnv/calculations/landcover.py::green_area`, receivers `green_space_saved`/`green_space_deleted`)
- [x] `New_Units -> LandCover` — a building drawn in the map editor turns a 10 m buffer into urban fabric (`physicalEnv/calculations/landcover.py::urbanize_around`); moving or deleting it gives the land back (`release_ring`, cut pieces kept in `UrbanFabricCut`). The housing pipeline's land take (greenfield vs infill) is a dashboard statistic (`housing/calculations/indicators.py::calculate_pipeline_land_take`)

## urban_heat

- [x] `DSM -> SVF -> Tmrt/PET` chain — on demand, not in `save()`: `physicalEnv/calculations/svf.py::calculate_svf` (map SVF tool) writes `SkyViewFactor`; the Thermal Comfort tool (`urban_heat/solweig/pipeline.py::calculate`, a background `ThermalComfortRun`) runs SOLWEIG-GPU from the DSM (with the editor's building patches) + one hour of meteorology and stores one `MeanRadiantTemperature`, `UTCI` and `PET` row (PET with `pet-adjusted`, `urban_pet`). No receivers by design (heavy GPU/download work); building edits mark results stale instead (`stale_results`)
- [x] `Tmrt -> UTCI` — computed by solweig-gpu in the same run (`run_solweig`), stored as `UTCI`
- [x] `LST -> PET` — removed from `core/DAG.dot`: PET comes from `Tmrt -> PET` (SOLWEIG Tmrt + air temperature with the Koopmans urban heat island + 1.2 m wind), the Landsat LST (`urban_heat/lst/`) is a separate surface temperature and not a PET input
- [X] Thermal comfort meteorology is uniform over the view for Tmrt/UTCI, and PET's wind/UHI source areas are cut at the 50 m halo
- [x] `Buildings -> Canyon_Aspect`, `Streets -> Canyon_Aspect` — stored per street in `builtup.StreetCanyon` (H = mean of the area-weighted building heights within 30 m left/right, open side 0; W = typed `Street.width`, else facade-to-facade distance, else a class default; `builtup/calculations/chain.py`, inputs `builtup/calculations/canyon.py`), refreshed by `builtup/signals.py` when a street or a nearby building changes (deferred in imports, bulk Street finalizer, journalled for Restore). The heat dashboard's morphology card shows the length-weighted stored H/W
- [x] `Vegetation_Coverage -> DSM` — editor changes of `nature.Tree` (paraboloid crown) and `nature.Forests` (flat 15 m on the gained area, cleared on the lost area) as `DSMVegetationPatch`, applied by `dsm_patches.apply_patches`; parks and green spaces are not sources (their outlines don't record trees)
- [x] `Canyon_Aspect -> DSM` — removed from `core/DAG.dot`: H/W is derived from the buildings, which already reach the DSM through `Buildings -> DSM`
- [x] `Canyon_Aspect -> Meteorology` — replaced by `DSM -> PET` (2026-11-16): SOLWEIG's PET takes the UHI and 1.2 m wind from the patched DSM's frontal areas, not from the stored H/W
- [x] `calculate_urban_morphology()` / `get_thermal_indices()` — dashboard reads, not DAG edges (2026-11-17): the raster-to-raster edges are the on-demand SVF / SOLWEIG / LST pipelines; these two only read stored nodes that nothing downstream consumes, so they need no receiver. `get_thermal_indices()` now takes Tmrt, PET and UTCI from one observed SOLWEIG run (`select_thermal_run`: most coverage of the unit in 1 % steps, then the latest hour) and reports the run and each index's `coverage_pct` (shown under the PET/UTCI gauges); its docstring no longer claims edges
- [ ] `PET -> NBS`, `UTCI -> NBS` — `calculate_nbs_coverage()` counts NBS geometries but reads neither the PET nor the UTCI raster
- [~] `Climate_Change -> Meteorology` — partial (2026-11-13): KNMI'23 scenarios (Klimaateffectatlas current / 2050 high / 2100 high, plus all Ld/Ln/Hd/Hn) from the map's Scenarios panel shift the heat panel's weather and the water panel's rain event and recharge (delta-change, `weather/calculations/climate.py`). The heat panel has two modes: average day (Table 1 daily max/min, understates heat waves) and heat-wave day (2026-11-14: warmest-day change at the nearest of KNMI's five key-figure stations, data portal). Still open: not applied to SOLWEIG/LST runs or stored records, no 2150 horizon; the heat-wave day shifts the observed weather (meaningful on a hot day only) and uses five stations (Twente falls to Groningen/Eelde); the portal does not define "warmest day" (values match the warmest daily mean).
- [ ] `Anthropogenic_Heat -> Meteorology` — `get_latest_meteorology()` (`urban_heat/calculations/indicators.py`) claims the edge but has no anthropogenic-heat term. There are possibilities of using WRF/BEP + BEM to calculate the anthropogenic-heat term. 


## builtup / housing

- [x] `Total_Population, Household_Size -> Housing_Demand` — `housing.HouseholdSize` (CBS households 86291NED, catalog `CBS_Households`; the population is the median `PopulationProjection` already imported by `CBS_PopulationForecast`, so there is a single population import; `average_size` derived in `save()` and re-derived by signal when the forecast arrives later); `HousingSupplyDemand.demand_units` = baseline population ÷ persons per home. The housing dashboard slider is now *Average persons per home* (default = the CBS value of the unit; a what-if via `chain.what_if_demand`, never written)
- [x] `Household_Size -> Property` — `builtup.Property.residents` of every dwelling (BAG *Residential function*) = the city's latest average, written by `housing/signals.py` (one `update()` per city; bulk imports deferred)
- [x] Years before the population forecast (2014-2022): observed 1 January populations (CBS 03759NED, catalog `CBS_HouseholdPopulationObserved`, 2026-11-28) fill `HouseholdSize.population` only where no median forecast exists (`HouseholdSize.derive` prefers the forecast), so `PopulationProjection`, its trend extrapolation and the population curves stay forecast-only. Import order does not matter
- [x] `HousingSupplyDemand.supply_units` is the CBS dwelling stock at year end (`EindstandVoorraad_22`; it imported the Q4 net change `SaldoVoorraad_21` before 2026-11-19; re-imported 2026-11-28 for the seven loaded municipalities). Districts/neighborhoods use the mapped BAG dwellings (`indicators.supply_demand_from_dwellings`), since CBS has no stock below the municipality
- [ ] Decide whether city supply should add `New_Units` completions to the CBS stock
- [x] Dashboard residents follow the dashboard year (2026-11-28): `calculate_dwellings(unit, year)` = dwellings of each city × that city's `HouseholdSize.for_year` size; the stored `Property.residents` stays the city's *latest* size (the water module's current users). Open: the household forecast CBS 85172NED still has no data (CBS removed it in 2023, checked 2026-11-28), so forecast years carry the latest observed size forward; the dashboard says so (`household_size_carried`). Import it as `HouseholdSize` rows for 2027+ when CBS republishes it
- [x] Dashboard note when a city's or province's population only covers the imported neighborhoods (2026-11-28): `calculate_population_coverage` compares the shown population with the CBS whole-gemeente figure (`chain.baseline_population`) and the panel shows the share; districts and neighborhoods get none
- [ ] `Housing_Demand -> Zoning_Status` and `Housing_Demand -> House_Price_Index` — demand is now stored, but nothing reads it yet; households are not split by tenure (owner/rental) or size class
- [x] `Accessibility -> Property` implemented 2026-11-26 (hedonic fit `housing.PriceModel`, `property_price.reprice`, docs/ACCESSIBILITY_PLAN.md Phase 4); open: a first real run on Delft
- [ ] House prices, first real run (Phase 3 of `docs/ACCESSIBILITY_PLAN.md`): `housing.WOZValue` and `CBS_WOZ_2024` still need a run on Delft (NVM was removed 2026-11-27).
- [ ] `Zoning_Status -> Property` — `Property` has no `save()` logic
- [ ] `Property -> House_Price_Index/Mortgage` — `Mortgage`/`HousePriceIndex` `calculations.py` functions only average pre-existing stored values
- [ ] `Water_Tariff_Afford -> Income_Expenses` (rent and mortgage are derived since 2026-12-07; the income is imported from CBS as the mean standardised disposable income, not a median) — `HousingAffordability.medianRent`/`medianMortgage`/`medianIncome` were typed inputs, never pulled from `Mortgage`, `Rentals`, or watersupply tariffs (the stress level itself is now derived: `Income_Expenses`/`Social_Profile -> Affordability_Stress`)
- [ ] Validate the affordability-stress parameters (`housing/calculations/chain.py`): 30/40 % bands on gross income (Eurostat uses disposable income) and the `SES_WEIGHT` = 10 %/SD, which is a calibration assumption without a published coefficient; run a sensitivity check
- [ ] `Credit_Supply -> Mortgage` — unimplemented
- [ ] No `NumberUsers` model — `NumberUsers -> Water_Tariff_Afford` unimplemented (`MeteredResidential.userAffordability_PCT` is a flat input)
- [ ] `Zoning_Status -> New_Units` — `calculate_new_units()` (`housing/calculations/indicators.py`) sums `HousingProject.project_units` and never reads `ZoningArea` / zoning status
- [ ] `New_Units -> Housing_Supply` is partial — completed projects are counted on the dashboard but never added to `HousingSupplyDemand.supply_units` (see the supply derivation item above)
- [ ] `Housing_Supply -> Property`, `Property -> Rent`, `Property -> Affordability_Stress`, `Mortgage -> Affordability_Stress` (direct edge) — `calculate_property_indicators()` / `calculate_rent_indicators()` only average stored `Property` / `Rentals` fields; no `save()` derives rent or stress from property values
- [ ] `Central_Bank -> Mortgage` — `calculate_mortgage_indicators()` shows `CentralBankPolicy` next to averaged `Mortgage` rows; no payment is derived from the policy rate / LTV / LTI limits (same situation as `Credit_Supply -> Mortgage`)
- [x] `Buildings` can get height value from DSM — every save without a height is measured from the DSM (`physicalEnv/signals.py::building_height_from_dsm`, a `pre_save` receiver: builtup may not import physicalEnv; `building_heights.height_from_dsm`), collected and measured once per `deferred_cascades()` block in bulk writes; map-editor buildings are never measured (a what-if over a replaced building would take the old roof), they keep their own height / floors × 3 m above the ground; imports already filled it (`_fill_building_heights`, `fill_under_dsm`)

## watersupply

- [x] `Network -> Real_Losses` — `NonRevenueWater.pipe` FK links each real loss to the `PipeNetwork` where the leakage is presumed (required for real, forbidden for apparent losses in `clean()`); `calculate_nrw()` returns `real_losses_by_pipe` (m³/day and m³/km/day)
- [ ] `calculate_collection_ratio()` ignores the acceptance rate (`User_Acceptance_WS -> CollectionRatio`); the affordability share is in since 2026-12-09 (confirm: `userAffordability_PCT` read as the max % of income)
- [ ] `calculate_opex_recovery()` does not reference NRW (revenue follows the year and the affordable collection since 2026-12-10)
- [ ] `Samples_WQ -> User_Acceptance_WS` — `calculate_water_quality()`'s `acceptance_rate` is `Avg('acceptanceRate')`, unrelated to computed compliance
- [ ] `WT_Efficiency -> WT_Cost` — `WaterTreatment` has no `save()`
- [x] `Apparent_Losses -> ILI` — removed from the DAG (IWA ILI counts real losses only); replaced by `Network -> ILI`: `LeakageIndex` per year, UARL = Σ per city (18 Lm + 0.8 Nc + 25 Lp) x P with the city's editable `CoverageWaterSupply.avg_pressure_m` (2026-11-15)
- [ ] Non-latest-year `SupplySecurity` records aren't refreshed by signals — `OPEX`/`ExtractionWater`/`MeteredResidential`/`ImportedWater` carry no year field, so only the latest `OPEX`/`SupplySecurity` record is refreshed
- [ ] `Total_Extraction -> Area_Drought` — `calculate_drought_area()` only sums stored `AreaAffectedDrought` polygons; design in `docs/groundwater_drought_damage_plan.md` / `docs/groundwater_drought_damage.md`
han
- [x] `Energy_Consumption -> OPEX` — not a term of `OPEX.save()` (the energy cost is assumed inside each well's `opex_EUR_m3`); decide whether to keep it implicit or derive it from `Energy_Consumption` x `ElectricityCost` (2026-11-14: derived in `OPEX.save()`, pump kWh x province price, replacing each well's `energy_EUR_m3`)
- [ ] `WT_Efficiency -> Samples_WQ` — `calculate_water_quality()` averages `treatment_efficiency` beside the compliance ratio, but efficiency does not affect it (`Samples_Taken -> Samples_WQ` = ok / taken is fine)

---

## Other inline TODOs (non-DAG)

Collected from `#TODO` comments across the codebase:

**physicalEnv**
- [x] Auto-calculate `LandCoverVector.percentage` — now polygon area / City `area_km2` x 100 on every save (`physicalEnv/signals.py::landcover_percentage`, pre_save) and set-based for bulk imports and changed city boundaries (`physicalEnv/calculations/landcover.py::refresh_percentages`); null without a city
- Add Vegetation Coverage and Builtup Coverage as additional fields on `LandCoverVector` (`physicalEnv/models.py`)

**builtup**
- Network accessibility follow-ups: a building added or moved is not scored until the next recompute (no `Buildings -> Accessibility` edge in `DAG.dot`; decide whether to add one); tied amenities at equal network distance resolve in pandana's order (pinned in `uv.lock`); a way deleted from OpenStreetMap is not removed on re-import (`importer/osm_network.py`); one-way streets and the bicycle one-way exemption are ignored; amenity/park/network scores depend on OSM completeness; a single map edit recomputes inside the save (move to a background worker if it is slow on a dense city)
- Define green visibility index and calculation method for `Property.greenVisibility` (`builtup/models.py`)

**watersupply**
- `UsersLocation.neighborhood` FK — decide whether this should be City-level or per-point (`watersupply/models.py`)
- `TotalWaterProduction.source` — handle imported or multiple sources (`watersupply/models.py`)

**housing**
- Validate affordability stress level thresholds against literature (`housing/models.py`)
- Connect `HousingAffordability.medianExpenditure` with water and electricity expenditure data (`housing/models.py`)
- Decide whether affordability index should use median disposable income instead of median income (`housing/models.py`)

**urban_heat**
- Add measurement method, source, and metadata fields to raster models: MRT, UTCI, SVF, LST (`urban_heat/models.py`)

---

## Product / feature backlog


**Data sources & indices**
- [ ] Review current spectral indices (e.g. NDVI, NDWI) against recent remote-sensing research and evaluate whether better-performing alternatives exist for CrossTwin's Dutch/urban context.
- [X] Evaluate Copernicus Destination Earth as a data source — note its native resolution is ~5km, coarse relative to CrossTwin's typical city/neighbourhood-scale Dutch datasets, so assess whether it's actually useful before integrating.
- [X] Evaluate the Dutch Klimaateffectatlas (Climate Atlas) as a source: review what maps/layers it offers and whether/how to import or link to them.
- [x] Cloud-coverage filtering (max ~10%) for satellite imagery imports — already implemented, confirm still working as part of Sentinel-2/GEE import paths before deleting this line.

**Import / update workflow**
- [ ] Add an "update" action to the importer UI that re-checks an already-imported dataset against its source (PDOK/CBS/etc.) for upstream changes and re-imports only what changed, instead of only supporting one-off imports.
- [x] Overview panel listing currently active/visible map layers — already implemented, confirm still working before deleting this line.

**Alerts & reporting**
- [ ] Design an alerting/notification system: instant messages or alarms triggered when an indicator crosses a defined threshold (e.g. water supply security drops, extreme heat).
- [ ] Design pre-written/templated narrative summaries for indicator dashboards (auto-generated text describing what the computed values mean), rather than showing only raw numbers and gauges.

**External collaboration / methodology**
- [ ] Follow up with Carolina Pereira's climate-data app as a reference: it covers WBGT only as a quick proxy indicator; importing it would mean parsing a CSV feed per weather station, which looks tractable.
- [ ] Write the paper's Methodology section: document the development choices and steps taken across the project and the reasoning behind each.
- [ ] Coordinate with Mila to review how comparable projects approach this (e.g. Rakibun's example), to align methodology/approach.

**Domain data model / import design**
- [x] Parks: stored as `nature.GreenSpaces` with `type = 'park'` (`GreenSpaces.objects.parks()`), imported from OSM (`osm_parks`, `leisure=park`); BGT recreation areas (`bgt_greenspace_park`) land in the same model with their `plus_type`
- [ ] `builtup.Facility` — no import path exists yet; design how to source facilities from OpenStreetMap or Google Places/Maps.
- [ ] Confirm where zoning data should live and how additional sources should import into it — `builtup.ZoningArea` already receives INSPIRE spatial-plan data via the `pdok_landcover_kadaster` import, but zone *type* classification still has no source (see the existing `plu:ZoningElement` note in `importer/external_catalog.py`).
- [x] Design how surface albedo could be derived for `LandCoverVector.material` from satellite band math — `LandCoverVector.albedo` is the zonal mean of a Sentinel-2 broadband albedo raster (`sentinel2_albedo_raster`, Bonafoni & Sekertekin 2020, `physicalEnv/calculations/albedo.py::measure`; DAG `RS_Imagery -> LandCover`, partial); polygons without one use `material`, set from the class's `default_material` (Oke et al. 2017 Table 5.1, 45 surfaces, offered as the material options in the importer and the map editor); editor building rings get a roof + paving estimate; a park drawn in the editor becomes *Green urban areas* land cover (`New_Green_Area -> LandCover`, `landcover.green_area`)
- [ ] Verify the Sentinel-2 albedo coefficients against Bonafoni & Sekertekin (2020) Table I, and run `sentinel2_albedo_raster` end to end for Enschede (check per-class ranges: water < 0.1, urban 0.1–0.2, grass ~0.2)
- [ ] Nothing reads albedo yet: feed `LandCoverVector.effective_albedo` into SOLWEIG (per-cell albedo instead of the UMEP class value) or a SUHII calculation
- [ ] `albedo.measure` clips the whole raster once per polygon; check its run time on a city-sized raster (tile the raster in PostGIS if it is slow)
- [ ] Design how land-cover *changes between survey years* should propagate to dependent calculations — e.g. surface reflection/albedo — rather than each being a flat, independently-set field (`AvailableFreshWater` infiltration now follows the latest land-cover year by signal).
- [ ] Link `builtup.Building`/`builtup.Property` to `housing` models via the BAG `woonfunctie` (residential-use) classification — partly done: `housing.ResidentialProperty` (proxy on dwellings) and `Property.residents` (set from `HouseholdSize`) connect them by signal; there is still no FK from `HousingSupplyDemand`/`HousingProject` to buildings.
- [ ] Decide whether the admin-hierarchy layer (Province/City/District/Neighborhood) should always stay available in `Config.js`'s `TOOL_CATEGORIES` for indicator grouping, given that makes map-click popup queries harder to disambiguate against other layers.
- [ ] Decide whether groundwater should stay as its own domain — currently little derivation logic actually uses it.
- [ ] Investigate whether underground-infrastructure navigation/visualization is feasible to add.
- [x] `builtup.Park` merged into `nature.GreenSpaces` (2026-11-11, migration `nature/0004_move_builtup_parks` copies the rows and re-points editor-park land cover; `docs/DAG_REVISIONS.md`). No DAG change: `Green_Area` / `New_Green_Area` already mean green space in general
- [x] Park space = green spaces of type `park` + BGT recreation areas (type `recreatie…`: sports fields, playgrounds), `GreenSpaces.objects.park_space()`; used by the `builtup` park area per inhabitant and `urban_heat.calculate_green_area`. Other types (gardens) do not count
- [ ] `Green_Area -> Vegetation_Coverage` is partial: vegetation coverage is the green-area share computed on the dashboard, never stored
- [ ] Investigate whether an infiltration-capacity table or map exists for the Netherlands that could replace the SCS soil-group rate ranges behind `AvailableFreshWater.infiltrationRate_cm_h` (now derived from soil map x land cover).
- [ ] Decide how to define "degree of urbanisation" for CrossTwin — CBS defines it via address density per km² (5-band classification: <500 to 2,500+ addresses/km²), but the project's actual interest is urban-sprawl *growth over time*, which needs a different metric/approach.
- [ ] Decide which domain app should own the Population Density raster layer (e.g. `administrative` vs `physicalEnv`).
- [ ] From point data like amenities, a interpolated raster should be created using euclidean distance. Each raster should be a separate layer in the map, and the UI should show the map layer as a heat map.
- [ ]  The zoning plans that carry these land-use codes come as one 28.7 GB national file, so every import reads the whole file, however small the area you pick.
  >
  > Every zoning import reads all 28.7 GB
  > * PDOK publishes the Dutch planned land-use data (where the HILUCS land-use links come from) as a single 28.7 GB GML file (a large XML map file). There are no regional pieces.
  > * The current importer goes through that file from top to bottom and keeps only the plans inside your chosen area. Picking a small area does not cut the download.

- [ ] Add 3D models for trees and ammenities. trees can get height from DSM. 

**HTMX indicator dashboards**
Existing three-layer pattern (`calculations.py` + `views.py` + templates, see CLAUDE.md) is built for `watersupply`, `housing`, `urban_heat` and `builtup` so far.
- [x] Build the HTMX indicator dashboard for `builtup` (`/builtup/indicators/<level>/<location>/<year>/`; what-if: additional park area).
- [ ] Build the HTMX indicator dashboard for `Energy`.
- [ ] Build the HTMX indicator dashboard for `nature`.
- [x] Housing indicator dashboard 

**Weather**
- [x] Live weather feed in the map UI: a weather pill at the top centre of the map shows the current weather at the map centre (Open-Meteo nowcast, `weather/live.py`, `/weather/live/`, cached per ~2 km cell for 10 min; `core/static/js/WeatherPill.js`). A click opens the Urban Heat panel, whose weather sliders (air temp., humidity, wind, solar radiation) are a what-if: weather-only heat stress (Steadman apparent temperature in shade/sun, BoM approximate WBGT; `urban_heat/calculations/chain.py`), never stored, mirrored on the pill with a *What-if* badge
- [ ] Live data comes from a model (Open-Meteo), not a physical station: connect to real-time station data (KNMI Data Platform `10-minute-in-situ-meteorological-observations`, needs `KNMI_API_KEY` and a NetCDF4 reader) if station measurements are wanted
- [ ] The weather what-if does not recompute the stored PET/UTCI rasters (those need a SOLWEIG run); consider prefilling the Thermal Comfort tool's manual weather from the panel's what-if
- [x] Evaluate whether Mapbox's live rain-radar rendering can be combined with the pill (the KNMI radar forecast WMS layer already exists). Mapbox has no rain radar for the Netherlands: its precipitation tilesets (`raster-array`) cover Japan only, and `map.setRain`/`setSnow` (GL JS ≥ 3.9, experimental) are screen-wide particle effects that only take zoom/light expressions, so they cannot show where it rains. Done: the pill's live weather code switches the rain/snow effect on as ambience (zoom ≥ 11–13, off with `prefers-reduced-motion`), and while it rains a *Radar* button beside the pill toggles the KNMI radar WMS layer (`WeatherPill.js`)
- [ ] Drive the rain effect from the KNMI radar value under the map centre instead of Open-Meteo's model precipitation (needs a GetFeatureInfo call through the WMS proxy)

**urban_heat (duplicate of gaps already tracked above)**
- The "create LST/PET/SVF/SUHII calculation functions, see SOLWEIG" item: LST (`urban_heat/lst/`), SVF (`physicalEnv/calculations/svf.py`) and Tmrt/UTCI/PET (`urban_heat/solweig/`) now exist; SUHII has no calculation yet; `LST -> PET` was dropped from the DAG, PET comes from Tmrt (see the `## urban_heat` section).

## ogcapi (OGC API via pygeoapi, `/ogc/v1`)

- [ ] JSONB / ARRAY / DATE columns log `Unsupported column type` from pygeoapi's SQL provider (`get_fields`): values are served correctly (checked for DATE and ARRAY against the database), but `/schema`, `/queryables` and the OpenAPI document type them as `string` (12 columns in 11 layers; DATE keeps `format: date`). Cosmetic. Either accept, set `OGC_API_LOG_LEVEL=ERROR` to hide the log line, or fix upstream in pygeoapi (`column_type_map` in `provider/sql.py`); do not patch the private function here
- [ ] Layer schema description is incomplete: `/collections/{id}/schema` and `/queryables` list only column names and types, with no `title` (human label) and no `description`/units per property (pygeoapi's SQL provider reads the database, not the Django fields). Fill them from the models' `verbose_name` and `help_text` (units are mostly in `help_text`, e.g. "people per square kilometer"), for example by emitting a per-collection `fields`/`title` mapping in the generated config or serving the schema from the model metadata (`ogcapi/management/commands/ogc_config.py::feature_resource`)
- [ ] JSONB value output is unchecked: `housing.HousingProject.generator_params` is the only JSONB column and its table was empty; add a test with a committed row
- [ ] Six proxy models with a filtering manager are not published as collections (pygeoapi would read the parent's whole table): `builtup.AccessibilityBike`, `AccessibilityWalk`, `UrbanisationCellLocal`, `UrbanisationCellOriginal`, `housing.ResidentialProperty`, `WOZValueLatest`. Publish them through database views if they are needed (`ogcapi/management/commands/ogc_config.py::is_filtered_proxy`)
- [ ] Raster records in the catalogue have no `dcat:distribution` / links yet (coverage + tile links come with Phase 5); process records come with Phases 3 and 4
- [ ] pygeoapi 0.24 builds its version prefix as `path('^v1/', ...)`, which never matches in Django; `ogcapi/urls.py` strips the prefix itself. Report upstream and drop the workaround when fixed
- [ ] Features Part 4 (`create-replace-delete`) is removed from pygeoapi's conformance list by mutating its module-level lists (`ogcapi/urls.py::_drop_unoffered_conformance`); re-check the list names after every pygeoapi upgrade (`ogcapi/tests/test_features.py::NoTransactionsTests`)
- [ ] `ogcapi/urls.py::ogc_dispatch` is `csrf_exempt` so the open what-if POSTs work for API clients: Phase 4's auth wrapper must re-enforce CSRF and `is_staff` on the write processes
- [ ] The generated config is read once per process: restart `runserver` after `manage.py ogc_config` (`start.bat` regenerates on every start)
- [ ] Raster coverage collections (OGC API - Coverages) are not published: rasters are per-run COG files (many rows per model), not one file per collection. Raster catalogue records link to TiTiler's `/tileMatrixSets` instead. Decide whether to add a pygeoapi `rasterio` coverage provider per layer
- [ ] Vector tiles are served for every collection (`MVT-postgresql`, zoom 0-20) with all columns as attributes and no row cap; check size/latency on `builtup-building` and `builtup-networkedge`. the global route is `/ogc/v1/TileMatrixSets` (capital T); pygeoapi 0.24's Django view of `TileMatrixSets/{id}` calls the list handler with the id (TypeError), overridden in `ogcapi/urls.py::tile_matrix_set`: drop the override once upstream is fixed. TiTiler serves its own `/tileMatrixSets` on :8001
- [ ] Job manager: pygeoapi advertises `async-execute` on the read-only what-if processes too (they still answer at once, with `Preference-Applied: wait`, and never create a job). `ogcapi.Job` owns the `jobs` table: run `migrate` before `ogc_config`, or pygeoapi creates its own table and the migration fails (`relation "jobs" already exists`). Job results are files under `ogcapi/generated/jobs/`
- [ ] Phase 4 review nits: the panel views now read what-if query parameters on first load (plain URLs unchanged); `accessibility_calculate` and `price_model_reprice` return a `ValueError` raised inside the computation as 409 (was a logged 500); `thermal-comfort` runs SOLWEIG inside the job thread (one GPU run at a time still applies)

## OTHERS

- [ ] Add "Various Forest Assets Pack" (https://skfb.ly/pCEzX) by Dari is licensed under Creative Commons Attribution (http://creativecommons.org/licenses/by/4.0/). to reference in the map for 3D model

## Missing edges (22 gaps)

These come from core/dag_status.py, grouped by the sector of the edge's target.

Water (8)
- NumberUsers -> Water_Tariff_Afford
- Total_Extraction -> Area_Drought
- User_Acceptance_WS -> CollectionRatio
- NRW -> OPEX_Recovery
- WT_Efficiency -> WT_Cost
- WT_Efficiency -> Samples_WQ
- Samples_WQ -> User_Acceptance_WS

(The ninth item is Total_Extraction -> Area_Drought; the tenth is User_Acceptance_WS -> CollectionRatio; both listed above.)

Housing (7)
- Housing_Demand -> Zoning_Status
- Housing_Demand -> House_Price_Index
- Housing_Supply -> Property
- Zoning_Status -> Property
- Zoning_Status -> New_Units
- Property -> Affordability_Stress
- Property -> Rent
- Credit_Supply -> Mortgage

Heat (2)
- Total_Population -> Anthropogenic_Heat
- Anthropogenic_Heat -> Meteorology

Nature (2)
- UTCI -> NBS
- PET -> NBS

Energy (1)
- Energy_Cost -> Energy_Consumption

### Partial edges (15)

These have only part of their logic, for example only as a dashboard what-if:
- Streets -> Buildings
- CityArea -> Network
- RS_Imagery -> LandCover
- Green_Area -> Vegetation_Coverage
- House_Price_Index -> Property
- New_Units -> Housing_Supply
- Property -> Mortgage
- Central_Bank -> Mortgage
- Water_Tariff_Afford -> Income_Expenses
- Energy_Cost -> Income_Expenses
- Mortgage -> Income_Expenses
- Rent -> Income_Expenses
- Income_Expenses -> Affordability_Stress
- Mortgage -> Affordability_Stress
- Total_Water_Prod -> Energy_Consumption

### Lagged edges (2)

- Property -> House_Price_Index
- Network -> New_Units