from unittest import mock

from django.conf import settings
from django.contrib.gis.geos import Point
from django.test import TestCase

from administrative.models import PopulationProjection
from builtup.models import Building, Property, ZoningArea
from physicalEnv.models import HILUCSLandUse
from watersupply.tests.factories import make_neighborhood, make_polygon

from housing import signals
from housing.calculations import chain
from housing.calculations.indicators import calculate_zoning
from housing.models import HouseholdSize, HousingSupplyDemand, NeighborhoodSocialProfile


class ZoningGroupsTests(TestCase):
    """calculate_zoning groups ZoningArea.zone_type HILUCS codes into the dashboard's four bars."""

    def test_codes_and_their_subcodes_fall_in_their_group(self):
        hood = make_neighborhood()
        for i, code in enumerate(["5", "5.1", "5.2", "3.1.1", "2.1", "6.3.2"]):
            ZoningArea.objects.create(
                neighborhood=hood, zone_type=HILUCSLandUse.objects.get(code=code),
                geom=make_polygon(257000.0 + i * 100, 470000.0, 10),   # 400 m² each
            )

        zoning = calculate_zoning(hood)

        counts = {group: data["count"] for group, data in zoning["by_type"].items()}
        # 5.2 is mixed only; 6.3.2 (water) is in no group but counts in the total
        self.assertEqual(counts, {"residential": 2, "commercial": 1, "industrial": 1, "mixed": 1})
        self.assertAlmostEqual(zoning["total_area_sqm"], 6 * 400)
        self.assertAlmostEqual(zoning["by_type"]["residential"]["area_pct"], 33.3)


class PipelineLandTakeTests(TestCase):
    """calculate_pipeline_land_take: DAG path New_Units -> Buildings -> LandCover, dashboard only."""

    def setUp(self):
        from physicalEnv.models import LandCoverClasses, LandCoverVector
        self.hood = make_neighborhood()   # 1 km x 1 km around (257000, 470000)
        city = self.hood.district.city
        pasture = LandCoverClasses.objects.create(class_name="pastures", description="test")
        urban = LandCoverClasses.objects.create(class_name="Urban fabric", description="test")
        # west half pasture, east half urban fabric; an older year that must be ignored
        for year in (2018, 2024):
            LandCoverVector.objects.create(city=city, year=year, land_cover_type=pasture, land_use="Agriculture",
                                           geom=make_polygon(256750.0, 470000.0, 250), percentage=50)
        LandCoverVector.objects.create(city=city, year=2024, land_cover_type=urban, land_use="Residential",
                                       geom=make_polygon(257250.0, 470000.0, 250), percentage=50)
        self.LandCoverVector = LandCoverVector

    def _project(self, x, completion, half=50):
        from housing.models import HousingProject
        return HousingProject.objects.create(
            neighborhood=self.hood, year=2024, year_expected_completion=completion,
            project_name="P", project_description="", project_area=(2 * half) ** 2,
            project_units=100, geom=make_polygon(x, 470000.0, half))

    def test_footprint_split_into_greenfield_and_infill(self):
        from housing.calculations.indicators import calculate_pipeline_land_take
        self._project(257000.0, 2030)          # straddles the boundary: 0.5 ha each side
        self._project(257000.0, 2030, half=25)  # overlaps the first: counted once
        self._project(256600.0, 2020)          # completed: not pipeline
        before = self.LandCoverVector.objects.count()

        take = calculate_pipeline_land_take(self.hood, 2025)

        self.assertAlmostEqual(take["footprint_ha"], 1.0, places=2)
        self.assertAlmostEqual(take["greenfield_ha"], 0.5, places=2)
        self.assertAlmostEqual(take["infill_ha"], 0.5, places=2)
        self.assertAlmostEqual(take["uncovered_ha"], 0.0, places=2)
        self.assertEqual({c["class_name"]: c["urban"] for c in take["by_class"]},
                         {"pastures": False, "Urban fabric": True})
        self.assertEqual(self.LandCoverVector.objects.count(), before)   # writes nothing

    def test_no_pipeline_is_zero(self):
        from housing.calculations.indicators import calculate_pipeline_land_take
        take = calculate_pipeline_land_take(self.hood, 2025)
        self.assertEqual((take["footprint_ha"], take["by_class"]), (0.0, []))


class HouseholdSizeTests(TestCase):
    """HouseholdSize derives persons per home from the two CBS columns."""

    def setUp(self):
        self.city = make_neighborhood().district.city

    def test_average_is_population_over_households(self):
        row = HouseholdSize.objects.create(city=self.city, year=2025, population=100_000, households=48_000)
        self.assertAlmostEqual(row.average_size, 100_000 / 48_000)

    def test_population_comes_from_the_forecast_import(self):
        # only the households are imported; the importer's update_or_create saves with
        # update_fields = the columns it was handed, so the derived ones must be added
        PopulationProjection.objects.create(city=self.city, year=2025, population=110_000)
        row, _ = HouseholdSize.objects.update_or_create(city=self.city, year=2025, defaults={"households": 50_000})
        row.refresh_from_db()
        self.assertEqual(row.population, 110_000)
        self.assertAlmostEqual(row.average_size, 2.2)

    def test_forecast_imported_after_the_households_fills_the_average(self):
        row = HouseholdSize.objects.create(city=self.city, year=2026, households=50_000)
        self.assertIsNone(row.average_size)             # no population for 2026 yet
        PopulationProjection.objects.create(city=self.city, year=2026, population=120_000)
        row.refresh_from_db()
        self.assertAlmostEqual(row.average_size, 2.4)
        PopulationProjection.objects.filter(city=self.city, year=2026).update(population=100_000)
        PopulationProjection.objects.get(city=self.city, year=2026).save()   # a corrected forecast
        row.refresh_from_db()
        self.assertAlmostEqual(row.average_size, 2.0)

    def test_other_forecast_variants_are_not_the_population(self):
        PopulationProjection.objects.create(city=self.city, year=2026, scenario="high", population=999_999)
        row = HouseholdSize.objects.create(city=self.city, year=2026, households=50_000)
        self.assertIsNone(row.population)

    def test_for_year_uses_the_closest_earlier_record(self):
        HouseholdSize.objects.create(city=self.city, year=2020, population=100, households=50)
        HouseholdSize.objects.create(city=self.city, year=2024, population=100, households=40)
        self.assertEqual(HouseholdSize.for_year(self.city, 2022).year, 2020)
        self.assertEqual(HouseholdSize.for_year(self.city, 2030).year, 2024)
        self.assertEqual(HouseholdSize.for_year(self.city, 2010).year, 2020)   # earliest later one


class DemandFollowsPopulationTests(TestCase):
    """DAG edges: Total_Population, Household_Size -> Housing_Demand."""

    def setUp(self):
        self.hood = make_neighborhood()           # currentPopulation 1200: only the imported part
        self.city = self.hood.district.city
        PopulationProjection.objects.create(city=self.city, year=2025, population=100_000)
        HouseholdSize.objects.create(city=self.city, year=2025, households=50_000)   # average 2.0

    def _record(self, year):
        return HousingSupplyDemand.objects.create(city=self.city, year=year, supply_units=45_000)

    def test_demand_uses_the_cbs_population_not_the_imported_neighborhoods(self):
        record = self._record(2025)
        self.assertEqual(record.demand_units, 50_000)   # 100 000 / 2.0, not 1 200 / 2.0

    def test_median_forecast_change_updates_demand(self):
        PopulationProjection.objects.create(city=self.city, year=2030, population=120_000)
        record = self._record(2030)
        self.assertEqual(record.demand_units, 60_000)   # size of 2025 carries forward

        PopulationProjection.objects.filter(city=self.city, year=2030).first().delete()
        PopulationProjection.objects.create(city=self.city, year=2030, population=140_000)
        record.refresh_from_db()
        self.assertEqual(record.demand_units, 70_000)

    def test_other_forecast_variants_do_not_move_the_stored_demand(self):
        PopulationProjection.objects.create(city=self.city, year=2030, population=120_000)
        record = self._record(2030)
        PopulationProjection.objects.create(city=self.city, year=2030, scenario="high", population=999_999)
        record.refresh_from_db()
        self.assertEqual(record.demand_units, 60_000)

    def test_new_household_size_updates_demand(self):
        record = self._record(2025)
        HouseholdSize.objects.filter(city=self.city, year=2025).first().delete()
        HouseholdSize.objects.create(city=self.city, year=2025, households=40_000)
        record.refresh_from_db()
        self.assertEqual(record.demand_units, 40_000)   # 100 000 / 2.5

    def test_city_population_cascade_updates_demand(self):
        # a city without a CBS forecast falls back to the imported population
        PopulationProjection.objects.all().delete()
        self.city.refresh_from_db()   # the cascade writes with update(): the factory's instance is stale
        record = self._record(2026)
        self.assertEqual(record.demand_units, round(self.city.currentPopulation / 2.0))
        self.hood.currentPopulation = 5_000
        self.hood.save()    # Neighborhood -> District -> City cascade announces city_population_changed
        record.refresh_from_db()
        self.assertEqual(record.demand_units, round(5_000 / 2.0))

    def test_without_household_size_a_stored_demand_is_kept(self):
        HouseholdSize.objects.all().delete()
        record = HousingSupplyDemand.objects.create(city=self.city, year=2025, supply_units=1, demand_units=77)
        self.assertEqual(record.demand_units, 77)


class ResidentsTests(TestCase):
    """DAG edge: Household_Size -> Property (each dwelling holds the average)."""

    def setUp(self):
        self.hood = make_neighborhood()
        self.city = self.hood.district.city
        self.building = Building.objects.create(
            id=1, buildingType="residential", geom=make_polygon(257000.0, 470000.0, 20))
        HouseholdSize.objects.create(city=self.city, year=2025, population=100_000, households=50_000)

    def _property(self, usage, dx=0.0):
        return Property.objects.create(
            name="p", grossArea=80, usageFunction=usage,
            geom=Point(257000.0 + dx, 470000.0, srid=settings.COORDINATE_SYSTEM))

    def test_new_dwelling_gets_the_average_and_a_shop_does_not(self):
        dwelling = self._property(["Residential function"])
        shop = self._property(["Shop function"], dx=1.0)
        dwelling.refresh_from_db()
        shop.refresh_from_db()
        self.assertEqual(dwelling.residents, 2.0)
        self.assertIsNone(shop.residents)

    def test_new_household_size_updates_every_dwelling(self):
        dwellings = [self._property(["Residential function"], dx=i) for i in range(3)]
        shop = self._property(["Shop function"], dx=5.0)
        HouseholdSize.objects.create(city=self.city, year=2026, population=100_000, households=40_000)
        self.assertEqual({Property.objects.get(pk=d.pk).residents for d in dwellings}, {2.5})
        self.assertIsNone(Property.objects.get(pk=shop.pk).residents)

    def test_a_dwelling_turned_into_a_shop_loses_its_residents(self):
        prop = self._property(["Residential function"])
        prop.usageFunction = ["Shop function"]
        prop.save()
        prop.refresh_from_db()
        self.assertIsNone(prop.residents)


class NeighborhoodResidentsTests(TestCase):
    """DAG edge: Household_Size -> Property, per neighborhood (CBS Wijken en Buurten mean household size)."""

    def setUp(self):
        self.hood = make_neighborhood()
        self.city = self.hood.district.city
        Building.objects.create(id=1, buildingType="residential", geom=make_polygon(257000.0, 470000.0, 20))
        HouseholdSize.objects.create(city=self.city, year=2025, population=100_000, households=50_000)   # city 2.0
        self.dwellings = [Property.objects.create(name="p", grossArea=80, usageFunction=["Residential function"],
                                                  geom=Point(257000.0 + i, 470000.0, srid=settings.COORDINATE_SYSTEM))
                          for i in range(3)]

    def _residents(self):
        return {Property.objects.get(pk=d.pk).residents for d in self.dwellings}

    def test_saving_the_neighborhood_size_updates_its_dwellings(self):
        self.assertEqual(self._residents(), {2.0})              # no buurt size yet: the city's
        self.hood.avgHouseholdSize = 2.4
        self.hood.save()
        self.assertEqual(self._residents(), {2.4})
        self.hood.avgHouseholdSize = None
        self.hood.save()
        self.assertEqual(self._residents(), {2.0})

    def test_a_new_dwelling_gets_its_neighborhood_size(self):
        self.hood.avgHouseholdSize = 2.4
        self.hood.save()
        prop = Property.objects.create(name="p", grossArea=80, usageFunction=["Residential function"],
                                       geom=Point(257010.0, 470000.0, srid=settings.COORDINATE_SYSTEM))
        prop.refresh_from_db()
        self.assertEqual(prop.residents, 2.4)

    def test_a_new_city_size_keeps_the_neighborhood_size(self):
        self.hood.avgHouseholdSize = 2.4
        self.hood.save()
        HouseholdSize.objects.create(city=self.city, year=2026, population=100_000, households=40_000)
        self.assertEqual(self._residents(), {2.4})

    def test_deferred_neighborhood_saves_refresh_the_city_once(self):
        with mock.patch.object(signals, '_set_city_residents', wraps=signals._set_city_residents) as refresh:
            with signals.deferred_housing_refresh():
                for size in (2.3, 2.4, 2.5):
                    self.hood.avgHouseholdSize = size
                    self.hood.save()
                self.assertEqual(self._residents(), {2.0})      # postponed
            self.assertEqual(refresh.call_count, 1)
        self.assertEqual(self._residents(), {2.5})

    def test_dashboard_year_keeps_the_neighborhood_pattern(self):
        from housing.calculations.indicators import calculate_dwellings
        self.hood.avgHouseholdSize = 2.4
        self.hood.save()
        HouseholdSize.objects.create(city=self.city, year=2020, population=100_000, households=40_000)   # 2.5
        self.assertEqual(calculate_dwellings(self.city)['estimated_residents'], 7)          # 3 x 2.4
        self.assertEqual(calculate_dwellings(self.city, 2025)['estimated_residents'], 7)    # parity with stored
        self.assertEqual(calculate_dwellings(self.city, 2020)['estimated_residents'], 9)    # 7.2 x 2.5 / 2.0


class NeighborhoodHouseholdSizeCardTests(TestCase):
    """The housing panel's persons per home below the city: the neighborhoods' CBS sizes, weighted by households."""

    def setUp(self):
        self.hood = make_neighborhood()
        self.city = self.hood.district.city
        HouseholdSize.objects.create(city=self.city, year=2025, population=100_000, households=50_000)   # city 2.0

    def test_a_neighborhood_uses_its_own_size_and_the_city_without_one(self):
        from housing.calculations.indicators import calculate_household_size
        self.assertEqual(calculate_household_size(self.hood, 2025)['average_size'], 2.0)
        self.hood.households, self.hood.avgHouseholdSize, self.hood.onePersonHouseholds_pct = 1000, 2.4, 40.0
        self.hood.save()
        size = calculate_household_size(self.hood, 2025)
        self.assertEqual((size['average_size'], size['households'], size['population']), (2.4, 1000, 2400))
        self.assertEqual(size['one_person_households'], 400)
        self.assertAlmostEqual(size['multi_person_size'], (2400 - 400) / 600)
        self.assertEqual(calculate_household_size(self.hood.district, 2025)['average_size'], 2.4)
        self.assertEqual(calculate_household_size(self.city, 2025)['average_size'], 2.0)    # the city keeps CBS

    def test_the_size_follows_the_city_trend_in_other_years(self):
        from housing.calculations.indicators import calculate_household_size
        self.hood.households, self.hood.avgHouseholdSize = 1000, 2.4
        self.hood.save()
        HouseholdSize.objects.create(city=self.city, year=2020, population=100_000, households=40_000)   # 2.5
        self.assertEqual(calculate_household_size(self.hood, 2020)['average_size'], 3.0)   # 2.4 x 2.5 / 2.0

    def test_area_size_is_household_weighted(self):
        self.assertEqual(chain.area_household_size([(100, 2.0, 50.0), (300, 3.0, 10.0), (None, 9.0, None)]),
                         (2.75, 400, 1100.0, 80.0))
        self.assertIsNone(chain.area_household_size([(0, 2.0, None)]))
        self.assertIsNone(chain.area_household_size([(100, 2.0, None)])[3])


class NeighborhoodSizeEquationTests(TestCase):
    def test_pinned_values(self):
        self.assertEqual(chain.dwelling_residents(2.4, 2.0), 2.4)
        self.assertEqual(chain.dwelling_residents(None, 2.0), 2.0)
        self.assertEqual(chain.dwelling_residents(0, None), None)
        self.assertAlmostEqual(chain.multi_person_size_from_mean(2.2, 40.0), 3.0)
        self.assertIsNone(chain.multi_person_size_from_mean(1.0, 100.0))
        self.assertIsNone(chain.multi_person_size_from_mean(None, 40.0))
        self.assertAlmostEqual(chain.residents_for_year(8.0, 2.5, 2.0), 10.0)
        self.assertEqual(chain.residents_for_year(8.0, None, 2.0), 8.0)


class DeferralTests(TestCase):
    """Bulk imports refresh a city once (housing.signals.deferred_housing_refresh)."""

    def setUp(self):
        self.city = make_neighborhood().district.city
        HouseholdSize.objects.create(city=self.city, year=2020, population=100, households=50)
        HousingSupplyDemand.objects.create(city=self.city, year=2020, supply_units=1)

    def _save_projections(self):
        for year in range(2030, 2036):
            PopulationProjection.objects.create(city=self.city, year=year, population=1000 + year)

    def test_without_deferral_every_row_refreshes(self):
        with mock.patch.object(signals, '_resave', wraps=signals._resave) as resave:
            self._save_projections()
        self.assertEqual(resave.call_count, 6)

    def test_deferred_refreshes_once_per_city(self):
        with mock.patch.object(signals, '_resave', wraps=signals._resave) as resave:
            with signals.deferred_housing_refresh():
                self._save_projections()
            self.assertEqual(resave.call_count, 1)


class DashboardIsADeviationFromTheBaselineTests(TestCase):
    """The dashboard with default controls equals the stored demand, whatever the import coverage."""

    def setUp(self):
        self.hood = make_neighborhood()
        self.city = self.hood.district.city
        HouseholdSize.objects.create(city=self.city, year=2025, population=100_000, households=50_000,
                                     onePersonHouseholds=30_000)
        HousingSupplyDemand.objects.create(city=self.city, year=2025, supply_units=45_000)

    def _indicators(self, **kwargs):
        from housing.views import _build_indicators, _get_adminUnit_data
        data = _get_adminUnit_data('city', self.city.cityName, 2025)
        return _build_indicators(data, **kwargs)

    def test_default_controls_equal_the_stored_demand(self):
        ind = self._indicators()
        self.assertEqual(ind['demand_units'], 50_000)
        self.assertEqual(ind['household_size'], 2.0)
        self.assertEqual(ind['deficit'], 5_000)

    def test_slider_scales_demand_without_writing(self):
        ind = self._indicators(household_size_override=2.5)
        self.assertEqual(ind['demand_units'], 40_000)
        self.assertEqual(HousingSupplyDemand.objects.get().demand_units, 50_000)

    def test_city_supply_is_the_cbs_stock(self):
        ind = self._indicators()
        self.assertEqual((ind['supply_units'], ind['supply_source']), (45_000, 'cbs'))
        self.assertEqual(ind['housed_residents'], 90_000)   # 45 000 homes x 2.0

    def test_residents_living_alone_adapt_the_demand(self):
        # municipality: 100 000 residents, 50 000 households of which 30 000 one-person
        # -> 70 000 residents in 20 000 multi-person homes = 3.5 each; share alone 30 %
        self.assertEqual(self._indicators(alone_override=30.0)['demand_units'], 50_000)   # the municipal mix
        ind = self._indicators(alone_override=40.0)
        # 40 000 live alone + 60 000 / 3.5 = 17 143 homes
        self.assertEqual(ind['demand_units'], 57_143)
        self.assertEqual(ind['single_dwellings'], 40_000)
        self.assertEqual(ind['other_household_size'], 3.5)
        # 45 000 homes: the 40 000 one-person homes first, the other 5 000 at 3.5
        self.assertEqual(ind['housed_residents'], 57_500)
        self.assertEqual(HousingSupplyDemand.objects.get().demand_units, 50_000)   # nothing written

    def test_without_municipal_one_person_households_demand_stays_at_the_average(self):
        HouseholdSize.objects.update(onePersonHouseholds=None)
        ind = self._indicators(alone_override=40.0)
        self.assertEqual(ind['demand_units'], 50_000)
        self.assertIsNone(ind['multi_person_size'])

    def test_living_alone_default_is_cbs_one_person_households(self):
        from administrative.models import Neighborhood
        # 500 households, 40 % one-person = 200 residents alone of 1 200 inhabitants
        Neighborhood.objects.filter(pk=self.hood.pk).update(households=500, onePersonHouseholds_pct=40.0)
        ind = self._indicators()
        self.assertEqual((ind['alone_pct'], ind['alone_source']), (16.7, 'cbs'))
        # fewer living alone than the municipality's 30 %: fewer homes than residents / 2.0
        self.assertAlmostEqual(ind['demand_units'], 40_500, delta=2)

    def test_living_alone_falls_back_to_severe_loneliness(self):
        NeighborhoodSocialProfile.objects.create(
            neighborhood=self.hood, severeLoneliness_pct=12.0, geom=self.hood.geom)
        ind = self._indicators()
        self.assertEqual((ind['alone_pct'], ind['alone_source']), (12.0, 'rivm'))

    def test_household_mix_helpers(self):
        self.assertAlmostEqual(chain.multi_person_size(100_000, 50_000, 30_000), 3.5)
        self.assertIsNone(chain.multi_person_size(100_000, 50_000, None))
        self.assertIsNone(chain.multi_person_size(100_000, 50_000, 50_000))     # no multi-person home
        self.assertAlmostEqual(chain.living_alone_share(200, 1200), 1 / 6)
        # the municipality's own share leaves the demand as it is
        self.assertAlmostEqual(chain.alone_demand_factor(2.0, 0.30, 3.5), 1.0)
        self.assertEqual(chain.alone_demand_factor(2.0, None, 3.5), 1.0)        # no share
        self.assertEqual(chain.alone_demand_factor(2.0, 0.40, None), 1.0)       # no municipal split
        # Bothoven: 5 960 residents at 2.01 = 2 965 homes, 1 103 living alone, 3 786 mapped dwellings
        single, other, other_size = chain.household_split(5960, 2965, 1103 / 5960)
        self.assertEqual((single, other), (1103, 1862))
        self.assertAlmostEqual(other_size, (5960 - 1103) / 1862)
        # the stock cannot house more residents than there are (not 3 786 x 2.01 = 7 610)
        self.assertEqual(chain.housed_residents(3786, 5960, 2965, 1103 / 5960), 5960)
        self.assertEqual(chain.household_split(1000, 600, 0.9)[0], 600)        # share clamped to 70 %, at most the homes
        self.assertEqual(chain.household_split(None, 600, 0.2), (None, None, None))
        self.assertEqual(chain.housed_residents(100, 200, 100), 200)           # no share: dwellings x 2.0

    def test_what_if_helper(self):
        self.assertEqual(chain.what_if_demand(50_000, 110, 100, 2.0, 2.0), 55_000)     # +10 % population
        self.assertEqual(chain.what_if_demand(0, 100_000, 100_000, 2.0, 2.5), 40_000)  # no stored demand
        self.assertEqual(chain.what_if_demand(70, 1, 1, None, None), 70)                # no size: unchanged


class SubCitySupplyTests(TestCase):
    """Below the city, supply = mapped dwellings and demand = the unit's own population, not the city's."""

    def setUp(self):
        self.hood = make_neighborhood(currentPopulation=1_200)
        self.city = self.hood.district.city
        HouseholdSize.objects.create(city=self.city, year=2025, population=100_000, households=50_000)   # 2.0
        HousingSupplyDemand.objects.create(city=self.city, year=2025, supply_units=45_000)   # whole city
        building = Building.objects.create(id=1, buildingType="residential", neighborhood=self.hood,
                                           geom=make_polygon(257000.0, 470000.0, 20))
        for i, usage in enumerate([["Residential function"]] * 3 + [["Shop function"]]):
            Property.objects.create(name="p", grossArea=80, usageFunction=usage, building=building,
                                    geom=Point(257000.0 + i, 470000.0, srid=settings.COORDINATE_SYSTEM))

    def _data(self, level, name):
        from housing.views import _get_adminUnit_data
        return _get_adminUnit_data(level, name, 2025)

    def test_neighborhood_counts_its_dwellings(self):
        from housing.views import _build_indicators
        data = self._data('neighborhood', self.hood.neighborhoodName)
        ind = _build_indicators(data)
        self.assertEqual((ind['supply_units'], ind['supply_source']), (3, 'bag'))
        self.assertEqual(ind['demand_units'], round(data['population_baseline'] / 2.0))
        self.assertEqual(ind['housed_residents'], 6)   # 3 dwellings x 2.0, not the city's 45 000

    def test_units_below_the_minimum_area_or_in_vacant_buildings_are_not_homes(self):
        from housing.views import _build_indicators
        building = Building.objects.get(id=1)
        Property.objects.create(name="room", grossArea=chain.MIN_DWELLING_AREA_SQM - 1,
                                usageFunction=["Residential function"], building=building,
                                geom=Point(257010.0, 470000.0, srid=settings.COORDINATE_SYSTEM))
        ind = _build_indicators(self._data('neighborhood', self.hood.neighborhoodName))
        self.assertEqual((ind['supply_units'], ind['usable_units']), (4, 3))
        self.assertEqual(ind['supply_coverage_pct'], round(3 / ind['demand_units'] * 100, 1))
        Building.objects.filter(id=1).update(vacant=True)
        ind = _build_indicators(self._data('neighborhood', self.hood.neighborhoodName))
        self.assertEqual(ind['usable_units'], 0)

    def test_district_counts_its_dwellings(self):
        data = self._data('district', self.hood.district.districtName)
        self.assertEqual(data['supply_demand']['supply_units'], 3)

    def test_pure_helper(self):
        from housing.calculations.indicators import supply_demand_from_dwellings
        sd = supply_demand_from_dwellings(1_579, 3_200, 2.0)
        self.assertEqual((sd['demand_units'], sd['deficit'], sd['deficit_pct']), (1_600, 21, 1.3))
        self.assertEqual(supply_demand_from_dwellings(10, None, 2.0)['demand_units'], 0)


class ObservedPopulationTests(TestCase):
    """The observed population (CBS_HouseholdPopulationObserved) fills the years before the forecast."""

    def setUp(self):
        self.city = make_neighborhood().district.city

    def test_observed_population_gives_an_average_in_either_import_order(self):
        # population first (observed import), households after
        HouseholdSize.objects.update_or_create(city=self.city, year=2018, defaults={"population": 150_000})
        row, _ = HouseholdSize.objects.update_or_create(city=self.city, year=2018, defaults={"households": 75_000})
        row.refresh_from_db()
        self.assertAlmostEqual(row.average_size, 2.0)
        # households first, population after
        HouseholdSize.objects.update_or_create(city=self.city, year=2019, defaults={"households": 60_000})
        row, _ = HouseholdSize.objects.update_or_create(city=self.city, year=2019, defaults={"population": 150_000})
        row.refresh_from_db()
        self.assertAlmostEqual(row.average_size, 2.5)

    def test_the_forecast_wins_where_both_exist(self):
        PopulationProjection.objects.create(city=self.city, year=2023, population=120_000)
        row, _ = HouseholdSize.objects.update_or_create(city=self.city, year=2023, defaults={"households": 60_000})
        row, _ = HouseholdSize.objects.update_or_create(city=self.city, year=2023, defaults={"population": 90_000})
        row.refresh_from_db()
        self.assertEqual(row.population, 120_000)

    def test_catalog_entry_is_limited_to_the_years_before_the_forecast(self):
        from importer.external_catalog import CATALOG_BY_KEY
        entry = CATALOG_BY_KEY["CBS_HouseholdPopulationObserved"]
        self.assertEqual(entry["target_model"], "housing.HouseholdSize")
        self.assertIn("startswith(Perioden,'2022')", entry["params"]["filter"])
        self.assertNotIn("startswith(Perioden,'2023')", entry["params"]["filter"])


class DashboardYearResidentsTests(TestCase):
    """Dashboard residents follow the dashboard year; the stored value stays the latest size."""

    def setUp(self):
        from administrative.models import Neighborhood
        self.hood = make_neighborhood()
        self.city = self.hood.district.city
        self.building = Building.objects.create(
            id=1, buildingType="residential", geom=make_polygon(257000.0, 470000.0, 20))
        HouseholdSize.objects.create(city=self.city, year=2020, population=100_000, households=40_000)   # 2.5
        HouseholdSize.objects.create(city=self.city, year=2025, population=100_000, households=50_000)   # 2.0
        for i in range(4):
            Property.objects.create(name="p", grossArea=80, usageFunction=["Residential function"],
                                    geom=Point(257000.0 + i, 470000.0, srid=settings.COORDINATE_SYSTEM))

    def test_residents_use_the_size_of_the_year(self):
        from housing.calculations.indicators import calculate_dwellings
        self.assertEqual(calculate_dwellings(self.city)['estimated_residents'], 8)        # stored: latest 2.0
        self.assertEqual(calculate_dwellings(self.city, 2020)['estimated_residents'], 10)  # 4 x 2.5
        self.assertEqual(calculate_dwellings(self.city, 2030)['estimated_residents'], 8)   # carried forward

    def test_household_size_reports_when_it_is_carried(self):
        from housing.calculations.indicators import calculate_household_size
        self.assertFalse(calculate_household_size(self.city, 2025)['carried'])
        self.assertTrue(calculate_household_size(self.city, 2030)['carried'])


class PopulationCoverageTests(TestCase):
    """The panel's inhabitants line says when it only covers the imported neighborhoods."""

    def setUp(self):
        self.hood = make_neighborhood()
        self.city = self.hood.district.city
        type(self.city).objects.filter(pk=self.city.pk).update(currentPopulation=60_000)
        self.city.refresh_from_db()

    def test_partial_when_the_shown_population_is_below_the_cbs_figure(self):
        from housing.calculations.indicators import calculate_population_coverage
        HouseholdSize.objects.create(city=self.city, year=2025, population=100_000, households=50_000)
        note = calculate_population_coverage(self.city, 60_000, 2025)
        self.assertEqual(note, {'partial': True, 'cbs_population': 100_000, 'share_pct': 60})

    def test_complete_figures_and_sub_city_units_get_no_note(self):
        from housing.calculations.indicators import calculate_population_coverage
        HouseholdSize.objects.create(city=self.city, year=2025, population=100_000, households=50_000)
        self.assertFalse(calculate_population_coverage(self.city, 100_000, 2025)['partial'])
        self.assertFalse(calculate_population_coverage(self.hood, 60_000, 2025)['partial'])

    def test_no_cbs_figure_no_note(self):
        from housing.calculations.indicators import calculate_population_coverage
        self.assertFalse(calculate_population_coverage(self.city, 60_000, 2025)['partial'])
