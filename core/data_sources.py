"""
Every external source CrossTwin reads, for docs/DATA_SOURCES.md
(written by tools/data_sources.py; core/tests/test_data_sources.py checks
the file is current).

The importer catalog (importer/external_catalog.py) lists its own datasets;
this module adds what is fetched elsewhere (map tools, weather, Earth Engine
inputs of calculations) and the regulations, standards and literature that
equations and checks cite. When code starts reading a new source or citing
a new rule, add it here and run `uv run python tools/data_sources.py`.
"""

# Sources read outside the importer catalog: (name, provider, endpoint/asset, used by, notes)
OTHER_SOURCES = [
    ("Current weather (map weather pill, heat what-if baseline)", "Open-Meteo",
     "https://api.open-meteo.com/v1/forecast (`current=`; `OPEN_METEO_URL`)",
     "weather/live.py::current_weather", "No key; cached per 0.02° cell for 10 min."),
    ("KNMI daily and hourly station data", "KNMI (Royal Netherlands Meteorological Institute)",
     "https://www.daggegevens.knmi.nl/klimatologie/daggegevens, .../uurgegevens",
     "weather/knmi.py (daily water balance), urban_heat/solweig/met.py (SOLWEIG met)",
     "RH, EV24, FG, TG, Q, UG (daily); hourly for the Thermal Comfort tool."),
    ("ERA5 hourly reanalysis", "ECMWF via Google Earth Engine", "ECMWF/ERA5/HOURLY",
     "urban_heat/solweig/met.py, urban_heat/lst/gee.py",
     "SOLWEIG meteorology; total column water vapour for LST after NCEP stopped (2026-03-18)."),
    ("ERA5-Land hourly / daily", "ECMWF via Google Earth Engine", "ECMWF/ERA5_LAND/HOURLY, ECMWF/ERA5_LAND/DAILY_AGGR",
     "importer catalog (gee_precipitation, gee_wind_speed)", "Raster imports."),
    ("Landsat 8/9 Collection 2 (TOA + Level 2 QA)", "USGS / NASA via Google Earth Engine",
     "LANDSAT/LC08/C02/T1_TOA, LANDSAT/LC09/C02/T1_TOA, LANDSAT/LC08/C02/T1_L2, LANDSAT/LC09/C02/T1_L2",
     "urban_heat/lst/gee.py", "B10 brightness temperature and QA_PIXEL cloud mask for the LST tool."),
    ("ASTER Global Emissivity Dataset", "NASA JPL via Google Earth Engine", "NASA/ASTER_GED/AG100_003",
     "urban_heat/lst/gee.py", "Bare-ground emissivity of the SMW algorithm."),
    ("NCEP/NCAR reanalysis water vapour", "NOAA via Google Earth Engine", "NCEP_RE/surface_wv",
     "urban_heat/lst/gee.py", "Total precipitable water for the SMW coefficients (until 2026-03-18)."),
    ("Copernicus Data Space (openEO, catalogue)", "ESA / Copernicus",
     "https://openeo.dataspace.copernicus.eu, https://catalogue.dataspace.copernicus.eu/odata/v1/Products",
     "importer (sentinel2_* entries)", "Sentinel-2 L2A indices (NDVI, NDWI, moisture, albedo, true colour)."),
    ("CBS StatLine OData", "Statistics Netherlands (CBS)",
     "https://opendata.cbs.nl/ODataApi/OData/, https://opendata.cbs.nl/ODataFeed/OData/",
     "importer (CBS_* entries)", "Tables 86098NED, 86291NED, 85173NED and others."),
    ("CBS Kerncijfers wijken en buurten 2019-2024 (WOZ value per buurt)", "Statistics Netherlands (CBS)",
     "https://opendata.cbs.nl/ODataApi/OData/{84583NED,84799NED,85039NED,85318NED,85618NED,85984NED}/TypedDataSet",
     "importer/cbs_woz.py (CBS_WOZ_<year> entries) -> housing.WOZValue",
     "Mean WOZ value of the dwellings (x 1 000 EUR) and the dwelling stock; "
     "no value below 20 dwellings. Column keys differ per table year."),
    ("CBS Kerncijfers wijken en buurten 2019-2024 (household income per buurt)", "Statistics Netherlands (CBS)",
     "https://opendata.cbs.nl/ODataApi/OData/{84583NED,84799NED,85039NED,85318NED,85618NED,85984NED}/TypedDataSet",
     "importer/cbs_income.py (CBS_Income_<year> entries) -> housing.HousingAffordability.medianIncome",
     "Mean standardised disposable household income (x 1 000 EUR) and the shares of households in the national 40 % lowest and 20 % highest "
     "income; CBS has no median household income per buurt, and withholds small buurten. Column keys differ per table year."),
    ("CBS StatLine 83739NED: Welvaart van huishoudens; kerncijfers (income by 10 % group)", "Statistics Netherlands (CBS)",
     "https://opendata.cbs.nl/ODataApi/OData/83739NED/TypedDataSet",
     "importer/cbs_income_classes.py (CBS_Income_Classes) -> housing.IncomeClassMean; housing/calculations/households.py",
     "National mean standardised disposable income of each decile of the households, yearly: the class means that spread a neighborhood's households around its mean. "
     "The CBS equivalence factors of the household stress are from CBS, Materiele welvaart in Nederland 2020, annex A (table A.1), "
     "https://longreads.cbs.nl/materiele-welvaart-in-nederland-2020/bijlagen."),
    ("CBS StatLine 85950NED: Woonlasten, woonquote (owner or tenant, household and dwelling characteristics, municipality)", "Statistics Netherlands (CBS)",
     "https://opendata.cbs.nl/ODataApi/OData/85950NED/TypedDataSet",
     "importer/cbs_woonlasten.py (CBS_Housing_Costs) -> housing.RentLevel, housing.TenureIncome; housing/calculations/tenure.py",
     "Mean monthly housing cost of tenants of corporations and of other landlords per municipality, 2015-2024; the rent is the total cost minus the ancillary cost (whole stock, not asking rents). "
     "CBS publishes no rent level below the municipality, so it is the rent of every rented dwelling there."),
    ("Pararius rent report: asking rent per m2, large cities (Flourish chart 30423398)", "Pararius",
     "https://flo.uri.sh/visualisation/30423398/embed",
     "importer/pararius_rent.py (PARARIUS_RENT) -> housing.MarketRent; housing/calculations/tenure.py",
     "Quarterly asking rent per m2 per month of 37 cities and the national mean, from Q1 2021. Commercial figures "
     "published by Pararius: keep the source label; the chart is read from the public embed page."),
    ("CBS StatLine 85773ENG: existing own homes, price indices 2020=100", "Statistics Netherlands (CBS)",
     "https://opendata.cbs.nl/ODataApi/OData/85773ENG/TypedDataSet",
     "importer/cbs_hpi.py (CBS_HPI) -> housing.HousePriceIndex",
     "National annual price index of the selling prices, homes sold and average purchase price."),
    ("CBS StatLine 85592NED: Gemiddelde energietarieven voor consumenten", "Statistics Netherlands (CBS)",
     "https://opendata.cbs.nl/ODataApi/OData/85592NED/TypedDataSet",
     "importer/cbs_energy_tariffs.py (CBS_Energy_Tariffs) -> Energy.EnergyTariff; Energy/calculations/chain.py::household_energy_cost",
     "National mean consumer gas and electricity tariffs per year incl. VAT: transport and fixed charges, contract price, energy tax (+ ODE), tax reduction."),
    ("CBS StatLine 83131NED: Consumentenprijzen; prijsindex 2015=100", "Statistics Netherlands (CBS)",
     "https://opendata.cbs.nl/ODataApi/OData/83131NED/TypedDataSet",
     "importer/cbs_cpi.py (CBS_CPI) -> Energy.ConsumerPriceIndex; Energy/calculations/prices.py",
     "National annual consumer price index (all households, 2015 = 100); inflates the energy and water tariffs to other years. "
     "Years after the last published one continue at 2 % a year (ECB medium-term target)."),
    ("DNB MFI interest rate statistics (household deposits and loans, month)", "De Nederlandsche Bank",
     "https://www.dnb.nl/en/statistics/ (downloaded JSON export, table 5_2_7_1_BVR)",
     "importer/dnb_mortgage.py (DNB_MORTGAGE_RATE) -> housing.MortgageRate",
     "Monthly interest rates on loans for house purchase, new business and outstanding, by maturity and rate fixation."),
    ("Overpass API (OpenStreetMap)", "OpenStreetMap contributors (ODbL)",
     "https://overpass-api.de/api/interpreter (`OVERPASS_URL`, mirrors in `OVERPASS_MIRRORS`)",
     "importer (osm_* entries)", "Parks, water bodies, amenities, trees."),
    ("BIJ12 Informatiekaart Natuur", "BIJ12 (joint provinces)",
     "https://ogc-geoservices.bij12.nl/geoserver/IMNa_IKN/wfs (`IMNa_IKN:natuur_netwerk_nederland`)",
     "importer (bij12_nnn) -> builtup/calculations/site.py",
     "Natuurnetwerk Nederland; the neighbourhood generator keeps buildings out of it."),
    ("Natura 2000 areas", "RVO via PDOK", "https://service.pdok.nl/rvo/natura2000/wfs/v1_0",
     "importer (pdok_natura2000) -> builtup/calculations/site.py", "Cut out of the generator's buildable area."),
    ("Basemap tiles", "Mapbox", "Mapbox GL JS styles (`MAPBOX_ACCESS_TOKEN`)", "mainMap (map rendering)",
     "Display only; no data is stored."),
]

# Regulations, standards and literature cited by checks and equations: (key, citation, used by)
REFERENCES = [
    ("Rent follows the dwelling's value (assumption)", "Besluit huurprijzen woonruimte / Woningwaarderingsstelsel (WWS) 2024: the WOZ value "
     "counts for at most about a third of the rent points of a regulated dwelling. Used as the elasticity 0.33 of a corporation rent to the "
     "dwelling's modelled price (private rents 1.0). An ASSUMPTION, not a measured value-to-rent link: points turn into rent in steps and "
     "rents are capped; report results with other values.",
     "housing/calculations/chain.py::WWS_WOZ_SHARE, RENT_VALUE_ELASTICITY (tenure draw, Rentals.save())"),
    ("Energy poverty threshold", "Boardman, B. (1991), Fuel Poverty: From Cold Homes to Affordable Warmth, London: "
     "Belhaven Press: a household spending 10 % or more of its income on energy is in fuel poverty.",
     "Energy/calculations/chain.py::ENERGY_POVERTY_QUOTE_PCT (Population panel)"),
    ("Dependency ratio", "United Nations / Eurostat definition: residents aged 0-14 and 65+ per 100 residents aged 15-64.",
     "administrative/calculations/demographics.py::dependency_ratios (Population panel)"),
    ("Walk Score methodology", "Walk Score (2011), Walk Score Methodology: a walkability score from the distance to "
     "amenity categories, full value close by and a smooth decay to a cut-off, with diminishing weight on further "
     "amenities of one category.",
     "builtup/calculations/chain.py::distance_decay, accessibility_score (builtup.Accessibility)"),
    ("15-minute city catchments", "Moreno, C., Allam, Z., Chabaud, D., Gall, C. & Pratlong, F. (2021), Introducing the "
     "'15-Minute City': Sustainability, resilience and place identity in future post-pandemic cities, *Smart Cities* "
     "4(1), 93-111: daily needs within a 15 minute walk or bike ride. The walking and cycling catchments are v1 "
     "choices anchored on it, not estimates.",
     "builtup/calculations/chain.py::FULL_VALUE_M, CUTOFF_M, CATEGORIES (builtup.Accessibility)"),
    ("Vitens small business", "Vitens N.V., reports and calculations of the drinking-water company: "
     "small-business (kleinzakelijk) demand on top of household use, total demand = 1.2 x residential demand.",
     "watersupply/calculations/chain.py::SMALL_BUSINESS_DEMAND_FACTOR, demand_m3_d (TotalWaterDemand, "
     "ScenarioWaterSecurity, water dashboard)"),
    ("IWA UARL", "Lambert, A., Brown, T. G., Takizawa, M. & Weimer, D. (1999), A review of performance indicators "
     "for real losses from water supply systems, *J. Water Supply: Research and Technology-AQUA* 48(6), 227-237: "
     "UARL [L/day] = (18 Lm + 0.8 Nc + 25 Lp) x P, ILI = CARL / UARL (IWA Water Loss Task Force).",
     "watersupply/calculations/chain.py::uarl_m3_d, ili (LeakageIndex, water dashboard NRW card)"),
    ("UARL range", "Lambert, A. & McKenzie, R. (2002), Practical experience in using the Infrastructure Leakage Index, "
     "IWA Conference 'Leakage Management - A Practical Approach', Lemesos: the UARL equation holds for "
     ">= 3000 connections, >= 20 connections/km of mains and >= 25 m pressure.",
     "watersupply/calculations/chain.py::uarl_reliable"),
    ("KNMI'23", "KNMI (2023), *KNMI'23 climate scenarios for the Netherlands*, KNMI Publication 23-03, "
     "Table 1 (country averages, change relative to 1991-2020; Ld/Ln/Hd/Hn, 2050 and 2100). "
     "https://www.knmi.nl/klimaatscenarios — the Klimaateffectatlas viewer shows the current climate, 2050 high and 2100 high.",
     "weather/calculations/climate.py (Scenarios panel; heat and water what-ifs)"),
    ("KNMI'23 stations", "KNMI (2023), *KNMI'23 climate scenarios, key figures per station*, table Temperatuur "
     "(warmest day of the year, days with Tx >= 30 and >= 35 °C, tropical nights; De Bilt, Den Helder, Groningen, "
     "Maastricht, Vlissingen; change relative to 1991-2020). https://klimaatscenarios-data.knmi.nl, retrieved 2026-11-14.",
     "weather/calculations/climate.py (heat-wave day of the Scenarios panel)"),
    ("Bbl", "Besluit bouwwerken leefomgeving (Bbl), in force since 1 January 2024; art. 4.163 lid 2 "
     "(≥ 55 % of a dwelling's usable area is verblijfsgebied), §4.3.10 daylight. https://wetten.overheid.nl",
     "builtup/calculations/regulations.py"),
    ("IPLO vrije indeelbaarheid", "Informatiepunt Leefomgeving, *Vrije indeelbaarheid: regels bij nieuwbouw*. "
     "https://iplo.nl/regelgeving/regels-voor-activiteiten/technische-bouwactiviteit/nieuwbouw/rijksregels/vrije-indeelbaarheid/",
     "builtup/calculations/regulations.py"),
    ("IPLO infoblad woning", "Informatiepunt Leefomgeving (2026), *Besluit bouwwerken leefomgeving en woning* "
     "(infoblad, February 2026): minimum 18 m² verblijfsgebied per dwelling. "
     "https://iplo.nl/publish/pages/228127/infoblad-besluit-bouwwerken-leefomgeving-en-woning_200223-februari-2026.pdf",
     "builtup/calculations/regulations.py; housing/calculations/chain.py::MIN_DWELLING_AREA_SQM (usable homes of the housing supply)"),
    ("IPLO daglicht", "Informatiepunt Leefomgeving, *Daglichttoetreding: regels bij nieuwbouw* (NEN 2057). "
     "https://iplo.nl/regelgeving/regels-voor-activiteiten/technische-bouwactiviteit/nieuwbouw/rijksregels/daglichttoetreding/",
     "builtup/calculations/regulations.py"),
    ("IPLO brandcompartiment", "Informatiepunt Leefomgeving, *Brandcompartiment: regels bij nieuwbouw* (fire spread, NEN 6068). "
     "https://iplo.nl/regelgeving/regels-voor-activiteiten/technische-bouwactiviteit/nieuwbouw/rijksregels/brandcompartiment/",
     "builtup/calculations/regulations.py"),
    ("NEN 2580", "NEN 2580:2007, *Oppervlakten en inhouden van gebouwen*: usable area (GO) ≈ 0.8 × gross floor area "
     "(BVO), a typical ratio.", "builtup/calculations/regulations.py"),
    ("NEN 6068", "NEN 6068, *Bepaling van de weerstand tegen branddoorslag en brandoverslag tussen ruimten*: "
     "5 m between facades without fire-resistant walls.", "builtup/calculations/regulations.py"),
    ("Vanegas et al. 2012", "Vanegas, C.A., Kelly, T., Weber, B., Halatsch, J., Aliaga, D.G., Müller, P. (2012). "
     "Procedural generation of parcels in urban modeling. *Computer Graphics Forum* 31(2), 681–690.",
     "builtup/calculations/generative.py"),
    ("Parish & Müller 2001", "Parish, Y.I.H., Müller, P. (2001). Procedural modeling of cities. *SIGGRAPH 2001*, 301–308.",
     "builtup/calculations/generative.py (street patterns)"),
    ("Berghauser Pont & Haupt 2010", "Berghauser Pont, M., Haupt, P. (2010). *Spacematrix: Space, Density and Urban Form*. "
     "NAi Publishers.", "builtup/calculations/chain.py::layout_metrics (FSI, GSI)"),
    ("Natura 2000 / NNN law", "Omgevingswet and Besluit activiteiten leefomgeving (Natura 2000, formerly Wet "
     "natuurbescherming); provincial omgevingsverordening (Natuurnetwerk Nederland).",
     "builtup/calculations/site.py"),
    ("HILUCS", "INSPIRE Hierarchical INSPIRE Land Use Classification System. "
     "http://inspire.ec.europa.eu/codelist/HILUCSValue", "physicalEnv/hilucs.py, builtup/calculations/site.py"),
    ("CORINE", "European Environment Agency, *CORINE Land Cover nomenclature*. https://land.copernicus.eu/",
     "physicalEnv/calculations/landcover.py"),
    ("Rosen 1974", "Rosen, S. (1974). Hedonic prices and implicit markets: product differentiation in pure "
     "competition. *Journal of Political Economy* 82(1), 34-55.",
     "housing/calculations/price_model.py (hedonic fit of ln WOZ per m2 on accessibility), chain.py::modelled_price_per_sqm"),
    ("Anselin 1988", "Anselin, L. (1988). *Spatial Econometrics: Methods and Models*. Kluwer, Dordrecht "
     "(spatial error model); PySAL libpysal, esda and spreg (Rey & Anselin 2007, *The Review of Regional Studies* 37(1), 5-27).",
     "housing/calculations/price_model.py (Moran's I of the residuals, spatial error model)"),
    ("Moran 1950", "Moran, P.A.P. (1950). Notes on continuous stochastic phenomena. *Biometrika* 37(1/2), 17-23.",
     "housing/calculations/price_model.py::morans (queen contiguity, permutation p-value)"),
    ("Roberts et al. 2017", "Roberts, D.R. et al. (2017). Cross-validation strategies for data with temporal, spatial, "
     "hierarchical, or phylogenetic structure. *Ecography* 40(8), 913-929.",
     "housing/calculations/price_model.py::_cv_r2 (blocked cross-validation of the functional form)"),
    ("Oke et al. 2017", "Oke, T.R., Mills, G., Christen, A., Voogt, J.A. (2017). *Urban Climates*. Cambridge University Press "
     "(Table 5.1 albedo).", "physicalEnv.SurfaceMaterialProperties"),
    ("Bonafoni & Sekertekin 2020", "Bonafoni, S., Sekertekin, A. (2020). Albedo retrieval from Sentinel-2 by new "
     "narrow-to-broadband conversion coefficients. *IEEE GRSL* 17(9), 1618–1622.", "physicalEnv/calculations/albedo.py"),
    ("Ermida et al. 2020", "Ermida, S.L., Soares, P., Mantas, V., Göttsche, F.-M., Trigo, I.F. (2020). Google Earth Engine "
     "open-source code for land surface temperature estimation from the Landsat series. *Remote Sensing* 12(9), 1471. "
     "https://doi.org/10.3390/rs12091471", "urban_heat/lst/"),
    ("Koopmans et al. 2020", "Koopmans, S., Heusinkveld, B.G., Steeneveld, G.J. (2020). A standardized Physical Equivalent "
     "Temperature urban heat map at 1-m spatial resolution to facilitate climate stress tests in the Netherlands. "
     "*Building and Environment* 181, 106984.", "urban_heat/solweig/pipeline.py::urban_pet"),
    ("ASHRAE 55-2020", "ASHRAE (2020). *ANSI/ASHRAE Standard 55-2020: Thermal Environmental Conditions for Human "
     "Occupancy* (Table 5.2.1.2 metabolic rates, Table 5.2.2.2B garment insulation, Icl = sum of Iclu).",
     "urban_heat/calculations/person.py (Thermal Comfort tool's person pill, PET)"),
    ("ISO 7730:2005", "ISO 7730:2005, *Ergonomics of the thermal environment*, Annex C Table C.2 (insulation of "
     "outdoor garments).", "urban_heat/calculations/person.py::GARMENTS"),
    ("ISO 8996:2021", "ISO 8996:2021, *Ergonomics of the thermal environment: Determination of metabolic rate*.",
     "urban_heat/calculations/person.py::ACTIVITIES"),
    ("Höppe 1999", "Höppe, P. (1999). The physiological equivalent temperature: a universal index for the "
     "biometeorological assessment of the thermal environment. *Int. J. Biometeorology* 43, 71-75 (reference person).",
     "urban_heat/calculations/person.py::STANDARD_PERSON"),
    ("DuBois & DuBois 1916", "DuBois, D., DuBois, E.F. (1916). A formula to estimate the approximate surface area if "
     "height and weight be known. *Archives of Internal Medicine* 17, 863-871.",
     "urban_heat/calculations/person.py::body_surface_area"),
    ("NEH 630", "USDA NRCS, *National Engineering Handbook* Part 630 Hydrology (SCS curve number, hydrologic soil groups).",
     "physicalEnv/calculations/soil.py"),
    ("Eurostat housing cost overburden", "Eurostat, EU-SILC *housing cost overburden rate*: share of the population in "
     "households spending 40 % or more of disposable income on housing; with the common 30 % affordability rule of thumb "
     "it sets the moderate/high bands of the affordability stress level. The SES weight (10 % of the burden per SD of the "
     "CBS socio-economic status score) is a modelling assumption, not a cited coefficient.",
     "housing/calculations/chain.py::BURDEN_MODERATE, BURDEN_HIGH, SES_WEIGHT"),
    ("Demographia Median Multiple", "Cox, W. (2025). Demographia, *International Housing Affordability*, 2025 Edition: the Median "
     "Multiple (median house price / median household income) and its categories affordable <= 3.0, moderately "
     "unaffordable 3.1-4.0, seriously unaffordable 4.1-5.0, severely unaffordable 5.1-8.9, impossibly unaffordable "
     ">= 9.0.",
     "housing/calculations/chain.py::price_to_income, PTI_BANDS"),
    ("Eurostat DEGURBA 2021", "Eurostat (2021). *Applying the Degree of Urbanisation: a methodological manual*.",
     "builtup/calculations/degurba.py"),
    ("Vewin Kerngegevens drinkwater 2025", "Vewin (2025). *Kerngegevens drinkwater 2025* (Key figures drinking water, "
     "reference year 2024, provisional where marked), https://www.vewin.nl/wp-content/uploads/2025/09/"
     "25274-VEW-Kerngegevens-drinkwater-2025-A6-EN-web.pdf: sector totals of the ten Dutch drinking water companies, 2024: "
     "network 121 565 km, 8 691 000 connections, production 1 160 Mm3, sales 1 094 Mm3, non-revenue water 75 Mm3 "
     "(provisional), turnover EUR 1 821 M, investments EUR 899 M, company cost EUR 1.65/m3 of a total price of "
     "EUR 2.17/m3 (the rest: groundwater levies, Tap Water Tax and VAT). Vewin publishes no split of the cost by "
     "process (production, distribution, connection, sales).",
     "watersupply/calculations/chain.py::NL_MAINS_KM, NL_CONNECTIONS (national comparison), VITENS_MAINS_KM, VITENS_CONNECTIONS"),
    ("Vitens Jaarverslag 2024", "Vitens (2025). *Jaarverslag 2024* (Annual report 2024), https://publicaties.vitens.nl/: "
     "2 786 thousand customers, network of 48 000 km, drinking water turnover EUR 487.8 M, net investments EUR 286 M of which "
     "EUR 136 M in mains and service connections, 368.4 Mm3 put into the network and 343.4 Mm3 delivered to customers, "
     "non-revenue water (NIRG) 6.8 % (2023: 6.8 %, 2022: 7.4 %). Depreciation lives: transport and mains 50 years, "
     "service connections 33 1/3 years. Vitens publishes no split of its cost by process either.",
     "watersupply/calculations/chain.py::NON_REVENUE_SHARE, MAINS_M_PER_CONNECTION"),
    ("ACM advice drinking water tariffs 2026", "ACM (2026). *Advies drinkwatertarieven 2026* (ACM/UIT/684132), "
     "https://www.acm.nl/system/files/documents/adviies-drinkwatertarieven-2026.pdf: under Drinkwaterbesluit art. 10(3) "
     "each company derives its tariffs from its costs (operating costs, depreciation, capital costs, taxes) in two steps: "
     "(1) the total cost over five main processes (variable water, production, distribution, connection, sales), "
     "(2) these over the tariff carriers water (variable) and capacity (the fixed charge, vastrecht). Maximum allowed "
     "capital cost (WACC) 4.32 % of the asset value in 2026 (2.95 % in 2024). The shares per process are in the "
     "companies' cost price models (kostprijsmodel, submitted to the ACM) and are not published in the advice. "
     "CrossTwin's distribution share is therefore a residual calibrated to the published tariff, not an independently "
     "sourced figure; checking it needs a company's cost price model.",
     "watersupply/calculations/chain.py::retail_tariff_breakdown (structure), docs/functions_and_equations.tex"),
    ("Published drinking water tariff 2026-2027", "Vitens, consumer tariffs (https://www.vitens.nl/tarieven-consumenten): "
     "*Vitens tarieven 2026 consument* (document 050004-31) and *Vitens tarieven 2027 consument, zonder BoL* "
     "(document 050004-32), as copied by the project owner "
     "(standard connection up to 2.5 m3/h, incl. 9 % VAT): 2026 drinking water EUR 1.34/m3, capacity charge "
     "EUR 56.68/yr, Tap Water Tax (BoL) EUR 0.477/m3 over the first 50 000 m3 per WOZ object, subscription without a "
     "central meter EUR 204.16/yr (excl. BoL); 2027 EUR 1.38/m3, EUR 58.53/yr, EUR 210.81/yr, BoL not yet known. "
     "Tariffs of Vitens only: other companies differ (Vewin 2025 lists the 2025 rates per company).",
     "watersupply/calculations/chain.py::PUBLISHED_WATER_TARIFF"),
]
