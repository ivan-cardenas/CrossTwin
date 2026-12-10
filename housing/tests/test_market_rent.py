"""
Pararius asking rent per m2 (Flourish chart) -> MarketRent, and its use for the private rentals of the tenure draw.
"""
import json
from unittest import mock

from django.conf import settings
from django.contrib.gis.geos import Point
from django.test import SimpleTestCase, TestCase

from administrative.models import Postcode6
from builtup.models import Building, Property
from importer import pararius_rent
from watersupply.tests.factories import make_city, make_neighborhood, make_polygon

from housing.calculations import chain, tenure
from housing.models import MarketRent, RentLevel, Rentals

SRID = settings.COORDINATE_SYSTEM
DWELLING = ["Residential function"]


def embed(names, table):
    """A minimal Flourish embed page: the data variables the chart writes into the page."""
    rows = [{"label": label, "metadata": [], "value": values} for label, values in table]
    return ("<script>var _Flourish_data_column_names = " + json.dumps({"data": {"label": "year_quarter", "value": names}}) +
            ", _Flourish_data_metadata = {}, _Flourish_data = " + json.dumps({"data": rows}) + ", x = 1;</script>")


PAGE = embed(["National", "Enschede", "Den Bosch", "Zwolle", "Zwolle"],
             [("Q2 2026", ["€20.94", "€15.90", "€19.10", "€14.30", "€14.30"]),
              ("Q3 2026", ["�20.92", "�15.98", "�19.20", "�14.32", "�14.32"]),
              ("Notes", ["x"] * 5)])


class ParseTests(SimpleTestCase):

    def test_the_table_is_read_per_city_and_quarter_with_the_first_duplicate_column(self):
        rows = pararius_rent.parse_embed(PAGE)
        self.assertEqual(len(rows), 8)                                   # 4 regions x 2 quarters, Zwolle once
        self.assertIn(("Enschede", 2026, 3, 15.98), rows)                # a garbled currency sign is ignored
        self.assertIn(("National", 2026, 2, 20.94), rows)
        self.assertEqual(len([r for r in rows if r[0] == "Zwolle"]), 2)

    def test_a_page_without_a_table_is_an_error(self):
        with self.assertRaises(ValueError):
            pararius_rent.parse_embed("<html>moved</html>")

    def test_values_outside_the_plausible_range_are_dropped(self):
        rows = pararius_rent.parse_embed(embed(["Enschede"], [("Q1 2026", ["€1598"]), ("Q2 2026", ["€15.98"])]))
        self.assertEqual(rows, [("Enschede", 2026, 2, 15.98)])

    def test_names_match_the_municipalities_with_aliases(self):
        cities = {153: "Enschede", 164: "Hengelo (O)", 203: "'s-Gravenhage", 1: "'s-Hertogenbosch", 2: "Haarlemmermeer"}
        matched = pararius_rent.match_cities(["Enschede", "The Hague", "Den Bosch", "Hoofddorp", "National", "Utrecht"], cities)
        self.assertEqual(matched, {"Enschede": 153, "The Hague": 203, "Den Bosch": 1, "Hoofddorp": 2})
        self.assertEqual(pararius_rent.normalise("Hengelo (O)"), "hengelo")


class ImportTests(TestCase):

    def setUp(self):
        self.city = make_city(id=153, cityName="Enschede", geom=make_polygon(257000.0, 470000.0, 2000))

    def run_import(self):
        response = mock.Mock(content=PAGE.encode("utf-8"))
        response.raise_for_status = mock.Mock()
        with mock.patch("importer.pararius_rent.requests.get", return_value=response):
            return pararius_rent.fetch({"url": pararius_rent.EMBED_URL})

    def test_every_region_and_quarter_is_stored_and_a_rerun_updates(self):
        result = self.run_import()
        self.assertEqual(result.status, "success")
        self.assertEqual(MarketRent.objects.count(), 8)
        row = MarketRent.objects.get(region="Enschede", year=2026, quarter=3)
        self.assertEqual((row.city_id, row.rent_EUR_per_sqm, row.source), (153, 15.98, "Pararius"))
        self.assertIsNone(MarketRent.objects.get(region="National", year=2026, quarter=3).city_id)
        self.assertIsNone(MarketRent.objects.get(region="Den Bosch", year=2026, quarter=3).city_id)   # not an imported city
        self.assertIn("Den Bosch", result.message)
        self.run_import()
        self.assertEqual(MarketRent.objects.count(), 8)


class MarketRentTenureTests(TestCase):

    def setUp(self):
        self.city = make_city(id=153, cityName="Enschede", geom=make_polygon(257000.0, 470000.0, 2000))
        make_neighborhood(id="BU01530101", city=self.city, geom=make_polygon(257000.0, 470000.0, 1000))
        self.building = Building.objects.create(id=1, buildingType="residential", usageFunction=DWELLING,
                                                geom=make_polygon(257000.0, 470000.0, 30))
        Postcode6.objects.create(code="7511AA", dataYear=2023, rental_pct=100.0, geom=make_polygon(257000.0, 470000.0, 100))
        # every tenant rents from another landlord: private rent 800, corporation rent 400
        RentLevel.objects.create(city=self.city, year=2024, corpTotalCost_EUR=620, corpAncillaryCost_EUR=220, corpHouseholds=0,
                                 privateTotalCost_EUR=1020, privateAncillaryCost_EUR=220, privateHouseholds=1000)
        self.pks = [Property.objects.create(name="p", grossArea=90.0, livingArea=80.0 if i == 0 else None, usageFunction=DWELLING,
                                            postalCode="7511AA", building=self.building,
                                            geom=Point(257000.0 + i, 470000.0, srid=SRID)).pk for i in range(5)]

    def test_the_equation(self):
        self.assertEqual(chain.market_rent(16.0, 80.0), 1280.0)
        self.assertIsNone(chain.market_rent(None, 80.0))
        self.assertIsNone(chain.market_rent(16.0, 0))

    def test_a_private_rental_pays_the_newest_asking_rent_per_m2_times_its_area(self):
        MarketRent.objects.create(region="Enschede", city=self.city, year=2026, quarter=2, rent_EUR_per_sqm=10.0)
        MarketRent.objects.create(region="Enschede", city=self.city, year=2026, quarter=3, rent_EUR_per_sqm=16.0)
        result = tenure.assign_tenure()
        self.assertEqual((result["rented"], result["market_rent"]), (5, 5))
        rents = {r.property_id: r for r in Rentals.objects.all()}
        self.assertEqual(rents[self.pks[0]].monthlyRent, 16.0 * 80.0)        # living area first
        self.assertEqual(rents[self.pks[1]].monthlyRent, 16.0 * 90.0)        # else gross area
        self.assertEqual(rents[self.pks[1]].annualRent, 16.0 * 90.0 * 12)
        self.assertIn("Pararius Q3 2026", rents[self.pks[1]].method)
        self.assertIn("seed 1", rents[self.pks[1]].method)

    def test_the_rent_follows_the_modelled_price_of_the_dwelling_relative_to_the_city(self):
        MarketRent.objects.create(region="Enschede", city=self.city, year=2026, quarter=3, rent_EUR_per_sqm=16.0)
        for pk, price in zip(self.pks, [6000.0, 6000.0, 3000.0, 3000.0, 3000.0]):    # mean 4200
            Property.objects.filter(pk=pk).update(modelledPrice_EUR_per_sqm=price)
        tenure.assign_tenure()
        rents = {r.property_id: r for r in Rentals.objects.all()}
        self.assertAlmostEqual(rents[self.pks[1]].monthlyRent, 16.0 * (6000 / 4200) * 90.0)
        self.assertAlmostEqual(rents[self.pks[2]].monthlyRent, 16.0 * (3000 / 4200) * 90.0)
        self.assertIn("modelled price relative to the city", rents[self.pks[1]].method)

    def test_without_an_asking_rent_the_cbs_private_rent_stays(self):
        result = tenure.assign_tenure()
        self.assertEqual(result["market_rent"], 0)
        rents = {r.property_id: r.monthlyRent for r in Rentals.objects.all()}
        self.assertAlmostEqual(sum(rents.values()) / len(rents), 800.0)          # the CBS mean is kept ...
        self.assertAlmostEqual(rents[self.pks[0]] / rents[self.pks[1]], 80.0 / 90.0)   # ... scaled by area (80 m2 living, 90 m2 gross)


class RentCurveTests(SimpleTestCase):
    QUARTERS = [(2021, 1, 10.0), (2021, 2, 10.0), (2021, 3, 10.0), (2021, 4, 10.0),
                (2022, 1, 11.0), (2022, 2, 11.0), (2022, 3, 11.0), (2022, 4, 11.0),
                (2023, 1, 12.1), (2023, 2, 12.1), (2023, 3, 12.1), (2023, 4, 12.1)]
    NATIONAL = [(2021, 15.0), (2022, 16.5), (2023, 18.15), (2024, 19.965)]

    def test_the_annual_series_is_the_mean_of_the_quarters_so_far(self):
        self.assertEqual(chain.annual_rent_series(self.QUARTERS[:6]), [(2021, 10.0), (2022, 11.0)])
        self.assertEqual(chain.annual_rent_series([(2021, 1, None)]), [])

    def test_the_curve_is_rebased_to_2021_and_follows_the_national_growth_after_the_city_series(self):
        city = chain.annual_rent_series(self.QUARTERS)
        curve = chain.rent_curve(city, self.NATIONAL)
        self.assertEqual(curve["base_year"], 2021)
        self.assertEqual(dict(curve["observed"])[2021], 100.0)
        self.assertAlmostEqual(dict(curve["observed"])[2023], 121.0)
        self.assertAlmostEqual(dict(curve["projected"])[2024], 133.1, places=1)   # 121 x the national +10 %
        self.assertEqual(curve["projected"][-1][0], chain.HPI_END_YEAR)
        self.assertEqual(curve["method"], chain.RENT_CURVE_METHOD)

    def test_without_a_city_series_the_national_curve_is_shown_and_without_a_base_year_there_is_none(self):
        self.assertEqual(dict(chain.rent_curve([], self.NATIONAL)["observed"])[2024], 133.1)
        self.assertIsNone(chain.rent_curve([(2022, 11.0), (2023, 12.0)], [(2022, 16.5), (2023, 18.0)]))   # no 2021 value

    def test_the_year_factor_scales_the_newest_quarter_to_the_scenario_year(self):
        curve = chain.rent_curve(chain.annual_rent_series(self.QUARTERS), self.NATIONAL)
        self.assertAlmostEqual(chain.rent_year_factor(curve, 2024, 2023), 1.10)
        self.assertEqual(chain.rent_year_factor(curve, 2023, 2023), 1.0)
        self.assertEqual(chain.rent_year_factor(None, 2024, 2023), 1.0)

    def test_the_relative_rent_factor_is_the_modelled_price_over_the_city_mean(self):
        self.assertEqual(chain.relative_rent_factor(6000.0, 4000.0), 1.5)
        self.assertEqual(chain.relative_rent_factor(None, 4000.0), 1.0)
        self.assertEqual(chain.relative_rent_factor(6000.0, None), 1.0)


class RentDashboardTests(TestCase):

    def setUp(self):
        self.city = make_city(id=153, cityName="Enschede", geom=make_polygon(257000.0, 470000.0, 2000))
        for year, q, value in [(2021, 1, 10.0), (2022, 1, 11.0), (2023, 1, 12.1)]:
            MarketRent.objects.create(region="Enschede", city=self.city, year=year, quarter=q, rent_EUR_per_sqm=value)
        for year, value in [(2021, 15.0), (2022, 16.5), (2023, 18.15)]:
            MarketRent.objects.create(region="National", year=year, quarter=1, rent_EUR_per_sqm=value)

    def test_the_card_values_follow_the_scenario_year(self):
        from housing.calculations import indicators

        history = indicators.calculate_rent_history(self.city)
        now = indicators.rent_at_year(history, 2023)
        later = indicators.rent_at_year(history, 2024)
        self.assertEqual((now["rent_per_sqm"], now["rent_index"], now["rent_projected"], now["rent_quote"]), (12.1, 121.0, False, "Q1 2023"))
        self.assertTrue(later["rent_projected"])
        self.assertGreater(later["rent_per_sqm"], now["rent_per_sqm"])
        geometry, unit = indicators.rent_chart(history, 2023)
        self.assertTrue(geometry["series"])
        self.assertIn("2021 = 100", unit)

    def test_a_unit_without_a_series_has_no_card_values(self):
        from housing.calculations import indicators

        other = make_city(id=999, cityName="Elsewhere", geom=make_polygon(0.0, 0.0, 10))
        history = indicators.calculate_rent_history(other)
        self.assertIsNone(indicators.rent_at_year(history, 2023))
        self.assertEqual(indicators.rent_chart(history, 2023), (None, ''))



class AreaScaledRentTests(TestCase):

    def test_the_equation_keeps_the_group_mean(self):
        areas = [50.0, 100.0, 150.0]
        mean = sum(areas) / 3
        rents = [chain.area_scaled_rent(600.0, a, mean) for a in areas]
        self.assertEqual(rents, [300.0, 600.0, 900.0])
        self.assertAlmostEqual(sum(rents) / 3, 600.0)
        self.assertEqual(chain.area_scaled_rent(600.0, None, mean), 600.0)
        self.assertEqual(chain.area_scaled_rent(600.0, 80.0, 0), 600.0)
        self.assertIsNone(chain.area_scaled_rent(None, 80.0, mean))

    def test_the_cbs_rents_follow_the_area_and_keep_their_mean(self):
        city = make_city(id=153, cityName="Enschede", geom=make_polygon(257000.0, 470000.0, 2000))
        make_neighborhood(id="BU01530101", city=city, geom=make_polygon(257000.0, 470000.0, 1000))
        building = Building.objects.create(id=1, buildingType="residential", usageFunction=DWELLING,
                                           geom=make_polygon(257000.0, 470000.0, 30))
        Postcode6.objects.create(code="7511AA", dataYear=2023, rental_pct=100.0, geom=make_polygon(257000.0, 470000.0, 100))
        RentLevel.objects.create(city=city, year=2024, corpTotalCost_EUR=620, corpAncillaryCost_EUR=220, corpHouseholds=1000,
                                 privateTotalCost_EUR=1020, privateAncillaryCost_EUR=220, privateHouseholds=0)   # all corporation, rent 400
        small, large = [Property.objects.create(name="p", grossArea=area, livingArea=None, usageFunction=DWELLING, postalCode="7511AA",
                                                building=building, geom=Point(257000.0 + i, 470000.0, srid=SRID)).pk
                        for i, area in enumerate([50.0, 150.0])]
        result = tenure.assign_tenure()
        rents = {r.property_id: r for r in Rentals.objects.all()}
        self.assertEqual(result["area_scaled"], 2)
        self.assertEqual((rents[small].monthlyRent, rents[large].monthlyRent), (200.0, 600.0))   # 400 x 50 / 100, 400 x 150 / 100
        self.assertEqual(sum(r.monthlyRent for r in rents.values()) / 2, 400.0)
        self.assertIn("x area / mean area", rents[small].method)


class RentValueTests(TestCase):
    """DAG edge Property -> Rent: a generated rent follows the dwelling's value."""

    def setUp(self):
        self.city = make_city(id=153, cityName="Enschede", geom=make_polygon(257000.0, 470000.0, 2000))
        make_neighborhood(id="BU01530101", city=self.city, geom=make_polygon(257000.0, 470000.0, 1000))
        self.building = Building.objects.create(id=1, buildingType="residential", usageFunction=DWELLING,
                                                geom=make_polygon(257000.0, 470000.0, 30))
        Postcode6.objects.create(code="7511AA", dataYear=2023, rental_pct=100.0, geom=make_polygon(257000.0, 470000.0, 100))
        RentLevel.objects.create(city=self.city, year=2024, corpTotalCost_EUR=620, corpAncillaryCost_EUR=220, corpHouseholds=1000,
                                 privateTotalCost_EUR=1020, privateAncillaryCost_EUR=220, privateHouseholds=0)   # all corporation, rent 400
        self.pks = [Property.objects.create(name="p", grossArea=100.0, usageFunction=DWELLING, postalCode="7511AA",
                                            building=self.building, modelledPrice_EUR_per_sqm=price,
                                            geom=Point(257000.0 + i, 470000.0, srid=SRID)).pk
                    for i, price in enumerate([6000.0, 3000.0])]      # city mean 4500
        tenure.assign_tenure()

    def rents(self):
        return {r.property_id: r.monthlyRent for r in Rentals.objects.all()}

    def test_the_value_factor_and_group_basis_are_pinned(self):
        self.assertAlmostEqual(chain.value_factor(6000.0, 4000.0, 0.33), 1.5 ** 0.33)
        self.assertEqual(chain.value_factor(None, 4000.0, 0.33), 1.0)
        factors = [(1.5, 100.0), (0.5, 100.0)]
        basis = chain.group_rent_basis(400.0, factors)
        self.assertAlmostEqual(sum(basis * f * a for f, a in factors) / 2, 400.0)
        self.assertIsNone(chain.group_rent_basis(400.0, [(1.0, None)]))

    def test_a_corporation_rent_rises_with_value_less_than_proportionally_and_keeps_the_cbs_mean(self):
        rents = self.rents()
        high, low = rents[self.pks[0]], rents[self.pks[1]]
        self.assertGreater(high, low)
        self.assertLess(high / low, 6000.0 / 3000.0)                       # damped (elasticity 0.33)
        self.assertAlmostEqual((high + low) / 2, 400.0)

    def test_the_result_depends_on_the_elasticity_assumption(self):
        ratios = {}
        for eps in (0.2, 0.33, 0.5, 1.0):
            with mock.patch.dict(chain.RENT_VALUE_ELASTICITY, {chain.CORPORATION: eps}):
                Rentals.objects.all().delete()
                tenure.assign_tenure()
                rents = self.rents()
                ratios[eps] = rents[self.pks[0]] / rents[self.pks[1]]
        self.assertEqual(sorted(ratios.values()), [ratios[e] for e in (0.2, 0.33, 0.5, 1.0)])   # stronger link, larger gap
        self.assertAlmostEqual(ratios[1.0], 2.0)

    def test_saving_a_property_moves_its_generated_rent_but_not_an_entered_one(self):
        before = self.rents()[self.pks[1]]
        Property.objects.filter(pk=self.pks[1]).update(modelledPrice_EUR_per_sqm=6000.0)
        Property.objects.get(pk=self.pks[1]).save()
        self.assertGreater(self.rents()[self.pks[1]], before)
        entered = Rentals.objects.get(property_id=self.pks[0])
        entered.generated = False
        entered.save()
        fixed = entered.monthlyRent
        Property.objects.filter(pk=self.pks[0]).update(modelledPrice_EUR_per_sqm=9000.0)
        Property.objects.get(pk=self.pks[0]).save()
        self.assertEqual(self.rents()[self.pks[0]], fixed)

    def test_a_missing_modelled_price_keeps_the_stored_rent(self):
        before = self.rents()[self.pks[1]]
        Property.objects.filter(pk=self.pks[1]).update(modelledPrice_EUR_per_sqm=None)
        Property.objects.get(pk=self.pks[1]).save()
        self.assertEqual(self.rents()[self.pks[1]], before)

    def test_a_fresh_resave_leaves_the_drawn_rent_unchanged(self):
        before = self.rents()
        for rental in Rentals.objects.all():
            rental.save()
        self.assertEqual(self.rents(), before)

    def test_a_deferred_refresh_re_saves_the_rents_once_and_the_affordability_once_per_neighborhood(self):
        from housing import signals
        from housing.models import HousingAffordability

        Property.objects.filter(pk__in=self.pks).update(modelledPrice_EUR_per_sqm=9000.0)     # both rents change
        with mock.patch.object(signals, "_resave", wraps=signals._resave) as resave:
            with signals.deferred_housing_refresh():
                for pk in self.pks:
                    Property.objects.get(pk=pk).save()
                signals._refresh_rents(self.pks)
                self.assertEqual(resave.call_count, 0)
        models = [getattr(call.args[0], "model", None) or type(call.args[0][0]) for call in resave.call_args_list]
        self.assertEqual(models.count(Rentals), 1)
        self.assertEqual(models.count(HousingAffordability), 1)

    def test_an_unrelated_property_save_leaves_the_rent_and_the_affordability_alone(self):
        from housing import signals

        with mock.patch.object(signals, "_resave", wraps=signals._resave) as resave:
            prop = Property.objects.get(pk=self.pks[0])
            prop.name = "renamed"
            prop.save()
        self.assertEqual([c.args[0].model for c in resave.call_args_list if hasattr(c.args[0], "model")], [])

    def test_a_raw_save_and_the_proxy_sender(self):
        from housing import signals
        from housing.models import ResidentialProperty

        with mock.patch.object(signals, "_refresh_rents") as refresh:
            signals.property_rent_saved(Property, Property.objects.get(pk=self.pks[0]), raw=True)
            self.assertEqual(refresh.call_count, 0)
            ResidentialProperty.objects.get(pk=self.pks[0]).save()
            self.assertEqual(refresh.call_count, 1)
