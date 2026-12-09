"""
DAG edge Total_Water_Demand -> Total_Extraction: the demand sets what the wells
extract, limited by each well's legal permit and pump capacity.
"""
from django.test import SimpleTestCase, TestCase

from watersupply.calculations import chain
from watersupply.models import ExtractionWater, ImportedWater, OPEX, TotalWaterDemand

from .factories import make_city, make_consumption_capita, make_neighborhood
from .test_water_chain import make_source, make_well


class AllocationEquationTests(SimpleTestCase):
    def test_capacity_pinned(self):
        # 0.1 m3/s x 86400 s x 365 / 1e6 = 3.1536 Mm3/yr
        self.assertAlmostEqual(chain.well_capacity_Mm3_yr(0.1), 3.1536)
        self.assertIsNone(chain.well_capacity_Mm3_yr(None))

    def test_limit_is_the_lower_of_permit_and_capacity(self):
        self.assertEqual(chain.extraction_limit_Mm3_yr(2.0, 3.0), 2.0)
        self.assertEqual(chain.extraction_limit_Mm3_yr(None, 3.0), 3.0)
        self.assertIsNone(chain.extraction_limit_Mm3_yr(None, None))

    def test_share_in_proportion_to_the_limits(self):
        self.assertEqual(chain.allocate_extraction_Mm3_yr(3.0, {1: 2.0, 2: 4.0}), {1: 1.0, 2: 2.0})

    def test_never_above_the_limits(self):
        self.assertEqual(chain.allocate_extraction_Mm3_yr(100.0, {1: 2.0, 2: 4.0}), {1: 2.0, 2: 4.0})
        self.assertEqual(chain.allocate_extraction_Mm3_yr(-5.0, {1: 2.0}), {1: 0.0})


class DemandDrivenExtractionTests(TestCase):
    def setUp(self):
        self.source = make_source()
        self.city = make_city()
        make_neighborhood(city=self.city)
        make_consumption_capita(city=self.city, year=2025, consumption_capita_L_d=100.0)

    def _demand(self, mm3_day):
        TotalWaterDemand.objects.filter(city=self.city).delete()
        row = TotalWaterDemand(city=self.city, year=2025, demandDay=mm3_day)
        TotalWaterDemand.objects.bulk_create([row])
        from watersupply import signals
        signals._refresh_extraction_allocation()

    def _well(self, **kw):
        defaults = dict(source=self.source, pumpMaxFlow_m3_s=10.0, permit_Mm3_yr=None,
                    extraction_basis="estimated")
        defaults.update(kw)
        return make_well(**defaults)

    def _x(self, well):
        well.refresh_from_db()
        return well.demand_extraction_Mm3_yr

    def test_demand_sets_the_extraction(self):
        well = self._well()
        self._demand(0.002)                       # 0.73 Mm3/yr
        self.assertAlmostEqual(self._x(well), 0.73)

    def test_permit_limits_the_extraction(self):
        well = self._well(permit_Mm3_yr=0.5)
        self._demand(0.002)
        self.assertAlmostEqual(self._x(well), 0.5)

    def test_pump_capacity_limits_the_extraction(self):
        well = self._well(pumpMaxFlow_m3_s=0.01)  # 0.315 Mm3/yr
        self._demand(0.002)
        self.assertAlmostEqual(self._x(well), 0.01 * 86400 * 365 / 1e6)

    def test_imports_cover_part_of_the_demand(self):
        well = self._well()
        ImportedWater.objects.create(sourceName="Import", quantity_m3_d=1000.0, price_EUR_m3=0.5)
        self._demand(0.002)                       # 0.73 - 0.365 imported
        self.assertAlmostEqual(self._x(well), 0.365)

    def test_wells_share_in_proportion_to_their_limits(self):
        a = self._well(permit_Mm3_yr=1.0)
        b = self._well(permit_Mm3_yr=3.0, stationName="Well 2")
        self._demand(0.002)                       # 0.73 of 4.0 -> 18.25 %
        self.assertAlmostEqual(self._x(a), 0.73 / 4.0)
        self.assertAlmostEqual(self._x(b), 0.73 * 3.0 / 4.0)

    def test_a_well_without_a_limit_keeps_its_measured_volume(self):
        free = self._well(pumpMaxFlow_m3_s=None, current_extraction_Mm3_yr=0.2)
        self._demand(0.002)
        self.assertIsNone(self._x(free))

    def test_demand_change_moves_the_opex_and_the_production(self):
        well = self._well(permit_Mm3_yr=5.0)
        self._demand(0.002)
        opex = OPEX.objects.create(year=2025, UnitaryOPEX_EUR_m3=0, totalOPEX_EUR=0)
        first = opex.totalOPEX_EUR
        self._demand(0.004)
        opex.refresh_from_db()
        self.assertGreater(opex.totalOPEX_EUR, first)
        self.assertAlmostEqual(self._x(well), 1.46)


class ActualEstimatedSwitchTests(TestCase):
    def setUp(self):
        from django.contrib.auth import get_user_model
        from django.contrib.gis.geos import Polygon  # noqa: F401
        self.source = make_source()
        self.city = make_city()
        make_neighborhood(city=self.city)
        make_consumption_capita(city=self.city, year=2025, consumption_capita_L_d=100.0)
        self.well = make_well(source=self.source, pumpMaxFlow_m3_s=10.0, permit_Mm3_yr=5.0,
                              current_extraction_Mm3_yr=0.2)
        row = TotalWaterDemand(city=self.city, year=2025, demandDay=0.002)
        TotalWaterDemand.objects.bulk_create([row])
        self.staff = get_user_model().objects.create_user("staff", password="x", is_staff=True)
        self.url_args = ("city", self.city.cityName)

    def _x(self):
        self.well.refresh_from_db()
        return self.well.demand_extraction_Mm3_yr

    def test_actual_is_the_default_and_keeps_the_utility_figure(self):
        self.assertEqual(self.well.extraction_basis, "actual")
        self.assertIsNone(self._x())
        volume = ExtractionWater.objects.filter(pk=self.well.pk).values_list(
            ExtractionWater.volume_m3_d(), flat=True).first()
        self.assertAlmostEqual(volume, 0.2e6 / 365)

    def test_switching_to_estimated_follows_the_demand_and_back(self):
        self.well.extraction_basis = "estimated"
        self.well.save()
        self.assertAlmostEqual(self._x(), 0.73)
        self.well.extraction_basis = "actual"
        self.well.save()
        self.assertIsNone(self._x())

    def test_form_saves_the_utility_figures_and_requires_staff(self):
        from django.urls import reverse
        url = reverse("watersupply:extraction_well_edit", args=(*self.url_args, self.well.pk))
        data = {"extraction_basis": "actual", "current_extraction_Mm3_yr": "0.4", "permit_Mm3_yr": "0.5",
                "agreement_Mm3_yr": "", "pumpMaxFlow_m3_s": "0.1"}
        self.assertEqual(self.client.post(url, data).status_code, 403)
        self.client.force_login(self.staff)
        self.assertEqual(self.client.post(url, {**data, "permit_Mm3_yr": "-1"}).status_code, 400)
        self.assertEqual(self.client.post(url, data).status_code, 200)
        self.well.refresh_from_db()
        self.assertEqual((self.well.current_extraction_Mm3_yr, self.well.permit_Mm3_yr), (0.4, 0.5))

    def test_bulk_switch_for_staff_only(self):
        from django.urls import reverse
        url = reverse("watersupply:extraction_basis", args=self.url_args)
        self.assertEqual(self.client.post(url, {"basis": "estimated"}).status_code, 403)
        self.client.force_login(self.staff)
        self.assertEqual(self.client.post(url, {"basis": "bogus"}).status_code, 400)
        self.client.post(url, {"basis": "estimated"})
        self.assertIsNotNone(self._x())
        self.client.post(url, {"basis": "actual"})
        self.assertIsNone(self._x())


class EnergyFollowsTheVolumeTests(SimpleTestCase):
    def test_hours_pinned(self):
        # 0.73 Mm3/yr = 2000 m3/d at 0.1 m3/s (360 m3/h) -> 5.5556 h
        self.assertAlmostEqual(chain.effective_operation_hours(0.73, 0.1, 10.0), 2000 / 360)

    def test_capped_at_24_hours_and_scheduled_hours_without_inputs(self):
        self.assertEqual(chain.effective_operation_hours(100.0, 0.1, 10.0), 24.0)
        self.assertEqual(chain.effective_operation_hours(None, 0.1, 10.0), 10.0)
        self.assertEqual(chain.effective_operation_hours(0.73, None, 10.0), 10.0)


class EnergyCostMovesWithDemandTests(TestCase):
    def setUp(self):
        self.source = make_source()
        self.city = make_city()
        make_neighborhood(city=self.city)
        make_consumption_capita(city=self.city, year=2025, consumption_capita_L_d=100.0)
        self.well = make_well(source=self.source, pumpflow_m3_s=0.1, pumpMaxFlow_m3_s=10.0,
                              pumpEnergyRate_kWh_h=50.0, OperationTime_h_day=10.0, permit_Mm3_yr=5.0,
                              extraction_basis="estimated")

    def _demand(self, mm3_day):
        from watersupply import signals
        TotalWaterDemand.objects.filter(city=self.city).delete()
        TotalWaterDemand.objects.bulk_create([TotalWaterDemand(city=self.city, year=2025, demandDay=mm3_day)])
        signals._refresh_extraction_allocation()

    def _kwh_day(self):
        from django.db.models import ExpressionWrapper, F, FloatField
        return ExtractionWater.objects.annotate(k=ExpressionWrapper(
            F("pumpEnergyRate_kWh_h") * ExtractionWater.operation_hours(), output_field=FloatField())
        ).values_list("k", flat=True).get(pk=self.well.pk)

    def test_energy_and_emissions_follow_the_estimated_volume(self):
        self._demand(0.002)                       # 2000 m3/d -> 5.5556 h at 360 m3/h
        self.assertAlmostEqual(self._kwh_day(), 50.0 * 2000 / 360)
        self._demand(0.004)                       # twice the demand, twice the energy
        self.assertAlmostEqual(self._kwh_day(), 50.0 * 4000 / 360)
        self.well.refresh_from_db()
        self.assertAlmostEqual(self.well.pumpEmission_day_kg_CO2, 50.0 * 0.4 * 4000 / 360)

    def test_actual_basis_keeps_the_scheduled_hours(self):
        self.well.extraction_basis = "actual"
        self.well.save()
        self._demand(0.004)
        self.assertAlmostEqual(self._kwh_day(), 50.0 * 10.0)

    def test_production_cost_and_opex_move_with_the_energy(self):
        from watersupply.models import TotalWaterProduction
        self._demand(0.002)
        prod = TotalWaterProduction.objects.create(year=2025, productionDay=0)
        prod.source.add(self.source)
        prod.refresh_from_db()
        first = prod.costDay
        self._demand(0.004)
        prod.refresh_from_db()
        self.assertAlmostEqual(prod.costDay, first * 2)
