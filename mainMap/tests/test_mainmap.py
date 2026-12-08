import json
import re

from django.conf import settings
from django.contrib.gis.geos import MultiPolygon, Point
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from administrative.admin_units import city_of
from builtup.models import Building
from mainMap.views import _field_label, _humanize_field_name
from watersupply.tests.factories import make_city, make_district, make_neighborhood, make_polygon, make_province

URL = 'map:dashboard_summary'


def _lonlat_of_rd(x, y):
    """WGS84 (lng, lat) of an EPSG:28992 point, as the map center is reported."""
    point = Point(x, y, srid=settings.COORDINATE_SYSTEM)
    point.transform(4326)
    return point.x, point.y


class DashboardSummaryTests(TestCase):
    def setUp(self):
        self.province = make_province()
        self.city = make_city(province=self.province, cityName="Testville")
        self.neighborhood = make_neighborhood(city=self.city, currentPopulation=1200)
        self.city.refresh_from_db()  # population cascade: neighborhood -> district -> city
        self.lng, self.lat = _lonlat_of_rd(257000.0, 470000.0)  # inside every factory polygon

    def get(self, **params):
        return self.client.get(reverse(URL), params)

    def test_selected_unit_population_is_shown(self):
        response = self.get(level='neighborhood', location='Test Neighborhood')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '1,200')
        self.assertContains(response, 'Test Neighborhood')
        self.assertNotContains(response, 'no unit selected')
        self.assertContains(response, 'Population</strong> in the bottom bar')   # points to the dock
        self.assertNotContains(response, '<svg')                                 # the graph moved to the dock

    def test_without_selection_the_city_at_the_map_center_is_shown(self):
        response = self.get(lng=self.lng, lat=self.lat)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Testville')
        self.assertContains(response, '1,200')  # city population = sum of its districts
        self.assertContains(response, 'no unit selected')

    def test_unknown_selection_falls_back_to_the_city(self):
        # The map starts with a placeholder selection ('province', 'Demo')
        response = self.get(level='province', location='Demo', lng=self.lng, lat=self.lat)
        self.assertContains(response, 'Testville')
        self.assertContains(response, 'no unit selected')

    def test_nothing_to_show_is_still_a_valid_partial(self):
        response = self.get()
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Select an administrative unit')

    def test_point_outside_every_unit(self):
        response = self.get(lng=0.0, lat=0.0)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Select an administrative unit')


class CityOfTests(TestCase):
    def test_city_of_each_level(self):
        province = make_province()
        city = make_city(province=province)
        district = make_district(city=city)
        neighborhood = make_neighborhood(city=city, district=district)
        self.assertEqual(city_of(city), city)
        self.assertEqual(city_of(district), city)
        self.assertEqual(city_of(neighborhood), city)
        self.assertIsNone(city_of(province))  # a province spans many cities


class PopulationDockTests(TestCase):
    """The bottom dock: values, Curves-style graph with the 67% interval, what-if controls."""

    def setUp(self):
        from administrative.models import PopulationProjection
        self.city = make_city(cityName="Testville", currentPopulation=10000)
        for year, median in ((2025, 10500), (2030, 12000), (2035, 12500)):
            for scenario, factor in (('prognose', 1.0), ('low', 0.95), ('high', 1.05)):
                PopulationProjection.objects.create(
                    city=self.city, year=year, scenario=scenario, population=round(median * factor))

    def get(self, **params):
        params.setdefault('level', 'city')
        params.setdefault('location', 'Testville')
        return self.client.get(reverse('map:population_panel'), params)

    def test_values_today_projected_change_and_interval(self):
        response = self.get(year=2030)
        self.assertContains(response, 'id="pop-value-today">10,000<')
        self.assertContains(response, 'Projected 2030')
        self.assertContains(response, 'id="pop-value-projected">12,000<')
        self.assertContains(response, '+2,000')
        self.assertContains(response, '(+20.0%)')
        self.assertContains(response, '67% interval: 11,400 – 12,600')

    def test_graph_has_curve_band_interval_edges_handles_and_grid(self):
        response = self.get(year=2030)
        self.assertContains(response, '<svg class="pop-graph"')
        for css in ('class="pop-band"', 'class="pop-curve"', 'class="pop-baseline"',
                    'class="pop-marker-line"', 'class="pop-handle', 'class="pop-grid"'):
            self.assertContains(response, css)
        self.assertContains(response, 'today 10k')            # reference line for the current population
        self.assertContains(response, 'data-points="[{')      # per-year values for the hover read-out
        self.assertEqual(response.content.decode().count('class="pop-edge"'), 2)   # lower + upper bound

    def test_the_selected_year_handle_is_highlighted(self):
        self.assertContains(self.get(year=2030), 'pop-handle pop-handle-active')
        self.assertNotContains(self.get(year=2031), 'pop-handle pop-handle-active')

    def test_variant_changes_the_projected_value(self):
        self.assertContains(self.get(year=2030, pop_scenario='low'), 'id="pop-value-projected">11,400<')
        self.assertContains(self.get(year=2030, pop_scenario='high'), 'id="pop-value-projected">12,600<')
        self.assertContains(self.get(year=2030, pop_scenario='low'), 'Lower bound')

    def test_growth_adjustment_moves_the_value_but_not_the_interval(self):
        response = self.get(year=2030, pop_growth='2')
        factor = 1.02 ** 5
        self.assertContains(response, f'id="pop-value-projected">{round(12000 * factor):,}<')
        # The 67% interval reflects the original CBS prediction, unaffected by the what-if slider.
        self.assertContains(response, '67% interval: 11,400 – 12,600')

    def test_year_beyond_the_data_is_labelled_trend_extrapolation(self):
        # Same value the indicator panels use (population.extrapolate), never shown as a CBS forecast.
        response = self.get(year=2040)
        self.assertContains(response, 'id="pop-value-projected"')
        self.assertContains(response, 'trend extrapolation')
        self.assertNotContains(response, '67% interval:')
        self.assertContains(response, '<svg class="pop-graph"')
        # the dashed trend reaches the year, with its marker
        self.assertContains(response, 'pop-curve-trend')
        self.assertContains(response, 'pop-marker-line')

    def test_controls_are_in_the_dock_and_reflect_the_current_choice(self):
        response = self.get(pop_scenario='low', pop_growth='1.5')
        self.assertContains(response, 'class="pop-controls"')
        self.assertContains(response, '<option value="low" selected>')
        self.assertContains(response, 'value="1.5"')
        self.assertContains(response, 'resetPopulationControls')

    def test_no_projections_still_shows_todays_value_and_explains_the_import(self):
        from administrative.models import PopulationProjection
        PopulationProjection.objects.all().delete()
        response = self.get(year=2030)
        self.assertContains(response, 'id="pop-value-today">10,000<')
        self.assertContains(response, 'No projection for this area yet')
        self.assertNotContains(response, '<svg class="pop-graph"')

    def test_neighborhood_grows_by_the_citys_percentage_not_its_local_share(self):
        neighborhood = make_neighborhood(city=self.city, currentPopulation=2500, id="nb-1")
        self.city.refresh_from_db()   # cascade: 2500 is now the whole *locally imported* city
        response = self.get(level='neighborhood', location=neighborhood.neighborhoodName, year=2030)
        # The neighborhood's own 2500 scaled by CBS's real city growth (2025's
        # 10500 -> 2030's 12000, +14.3%), not the city's raw forecast number --
        # city.currentPopulation only reflects whichever units are imported so
        # far and must never be used as the growth baseline.
        self.assertContains(response, 'id="pop-value-projected">2,857<')

    def test_without_a_unit_the_dock_asks_for_a_selection(self):
        response = self.client.get(reverse('map:population_panel'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Select an administrative unit')

    def test_city_at_the_map_center_is_used_when_nothing_is_selected(self):
        lng, lat = _lonlat_of_rd(257000.0, 470000.0)
        response = self.client.get(reverse('map:population_panel'), {'lng': lng, 'lat': lat, 'year': 2030})
        self.assertContains(response, 'Testville')
        self.assertContains(response, 'city at the map centre')


# ── Map GeoJSON endpoint (docs/PERFORMANCE.md §1) ─────────────────────────────

def _geojson_url(app_label, model_name):
    return reverse('map:model_geojson', args=[app_label, model_name])


def _bbox_around_rd(x, y, half_size_m=600.0):
    west, south = _lonlat_of_rd(x - half_size_m, y - half_size_m)
    east, north = _lonlat_of_rd(x + half_size_m, y + half_size_m)
    return f"{west},{south},{east},{north}"


def _coordinate_count(feature_collection):
    return len(re.findall(r'-?\d+\.\d+', json.dumps([f['geometry'] for f in feature_collection['features']])))


class ModelGeoJsonTests(TestCase):
    def setUp(self):
        from core.cache import get_cache
        get_cache('geojson').clear()
        self.province = make_province(ProvinceName="Overijssel")
        self.enschede = make_city(province=self.province, cityName="Enschede", geom=make_polygon(257000.0, 470000.0))
        self.zwolle = make_city(province=self.province, cityName="Zwolle", geom=make_polygon(203000.0, 502000.0))

    def get(self, app_label='administrative', model_name='City', **params):
        return self.client.get(_geojson_url(app_label, model_name), params)

    def test_whole_layer_in_a_single_query_with_fk_names(self):
        with self.assertNumQueries(1):   # the FK name comes from a JOIN, not a query per row
            response = self.get()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/json')
        data = response.json()
        self.assertEqual(data['type'], 'FeatureCollection')
        self.assertEqual(sorted(f['properties']['cityName'] for f in data['features']), ['Enschede', 'Zwolle'])
        self.assertEqual({f['properties']['province'] for f in data['features']}, {'Overijssel'})
        lng, lat = data['features'][0]['geometry']['coordinates'][0][0][0]
        self.assertTrue(3 < lng < 8 and 50 < lat < 54, (lng, lat))   # WGS84, not RD metres

    def test_coordinates_have_at_most_six_decimals(self):
        decimals = re.findall(r'\.(\d+)', json.dumps([f['geometry'] for f in self.get().json()['features']]))
        self.assertTrue(decimals)
        self.assertLessEqual(max(len(d) for d in decimals), 6)

    def test_bbox_returns_only_the_features_in_view(self):
        data = self.get(bbox=_bbox_around_rd(257000.0, 470000.0)).json()
        self.assertEqual([f['properties']['cityName'] for f in data['features']], ['Enschede'])

    def test_malformed_bbox_is_rejected(self):
        for bbox in ('1,2,3', 'a,b,c,d', '7,53,6,52'):   # too short, not numbers, min > max
            with self.subTest(bbox=bbox):
                self.assertEqual(self.get(bbox=bbox).status_code, 400)

    def test_low_zoom_simplifies_detailed_geometry(self):
        from nature.models import Forests
        round_forest = Point(257000.0, 470000.0, srid=settings.COORDINATE_SYSTEM).buffer(400, quadsegs=64)
        Forests.objects.create(name="Round wood", geom=MultiPolygon(round_forest, srid=round_forest.srid))

        full = self.get('nature', 'Forests').json()
        simplified = self.get('nature', 'Forests', zoom=9).json()
        self.assertEqual(len(simplified['features']), 1)
        self.assertLess(_coordinate_count(simplified), _coordinate_count(full) / 4)
        # from zoom 14 on nothing is simplified
        self.assertEqual(_coordinate_count(self.get('nature', 'Forests', zoom=15).json()), _coordinate_count(full))

    def test_repeated_request_is_served_from_the_cache(self):
        self.assertEqual(self.get()['X-Cache'], 'MISS')
        with self.assertNumQueries(0):
            response = self.get()
        self.assertEqual(response['X-Cache'], 'HIT')
        self.assertEqual(len(response.json()['features']), 2)

    def test_saving_a_row_invalidates_the_cached_layer(self):
        self.get()
        make_city(province=self.province, cityName="Deventer", geom=make_polygon(208000.0, 474000.0))
        response = self.get()
        self.assertEqual(response['X-Cache'], 'MISS')
        self.assertEqual(len(response.json()['features']), 3)

    def test_population_cascade_invalidates_the_parent_layer(self):
        """The cascade writes District/City with update(), which fires no post_save."""
        district = make_district(city=self.enschede, currentPopulation=0)
        self.get('administrative', 'District')
        make_neighborhood(district=district, currentPopulation=1500)

        response = self.get('administrative', 'District')
        self.assertEqual(response['X-Cache'], 'MISS')
        self.assertEqual(response.json()['features'][0]['properties']['currentPopulation'], 1500)

    def test_soil_area_popup_carries_its_soil_type(self):
        """POPUP_RELATED_FIELDS: name, group and rates ride on the soil_type JOIN."""
        from physicalEnv.models import SoilArea, SoilType
        from mainMap.views import _field_metadata
        soil = SoilType.objects.create(code="Hn21", name="Veldpodzolgronden; leemarm en zwak lemig fijn zand")
        SoilArea.objects.create(mapAreaID="soilarea.1", soil_type=soil, geom=make_polygon(257000.0, 470000.0))

        with self.assertNumQueries(1):
            props = self.get('physicalEnv', 'SoilArea').json()['features'][0]['properties']
        self.assertEqual(props['soil_type'], "Hn21")
        self.assertEqual(props['soil_type__name'], soil.name)
        self.assertEqual(props['soil_type__soilGroup'], soil.soilGroup)
        self.assertEqual(props['soil_type__infiltrationMin_mm_h'], soil.infiltrationMin_mm_h)
        self.assertEqual(props['soil_type__infiltrationMax_mm_h'], soil.infiltrationMax_mm_h)

        meta = _field_metadata(SoilArea)
        self.assertEqual(meta['soil_type__infiltrationMin_mm_h']['label'], 'Infiltration rate min')
        self.assertEqual(meta['soil_type__infiltrationMin_mm_h']['unit'], 'mm/h')

    def test_neighborhood_profile_fields_stay_out_of_the_popup(self):
        """POPUP_HIDDEN_FIELDS: the CBS profile is flagged popup=False; the summary fields are not."""
        from administrative.models import Neighborhood
        from mainMap.views import _field_metadata
        meta = _field_metadata(Neighborhood)
        for name in ('age0_15_pct', 'gasUse_m3', 'socialAssistance', 'energyDataSource'):
            self.assertIs(meta[name].get('popup'), False, name)
        for name in ('neighborhoodName', 'currentPopulation', 'households'):
            self.assertNotIn('popup', meta[name], name)

    def test_soil_map_is_coloured_by_legend_unit(self):
        """Fill colour = BRO legend colour of SoilType.unitCode, legend = units present."""
        from physicalEnv.models import SoilArea, SoilType
        from mainMap.styles.soilStyles import SOIL_UNIT_COLORS, SOIL_UNKNOWN_COLOR, build_soil_style_and_legend
        peat = SoilType.objects.create(code="zVp", unitCode="zVp", unitName="Meerveengronden",
                                       name="Meerveengronden op zand met humuspodzol, beginnend ondieper dan 1.2 m")
        sand = SoilType.objects.create(code="kHn21", unitCode="Hn21", unitName="Veldpodzolgronden",
                                       name="Veldpodzolgronden; leemarm en zwak lemig fijn zand")
        SoilType.objects.create(code="Xx1", unitCode="Xx1", unitName="Not on the map", name="Unused")
        SoilArea.objects.create(mapAreaID="a", soil_type=peat, geom=make_polygon(257000.0, 470000.0))
        SoilArea.objects.create(mapAreaID="b", soil_type=sand, geom=make_polygon(258000.0, 470000.0))

        layers, legend = build_soil_style_and_legend()
        fill = layers[0]['paint']['fill-color']
        self.assertEqual(fill[:2], ['match', ['get', 'soil_type__unitCode']])
        pairs = dict(zip(fill[2:-1:2], fill[3:-1:2]))
        self.assertEqual(pairs, {'Hn21': SOIL_UNIT_COLORS['Hn21'], 'zVp': SOIL_UNIT_COLORS['zVp']})
        self.assertEqual(fill[-1], SOIL_UNKNOWN_COLOR)
        # legend order = BRO legend order (peat before podzol); unused types left out
        self.assertEqual([e['label'] for e in legend], ['zVp Meerveengronden', 'Hn21 Veldpodzolgronden'])

        props = self.get('physicalEnv', 'SoilArea').json()['features'][0]['properties']
        self.assertIn(props['soil_type__unitCode'], pairs)

    def test_unknown_layer_is_404(self):
        self.assertEqual(self.get('administrative', 'Nope').status_code, 404)


class LayerBoundsTests(TestCase):
    def test_bounds_are_wgs84_west_south_east_north(self):
        make_city(cityName="Enschede", geom=make_polygon(257000.0, 470000.0))
        response = self.client.get(reverse('map:layer_bounds', args=['administrative', 'City']))
        (west, south), (east, north) = response.json()['bounds']
        self.assertTrue(6.8 < west < east < 7.0, (west, east))
        self.assertTrue(52.1 < south < north < 52.3, (south, north))

    def test_empty_layer_has_no_bounds(self):
        response = self.client.get(reverse('map:layer_bounds', args=['nature', 'Forests']))
        self.assertIsNone(response.json()['bounds'])


class BuildingMaskTests(TestCase):
    """mainMap/views.py::building_mask: 50 m cells holding stored buildings, merged, in WGS84."""

    def setUp(self):
        from core.cache import get_cache
        get_cache('geojson').clear()

    def get(self):
        return self.client.get(reverse('map:building_mask'))

    @staticmethod
    def _mask_area_m2(data):
        from django.contrib.gis.geos import GEOSGeometry
        geom = GEOSGeometry(json.dumps(data['features'][0]['geometry']), srid=4326)
        geom.transform(settings.COORDINATE_SYSTEM)
        return geom.area

    def test_no_buildings_is_an_empty_collection(self):
        data = self.get().json()
        self.assertEqual(data, {'type': 'FeatureCollection', 'features': []})

    def test_cells_holding_buildings_are_merged(self):
        from mainMap.views import BUILDING_MASK_CELL_M as c
        # two small buildings inside one cell, one far away, one across a cell edge (2 cells)
        Building.objects.create(id=1, geom=make_polygon(257010, 470010, half_size_m=3))
        Building.objects.create(id=2, geom=make_polygon(257030, 470030, half_size_m=3))
        Building.objects.create(id=3, geom=make_polygon(258010, 470010, half_size_m=3))
        Building.objects.create(id=4, geom=make_polygon(259000, 470025, half_size_m=3))

        with self.assertNumQueries(1):
            data = self.get().json()
        self.assertEqual(len(data['features']), 1)
        self.assertEqual(data['features'][0]['geometry']['type'], 'MultiPolygon')
        self.assertAlmostEqual(self._mask_area_m2(data), 4 * c * c, delta=0.01 * c * c)

    def test_cached_until_a_building_changes(self):
        Building.objects.create(id=1, geom=make_polygon(257010, 470010, half_size_m=3))
        self.assertEqual(self.get()['X-Cache'], 'MISS')
        with self.assertNumQueries(0):
            self.assertEqual(self.get()['X-Cache'], 'HIT')

        Building.objects.create(id=2, geom=make_polygon(258010, 470010, half_size_m=3))
        response = self.get()
        self.assertEqual(response['X-Cache'], 'MISS')
        self.assertEqual(len(response.json()['features'][0]['geometry']['coordinates']), 2)


class QueryStatsMiddlewareTests(TestCase):
    """§0: every response reports its query count and DB time."""

    def test_headers_report_queries_and_db_time(self):
        middleware = ['core.middleware.QueryStatsMiddleware'] + [
            m for m in settings.MIDDLEWARE if m != 'core.middleware.QueryStatsMiddleware']
        make_city(cityName="Enschede")
        with override_settings(MIDDLEWARE=middleware):
            response = self.client.get(_geojson_url('administrative', 'City'))
        self.assertEqual(response['X-DB-Queries'], '1')
        self.assertRegex(response['Server-Timing'], r'^db;dur=[\d.]+;desc="1 queries", app;dur=[\d.]+$')


class LayerStyleTests(SimpleTestCase):
    """Style expressions read GeoJSON properties, which are model field names (_geojson_sql)."""

    @staticmethod
    def _gets(expr):
        if isinstance(expr, list):
            if len(expr) == 2 and expr[0] == 'get' and isinstance(expr[1], str):
                yield expr[1]
            for item in expr:
                yield from LayerStyleTests._gets(item)

    def test_every_style_property_is_a_field_of_its_model(self):
        from core.utils import VECTOR_REGISTRY
        from mainMap.styles.layerStyles import LAYER_STYLES
        for key, style in LAYER_STYLES.items():
            model = VECTOR_REGISTRY.get(key)
            if model is None:
                continue
            fields = {f.name for f in model._meta.get_fields()}
            for layer in style.get('layers', []):
                for name in self._gets(list(layer.get('paint', {}).values()) + list(layer.get('layout', {}).values())):
                    with self.subTest(layer=key, property=name):
                        self.assertIn(name, fields)

    def test_building_colour_and_height_follow_type_and_stored_height(self):
        from mainMap.styles.layerStyles import BUILDING_TYPE_COLORS, LAYER_STYLES
        paint = LAYER_STYLES['builtup.Building']['layers'][0]['paint']
        color = paint['fill-extrusion-color']
        self.assertEqual(color[:2], ['match', ['get', 'buildingType']])
        pairs = dict(zip(color[2:-1:2], color[3:-1:2]))
        self.assertEqual(pairs['residential'], BUILDING_TYPE_COLORS['residential'])
        self.assertEqual(pairs['mixed'], BUILDING_TYPE_COLORS['mixed'])
        self.assertEqual(color[-1], BUILDING_TYPE_COLORS['unknown'])
        self.assertIn('height_m', list(self._gets(paint['fill-extrusion-height'])))

    def test_trees_render_as_3d_models_scaled_by_height(self):
        from django.contrib.staticfiles import finders
        from nature.models import Tree
        from mainMap.styles.treeStyles import TREE_MODEL_MIN_ZOOM, TREE_MODEL_PATH, build_tree_style
        circle, model = build_tree_style()
        self.assertEqual(circle['type'], 'circle')  # first layer = popup click target
        self.assertEqual(model['type'], 'model')
        self.assertEqual(model['minzoom'], TREE_MODEL_MIN_ZOOM)
        self.assertTrue(model['layout']['model-id'].endswith(TREE_MODEL_PATH))
        self.assertIsNotNone(finders.find(TREE_MODEL_PATH))
        fields = {f.name for f in Tree._meta.get_fields()}
        for layer in (circle, model):
            for name in self._gets(list(layer['paint'].values())):
                self.assertIn(name, fields)
        self.assertIn('height_m', list(self._gets(model['paint']['model-scale'])))
        # The default height must replace a null before to-number, which maps null to 0.
        height = model['paint']['model-scale'][2]  # ['interpolate', ['linear'], input, ...]
        self.assertEqual(height[0], 'to-number')
        self.assertEqual(height[1][0], 'coalesce')


class RasterStyleTests(SimpleTestCase):
    """mainMap/styles/rasterStyles.py: style lookup and the data-driven value range."""

    def setUp(self):
        # Code defaults only: staff overrides are tested in test_settings.py (with a DB)
        from unittest import mock
        patcher = mock.patch('mainMap.styles.overrides.raster_override', return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)

    @staticmethod
    def _raster(values, nodata=-9999):
        from types import SimpleNamespace
        from django.contrib.gis.gdal import GDALRaster
        rows, cols = len(values), len(values[0])
        raster = GDALRaster({
            'driver': 'MEM', 'srid': 28992, 'width': cols, 'height': rows,
            'origin': [0, rows * 30], 'scale': [30, -30], 'datatype': 6,
            'bands': [{'data': [v for row in values for v in row], 'nodata_value': nodata}],
        })
        return SimpleNamespace(raster=raster, cog_path='/nowhere.tif', index=None)

    def test_model_styles_match_registry_keys_case_insensitively(self):
        from core.utils import RASTER_REGISTRY
        from mainMap.styles.rasterStyles import MODEL_STYLES, DEFAULT_STYLE, _lookup_style
        self.assertIn('urban_heat.LandSurfaceTemperature', RASTER_REGISTRY)
        style, _ = _lookup_style(self._raster([[1.0]]), 'urban_heat.LandSurfaceTemperature')
        self.assertEqual(style, MODEL_STYLES['urban_heat.landsurfacetemperature'])
        self.assertNotEqual(style, DEFAULT_STYLE)

    def test_lst_range_is_the_rasters_own_min_max_without_nodata(self):
        from unittest import mock
        from mainMap.styles.rasterStyles import resolve_raster_style
        lst = self._raster([[31.0, -9999.0], [36.874, 33.5]])
        with mock.patch('mainMap.styles.rasterStyles._cog_statistics') as titiler:
            style = resolve_raster_style(lst, 'urban_heat.LandSurfaceTemperature')
        titiler.assert_not_called()
        self.assertEqual(style['colormap'], 'inferno')
        self.assertEqual(style['rescale'], (31.0, 36.87))

    def test_flat_raster_gets_a_non_empty_range(self):
        from mainMap.styles.rasterStyles import _raster_statistics
        self.assertEqual(_raster_statistics(self._raster([[20.0, 20.0]])), (19.5, 20.5))


class LandingPageTests(TestCase):

    def test_landing_returns_200_without_queries(self):
        with self.assertNumQueries(0):
            response = self.client.get('/welcome/')
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'mainMap/landing.html')

    def test_map_stays_at_the_root(self):
        self.assertEqual(reverse('map:map'), '/')

    def test_text_is_in_the_html_for_every_stage(self):
        html = self.client.get('/welcome/').content.decode()
        self.assertEqual(html.count('<h1'), 1)
        self.assertEqual(html.count('<h2'), 8)
        self.assertEqual(html.count('class="stage'), 9)
        self.assertEqual(html.count('<li><a href="#'), 9)
        self.assertIn('href="/"', html)

    def test_no_inline_script_except_the_import_map(self):
        html = self.client.get('/welcome/').content.decode()
        inline = re.findall(r'<script(?![^>]*\bsrc=)([^>]*)>', html)
        self.assertEqual(inline, [' type="importmap"'])

    def test_graph_edges_exist_in_the_dag(self):
        """The network drawn on the page (landing/graph.js) only shows real DAG.dot edges."""
        root = settings.BASE_DIR
        dag = (root / 'core' / 'DAG.dot').read_text(encoding='utf-8')
        dag_edges = set(re.findall(r'^\s*(\w+)\s*->\s*(\w+)', dag, flags=re.M))
        graph = (root / 'core' / 'static' / 'js' / 'landing' / 'graph.js').read_text(encoding='utf-8')
        drawn = re.findall(r"\['(\w+)', '(\w+)', (?:true|false)\]", graph)
        self.assertGreater(len(drawn), 10)
        self.assertEqual([edge for edge in drawn if edge not in dag_edges], [])
