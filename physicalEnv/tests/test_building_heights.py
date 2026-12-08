"""Building heights from the DSM (physicalEnv/calculations/building_heights.py), the importer hook and the import-first prompt."""
from unittest import mock

from django.conf import settings
from django.contrib.gis.geos import MultiPolygon, Polygon
from django.test import SimpleTestCase, TestCase

SRID = int(settings.COORDINATE_SYSTEM)
ORIGIN = (250000.0, 470000.0)   # upper-left; 1 m cells; 80 x 80 grid
GROUND = 5.0


def _grid():
    """Ground at 5 m; a 10 x 10 m building of 25 m on rows/cols 50..59 with a 40 m chimney cell."""
    import numpy as np

    data = np.full((80, 80), GROUND, dtype="float32")
    data[50:60, 50:60] = GROUND + 25
    data[55, 55] = GROUND + 40
    return data


def _footprint(r0, c0, r1, c1):
    """Footprint covering cells rows r0..r1-1, cols c0..c1-1."""
    poly = Polygon.from_bbox((ORIGIN[0] + c0, ORIGIN[1] - r1, ORIGIN[0] + c1, ORIGIN[1] - r0))
    return MultiPolygon(poly, srid=SRID)


class FootprintHeightsTests(SimpleTestCase):
    def test_roof_percentile_minus_ground(self):
        import numpy as np

        from physicalEnv.calculations.building_heights import footprint_heights

        surface = _grid()
        ground = np.full(surface.shape, GROUND, dtype="float32")
        labels = np.zeros(surface.shape, dtype=np.int32)
        labels[50:60, 50:60] = 1      # the building: the chimney does not lift P70
        labels[5:10, 5:10] = 2        # flat ground: below MIN_BUILDING_HEIGHT_M
        self.assertEqual(footprint_heights(surface, ground, labels, 3), [25.0, None, None])


@mock.patch("core.rasterOperations.export_raster_to_cog")
class FillFromDsmTests(TestCase):
    def _dsm(self):
        import numpy as np
        from django.contrib.gis.gdal import GDALRaster

        from physicalEnv.models import DigitalSurfaceModel

        with mock.patch("core.rasterOperations.export_raster_to_cog"):
            DigitalSurfaceModel.objects.create(
                year=2024, source="AHN4", resolution=1.0,
                dsm_raster=GDALRaster({
                    "srid": SRID, "width": 80, "height": 80, "origin": ORIGIN, "scale": (1.0, -1.0),
                    "datatype": 6, "bands": [{"data": np.ascontiguousarray(_grid()), "nodata_value": -9999.0}],
                }))

    def test_fills_missing_heights_only(self, _cog):
        from builtup.models import Building

        from physicalEnv.calculations.building_heights import fill_from_dsm

        # stored before the DSM, so the save receiver had nothing to measure
        Building.objects.create(id=1, geom=_footprint(50, 50, 60, 60))
        Building.objects.create(id=2, geom=_footprint(50, 50, 60, 60), height_m=9.0)
        Building.objects.create(id=3, geom=_footprint(5, 5, 10, 10))
        self._dsm()

        self.assertEqual(fill_from_dsm(Building.objects.all()), 1)
        # no DEM: ground = 40 m minimum filter of the DSM = 5 m
        self.assertEqual(Building.objects.get(pk=1).height_m, 25.0)
        self.assertEqual(Building.objects.get(pk=2).height_m, 9.0)     # source wins
        self.assertIsNone(Building.objects.get(pk=3).height_m)

    def test_import_hook_measures_imported_buildings(self, _cog):
        from builtup.models import Building
        from importer.external_data import _fill_building_heights

        Building.objects.create(id=153100000212134, geom=_footprint(50, 50, 60, 60))
        self._dsm()
        notes = []
        _fill_building_heights([{"properties": {"identificatie": "0153100000212134"}}], "identificatie", notes)
        self.assertEqual(Building.objects.get().height_m, 25.0)
        self.assertEqual(notes, ["1 building height(s) measured from the DSM"])

    def test_import_hook_without_dsm_leaves_a_note(self, _cog):
        from builtup.models import Building
        from importer.external_data import _fill_building_heights

        Building.objects.create(id=1, geom=_footprint(50, 50, 60, 60))
        notes = []
        _fill_building_heights([{"properties": {"identificatie": "1"}}], "identificatie", notes)
        self.assertIsNone(Building.objects.get().height_m)
        self.assertIn("no Digital Surface Model stored", notes[0])


    def test_dsm_import_fills_buildings_imported_before_it(self, _cog):
        from builtup.models import Building
        from importer.external_data import _heights_after_dsm

        from physicalEnv.models import DigitalSurfaceModel

        Building.objects.create(id=1, geom=_footprint(50, 50, 60, 60))
        Building.objects.create(id=2, geom=_footprint(50, 50, 60, 60), height_m=9.0)
        self._dsm()
        with mock.patch("builtup.signals.schedule_footprints") as canyons:
            message = _heights_after_dsm(DigitalSurfaceModel.objects.get())
        self.assertEqual(message, " 1 building height(s) measured from it.")
        self.assertEqual(Building.objects.get(pk=1).height_m, 25.0)
        self.assertEqual(Building.objects.get(pk=2).height_m, 9.0)
        # Buildings -> Canyon_Aspect re-run around the measured building only
        self.assertEqual(len(canyons.call_args.args[0]), 1)


@mock.patch("core.rasterOperations.export_raster_to_cog")
class SaveMeasuresHeightTests(TestCase):
    """physicalEnv.signals.building_height_from_dsm: a building saved without a height."""

    def test_single_save_measures_the_dsm(self, _cog):
        from builtup.models import Building

        FillFromDsmTests._dsm(self)
        Building.objects.create(id=1, geom=_footprint(50, 50, 60, 60))
        Building.objects.create(id=2, geom=_footprint(50, 50, 60, 60), height_m=9.0)
        Building.objects.create(id=3, geom=_footprint(5, 5, 10, 10))
        self.assertEqual(Building.objects.get(pk=1).height_m, 25.0)
        self.assertEqual(Building.objects.get(pk=2).height_m, 9.0)     # a given height wins
        self.assertIsNone(Building.objects.get(pk=3).height_m)         # the DSM shows no building

    def test_without_dsm_the_height_stays_empty(self, _cog):
        from builtup.models import Building

        Building.objects.create(id=1, geom=_footprint(50, 50, 60, 60))
        self.assertIsNone(Building.objects.get().height_m)

    def test_a_failure_does_not_block_the_save(self, _cog):
        from builtup.models import Building

        FillFromDsmTests._dsm(self)
        with mock.patch("physicalEnv.calculations.building_heights.measure", side_effect=OSError("broken")):
            Building.objects.create(id=1, geom=_footprint(50, 50, 60, 60))
        self.assertIsNone(Building.objects.get().height_m)

    def test_update_fields_without_height_is_not_measured(self, _cog):
        from builtup.models import Building

        Building.objects.create(id=1, geom=_footprint(50, 50, 60, 60))
        FillFromDsmTests._dsm(self)
        building = Building.objects.get()
        building.name = "Town hall"
        building.save(update_fields=["name"])
        self.assertIsNone(Building.objects.get().height_m)
        building.save()
        self.assertEqual(Building.objects.get().height_m, 25.0)

    def test_editor_buildings_are_not_measured(self, _cog):
        """A what-if drawn over a surveyed roof keeps its own height from the ground, not the old roof's."""
        from builtup.models import Building
        from core.editing import editor_change

        FillFromDsmTests._dsm(self)
        Building.objects.create(id=-1, geom=_footprint(50, 50, 60, 55), numberFloors=2)   # drawn: negative id
        with editor_change():
            Building.objects.create(id=4, geom=_footprint(50, 55, 60, 60))
        self.assertEqual(list(Building.objects.order_by("pk").values_list("height_m", flat=True)), [None, None])

    def test_raw_save_is_skipped(self, _cog):
        from builtup.models import Building
        from physicalEnv.signals import building_height_from_dsm

        FillFromDsmTests._dsm(self)
        building = Building(id=1, geom=_footprint(50, 50, 60, 60))
        building_height_from_dsm(Building, building, raw=True)
        self.assertIsNone(building.height_m)

    def test_bulk_deferral_measures_once_at_the_end(self, _cog):
        from builtup.models import Building
        from importer.batching import deferred_cascades
        from physicalEnv.calculations import building_heights

        FillFromDsmTests._dsm(self)
        with mock.patch.object(building_heights, "measure", wraps=building_heights.measure) as measure:
            with deferred_cascades():
                Building.objects.create(id=1, geom=_footprint(50, 50, 60, 55))   # two halves of the roof
                Building.objects.create(id=2, geom=_footprint(50, 55, 60, 60))
                self.assertIsNone(Building.objects.get(pk=1).height_m)
                self.assertEqual(measure.call_count, 0)
            self.assertEqual(measure.call_count, 1)    # one DSM pass for the whole block
        self.assertEqual(list(Building.objects.order_by("pk").values_list("height_m", flat=True)), [25.0, 25.0])

    def test_import_hook_takes_its_buildings_out_of_the_deferral(self, _cog):
        from builtup.models import Building
        from importer.batching import deferred_cascades
        from importer.external_data import _fill_building_heights
        from physicalEnv.calculations import building_heights

        FillFromDsmTests._dsm(self)
        with mock.patch.object(building_heights, "measure", wraps=building_heights.measure) as measure:
            with deferred_cascades():
                Building.objects.create(id=3, geom=_footprint(5, 5, 10, 10))   # unmeasurable
                _fill_building_heights([{"properties": {"identificatie": "3"}}], "identificatie", [])
            self.assertEqual(measure.call_count, 1)    # not measured again when the block ends


@mock.patch("core.rasterOperations.export_raster_to_cog")
class ImportFirstTests(TestCase):
    def test_dsm_is_asked_for_until_one_is_stored(self, _cog):
        from importer.views_external import _import_first_status

        status = _import_first_status()["pdok_buildings"]
        self.assertEqual((status["dataset"], status["present"]), ("pdok_dsm_ahn_raster", False))
        FillFromDsmTests._dsm(self)
        self.assertTrue(_import_first_status()["pdok_buildings"]["present"])

    def test_page_shows_the_notice(self, _cog):
        from django.contrib.auth import get_user_model
        from django.urls import reverse

        # The importer is staff-only (importer/auth.py).
        self.client.force_login(get_user_model().objects.create_user("bh-staff", password="x", is_staff=True))
        response = self.client.get(reverse("importer:external_data"))
        self.assertContains(response, "Import first:")

    def test_dsm_runs_before_the_buildings(self, _cog):
        from importer.views_external import _order_import_first

        self.assertEqual(_order_import_first(["pdok_buildings", "pdok_streets", "pdok_dsm_ahn_raster"]),
                         ["pdok_dsm_ahn_raster", "pdok_buildings", "pdok_streets"])
        self.assertEqual(_order_import_first(["pdok_buildings"]), ["pdok_buildings"])
