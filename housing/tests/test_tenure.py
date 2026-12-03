"""
Tenure and rent: the random draw of the rented dwellings from the CBS rental share (PC6 area, else the
neighborhood), the CBS rent per municipality, and the staff endpoint.
"""
import random
from unittest import mock
from collections import Counter

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.gis.geos import Point
from django.test import Client, SimpleTestCase, TestCase
from django.urls import reverse

from administrative.models import Postcode6
from builtup.models import Building, Property
from watersupply.tests.factories import make_city, make_neighborhood, make_polygon

from housing.calculations import chain, tenure
from housing.models import NeighborhoodSocialProfile, RentLevel, Rentals, TenureIncome

SRID = settings.COORDINATE_SYSTEM
DWELLING = ["Residential function"]


class TenureEquationTests(SimpleTestCase):

    def test_rent_is_the_total_housing_cost_minus_the_ancillary_cost(self):
        self.assertEqual(chain.rent_from_housing_cost(733, 223), 510)   # Enschede 2024, CBS 85950NED
        self.assertIsNone(chain.rent_from_housing_cost(None, 223))
        self.assertIsNone(chain.rent_from_housing_cost(200, 223))

    def test_mean_rent_and_corporation_share_weigh_by_households(self):
        self.assertEqual(chain.mean_rent(400.0, 3, 1000.0, 1), 550.0)
        self.assertEqual(chain.mean_rent(400.0, None, None, None), 400.0)
        self.assertIsNone(chain.mean_rent(None, 3, None, 1))
        self.assertEqual(chain.corporation_share_pct(3, 1), 75.0)
        self.assertIsNone(chain.corporation_share_pct(3, None))
        self.assertIsNone(chain.corporation_share_pct(0, 0))

    def test_rent_terms(self):
        self.assertEqual(chain.rent_terms(1000.0, 240000.0), (12000.0, 20.0))
        self.assertEqual(chain.rent_terms(1000.0, None), (12000.0, 0))

    def test_rented_count_follows_the_share_and_rounds_without_bias(self):
        rng = random.Random(0)
        self.assertEqual(chain.rented_count(10, 40.0, rng), 4)
        self.assertEqual(chain.rented_count(10, 0.0, rng), 0)
        self.assertEqual(chain.rented_count(10, 100.0, rng), 10)
        self.assertEqual(chain.rented_count(10, None, rng), 0)
        total = sum(chain.rented_count(3, 50.0, random.Random(i)) for i in range(2000))   # 1.5 expected each
        self.assertAlmostEqual(total / 2000, 1.5, delta=0.1)

    def test_the_draw_is_reproducible_and_a_subset_of_the_dwellings(self):
        pks = list(range(100, 140))
        first = chain.draw_rented(pks, 25.0, 1, "pc6:7511AA")
        self.assertEqual(first, chain.draw_rented(list(reversed(pks)), 25.0, 1, "pc6:7511AA"))
        self.assertEqual(len(first), 10)
        self.assertTrue(set(first) <= set(pks))
        self.assertNotEqual(first, chain.draw_rented(pks, 25.0, 2, "pc6:7511AA"))   # another seed, another draw


class RentLevelTests(TestCase):

    def test_save_derives_the_rent(self):
        city = make_city(id=153, cityName="Enschede", geom=make_polygon(257000.0, 470000.0, 2000))
        level = RentLevel.objects.create(city=city, year=2024, corpTotalCost_EUR=652, corpAncillaryCost_EUR=220, corpHouseholds=24300,
                                         privateTotalCost_EUR=1015, privateAncillaryCost_EUR=234, privateHouseholds=7000)
        self.assertEqual((level.corpRent, level.privateRent), (432, 781))      # Enschede 2024, CBS 85950NED
        self.assertAlmostEqual(level.monthlyRent, (432 * 24300 + 781 * 7000) / 31300)
        self.assertAlmostEqual(level.corpShare_pct, 100 * 24300 / 31300)
        level = RentLevel.objects.get(pk=level.pk)
        level.privateTotalCost_EUR = 1100
        level.save(update_fields=["privateTotalCost_EUR"])   # what update_or_create() does
        self.assertEqual(RentLevel.objects.get(pk=level.pk).privateRent, 866)


class TenureAssignmentTests(TestCase):

    def setUp(self):
        self.city = make_city(id=153, cityName="Enschede", geom=make_polygon(257000.0, 470000.0, 2000))
        self.hood = make_neighborhood(id="BU01530101", city=self.city, geom=make_polygon(257000.0, 470000.0, 1000))
        self.building = Building.objects.create(id=1, buildingType="residential", usageFunction=DWELLING,
                                                geom=make_polygon(257000.0, 470000.0, 30))
        RentLevel.objects.create(city=self.city, year=2023, corpTotalCost_EUR=600, corpAncillaryCost_EUR=200, corpHouseholds=1000,
                                 privateTotalCost_EUR=900, privateAncillaryCost_EUR=200, privateHouseholds=1000)
        # 2024: half of the tenants rent from a corporation (rent 400), half from another landlord (rent 800)
        RentLevel.objects.create(city=self.city, year=2024, corpTotalCost_EUR=620, corpAncillaryCost_EUR=220, corpHouseholds=1000,
                                 privateTotalCost_EUR=1020, privateAncillaryCost_EUR=220, privateHouseholds=1000)
        Postcode6.objects.create(code="7511AA", dataYear=2023, rental_pct=40.0, geom=make_polygon(257000.0, 470000.0, 100))
        self.pc6 = [self._dwelling(i, "7511 AA") for i in range(10)]   # the BAG postcode comes with a space
        self.hood_only = [self._dwelling(20 + i, "7511AZ") for i in range(10)]   # no PC6 area: neighborhood share
        NeighborhoodSocialProfile.objects.create(neighborhood=self.hood, rentalHousing_pct=20.0, geom=self.hood.geom)

    def _dwelling(self, i, postal_code, usage=DWELLING):
        return Property.objects.create(name="p", grossArea=90.0, usageFunction=usage, postalCode=postal_code,
                                       building=self.building, geom=Point(257000.0 + i, 470000.0, srid=SRID)).pk

    def rented(self, pks):
        return set(Rentals.objects.filter(property_id__in=pks).values_list("property_id", flat=True))

    def test_the_rented_dwellings_follow_the_share_of_their_area(self):
        result = tenure.assign_tenure()
        self.assertEqual(len(self.rented(self.pc6)), 4)          # 40 % of 10
        self.assertEqual(len(self.rented(self.hood_only)), 2)    # 20 % of 10, the neighborhood share
        self.assertEqual((result["dwellings"], result["rented"], result["owner"]), (20, 6, 14))

    def test_a_rented_dwelling_gets_the_newest_cbs_rent_of_its_landlord_type_and_the_method(self):
        tenure.assign_tenure(seed=7)
        rows = list(Rentals.objects.all())
        self.assertTrue({(r.landlord, r.monthlyRent) for r in rows} <= {("corporation", 400.0), ("private", 800.0)})
        self.assertTrue(all(r.annualRent == r.monthlyRent * 12 and r.generated for r in rows))
        row = Rentals.objects.filter(property_id__in=self.pc6).first()
        self.assertIn("PC6 rental share 2023", row.method)
        self.assertIn("85950NED 2024", row.method)
        self.assertIn("seed 7", row.method)

    def test_the_landlord_types_follow_the_corporation_share_of_the_municipality(self):
        level = RentLevel.objects.get(year=2024)
        level.corpHouseholds = 3000                                        # 75 % of the tenants rent from a corporation
        level.save()
        landlords = Counter()
        for seed in range(30):
            tenure.assign_tenure(seed=seed)
            landlords.update(Rentals.objects.values_list("landlord", flat=True))
        self.assertAlmostEqual(landlords["corporation"] / sum(landlords.values()), 0.75, delta=0.06)

    def test_without_household_counts_every_rental_gets_the_mean_rent_of_all_tenants(self):
        level = RentLevel.objects.get(year=2024)
        level.corpHouseholds = None
        level.save()                                                  # the mean of all tenants: (400 + 800) / 2
        tenure.assign_tenure()
        self.assertEqual({(r.landlord, r.monthlyRent) for r in Rentals.objects.all()}, {("", 600.0)})

    def test_a_rerun_with_the_same_seed_gives_the_same_dwellings_and_no_duplicates(self):
        tenure.assign_tenure()
        first = self.rented(self.pc6 + self.hood_only)
        tenure.assign_tenure()
        self.assertEqual(self.rented(self.pc6 + self.hood_only), first)
        self.assertEqual(Rentals.objects.count(), 6)

    def test_another_seed_replaces_the_draw(self):
        tenure.assign_tenure(seed=1)
        first = self.rented(self.pc6)
        tenure.assign_tenure(seed=2)
        self.assertEqual(Rentals.objects.count(), 6)
        self.assertNotEqual(self.rented(self.pc6), first)

    def test_dwellings_without_any_share_and_other_functions_are_left_alone(self):
        NeighborhoodSocialProfile.objects.all().delete()           # the neighborhood has no share either
        shop = self._dwelling(11, "7511AA", usage=["Retail function"])
        result = tenure.assign_tenure()
        self.assertEqual(result["no_share"], 10)                   # the dwellings of the area without a PC6 share
        self.assertEqual(self.rented(self.hood_only + [shop]), set())
        self.assertEqual(len(self.rented(self.pc6)), 4)

    def test_a_rental_entered_by_hand_is_kept_and_not_drawn_again(self):
        pk = self.pc6[0]
        Rentals.objects.create(property_id=pk, monthlyRent=900.0)
        tenure.assign_tenure()
        self.assertEqual(Rentals.objects.get(property_id=pk).monthlyRent, 900.0)
        self.assertEqual(Rentals.objects.filter(property_id=pk).count(), 1)

    def test_the_price_to_rent_ratio_uses_the_sale_price_like_save(self):
        Property.objects.filter(pk__in=self.pc6).update(salePrice_EUR=306000.0)
        tenure.assign_tenure()
        row = Rentals.objects.filter(property_id__in=self.pc6).first()
        self.assertEqual(row.priceToRentRatio, 306000.0 / row.annualRent)

    def test_without_a_cbs_rent_the_rented_dwellings_are_counted_but_get_no_row(self):
        RentLevel.objects.all().delete()
        result = tenure.assign_tenure()
        self.assertEqual((result["rented"], result["no_rent"]), (0, 6))
        self.assertEqual(Rentals.objects.count(), 0)

    def test_a_run_can_be_limited_to_one_city(self):
        other = make_city(id=999, cityName="Elsewhere", geom=make_polygon(0.0, 0.0, 10))
        self.assertEqual(tenure.assign_tenure(city_id=other.pk)["dwellings"], 0)
        self.assertEqual(Rentals.objects.count(), 0)


class TenureEndpointTests(TestCase):

    def setUp(self):
        self.url = reverse("housing:tenure_assign")

    def test_only_staff_can_assign(self):
        self.assertEqual(Client().post(self.url).status_code, 403)
        user = get_user_model().objects.create_user("u", password="x")
        client = Client()
        client.force_login(user)
        self.assertEqual(client.post(self.url).status_code, 403)

    def test_staff_gets_the_summary(self):
        user = get_user_model().objects.create_user("s", password="x", is_staff=True)
        client = Client()
        client.force_login(user)
        response = client.post(self.url, {"seed": "3"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["seed"], 3)
        self.assertEqual(client.post(self.url, {"seed": "x"}).status_code, 400)


class AffordabilityBase(TestCase):
    """A neighborhood with a building and a typed-rent affordability record."""

    def setUp(self):
        from housing.models import HousingAffordability

        self.city = make_city(id=153, cityName="Enschede", geom=make_polygon(257000.0, 470000.0, 2000))
        self.hood = make_neighborhood(id="BU01530101", city=self.city, geom=make_polygon(257000.0, 470000.0, 1000))
        self.building = Building.objects.create(id=1, buildingType="residential", usageFunction=DWELLING,
                                                geom=make_polygon(257000.0, 470000.0, 30))
        self.record = HousingAffordability.objects.create(
            neighborhood=self.hood, year=2024, medianIncome=36000.0, medianExpenditure=20000.0, medianRent=1200.0,
            medianMortgage=0.0, medianHousePrice=300000.0, medianDisposableIncome=0.0, affordabilityIndex=0.0)

    def rental(self, i, rent):
        prop = Property.objects.create(name="p", grossArea=90.0, usageFunction=DWELLING, building=self.building,
                                       geom=Point(257000.0 + i % 29, 470000.0 + i // 29, srid=SRID))
        return Rentals.objects.create(property=prop, monthlyRent=rent)


class AffordabilityRentTests(AffordabilityBase):
    """Rent -> Income_Expenses: the burden uses the median of the neighborhood's stored rentals."""

    def test_the_median_function(self):
        self.assertEqual(chain.median([3, 1, 2]), 2)
        self.assertEqual(chain.median([1, 2, 3, 10]), 2.5)
        self.assertIsNone(chain.median([]))

    def test_the_rent_comes_from_the_rentals_only_from_the_minimum_and_else_from_the_input(self):
        rents = [500.0] * chain.MIN_RENTALS_FOR_MEDIAN
        self.assertEqual(chain.affordability_rent(rents, 1200.0), (500.0, chain.RENT_FROM_RENTALS))
        self.assertEqual(chain.affordability_rent(rents[:-1], 1200.0), (1200.0, chain.RENT_FROM_INPUT))
        self.assertEqual(chain.affordability_rent([], None), (None, None))
        self.assertEqual(chain.affordability_rent([None, -5.0] + rents[:-1], 1200.0)[1], chain.RENT_FROM_INPUT)

    def test_few_rentals_keep_the_typed_rent(self):
        self.rental(0, 400.0)
        self.record.save()
        self.record.refresh_from_db()
        self.assertEqual((self.record.rentUsed, self.record.rentSource), (1200.0, chain.RENT_FROM_INPUT))
        self.assertEqual(self.record.housingCostBurden_pct, 40.0)             # 12 x 1 200 / 36 000

    def test_the_median_of_enough_rentals_replaces_it_and_a_saved_rental_refreshes_the_record(self):
        for i in range(chain.MIN_RENTALS_FOR_MEDIAN - 1):
            self.rental(i, 600.0)
        self.record.refresh_from_db()
        self.assertEqual(self.record.rentSource, chain.RENT_FROM_INPUT)       # below the minimum: the typed rent
        self.rental(99, 600.0)                                                # the receiver re-derives the record
        self.record.refresh_from_db()
        self.assertEqual((self.record.rentUsed, self.record.rentSource), (600.0, chain.RENT_FROM_RENTALS))
        self.assertEqual(self.record.medianRent, 1200.0)                      # the input is kept
        self.assertEqual(self.record.housingCostBurden_pct, 20.0)             # 12 x 600 / 36 000
        self.assertEqual(self.record.affordabilityStressLevel, "low")

    def test_the_assignment_refreshes_the_affordability(self):
        city_rent = RentLevel.objects.create(city=self.city, year=2024, corpTotalCost_EUR=820, corpAncillaryCost_EUR=220, corpHouseholds=1000,
                                             privateTotalCost_EUR=820, privateAncillaryCost_EUR=220, privateHouseholds=0)
        Postcode6.objects.create(code="7511AA", dataYear=2023, rental_pct=100.0, geom=make_polygon(257000.0, 470000.0, 100))
        for i in range(chain.MIN_RENTALS_FOR_MEDIAN):
            Property.objects.create(name="p", grossArea=90.0, usageFunction=DWELLING, postalCode="7511AA", building=self.building,
                                    geom=Point(257000.0 + i % 29, 470000.0 + i // 29, srid=SRID))
        tenure.assign_tenure()
        self.record.refresh_from_db()
        self.assertEqual((self.record.rentUsed, self.record.rentSource), (600.0, chain.RENT_FROM_RENTALS))
        self.assertEqual(city_rent.corpRent, 600.0)


class TenureSplitTests(SimpleTestCase):

    def test_implied_income_is_net_cost_over_woonquote(self):
        self.assertAlmostEqual(chain.implied_income(510.0, 29.3), 12 * 510 / 0.293)     # Enschede tenants 2024
        self.assertIsNone(chain.implied_income(510.0, None))
        self.assertIsNone(chain.implied_income(510.0, 0))

    def test_the_factors_redistribute_the_median_income_at_the_rental_share(self):
        renters, owners = chain.tenure_income_factors(20000.0, 40000.0, 30000.0, 50.0)
        self.assertAlmostEqual(0.5 * renters + 0.5 * owners, 1.0)
        self.assertAlmostEqual(owners / renters, 2.0)                                    # the CBS ratio is kept
        renters, owners = chain.tenure_income_factors(20000.0, 40000.0, 30000.0, 80.0)
        self.assertAlmostEqual(0.8 * renters + 0.2 * owners, 1.0)
        self.assertIsNone(chain.tenure_income_factors(None, 40000.0, 30000.0, 50.0))

    def test_burdens_use_each_groups_income_and_combine_by_rental_share(self):
        factors = chain.tenure_income_factors(20000.0, 40000.0, 30000.0, 50.0)           # renters 2/3, owners 4/3
        renter, owner, combined = chain.tenure_burdens(800.0, 1200.0, 36000.0, 50.0, factors)
        self.assertAlmostEqual(renter, 12 * 800 / (36000 * 2 / 3))                       # 40 %
        self.assertAlmostEqual(owner, 12 * 1200 / (36000 * 4 / 3))                       # 30 %
        self.assertAlmostEqual(combined, 0.35)
        self.assertEqual(chain.tenure_burdens(800.0, None, 36000.0, 50.0, factors)[2], None)   # no mortgage: no combined
        self.assertEqual(chain.tenure_burdens(800.0, 1200.0, 36000.0, 50.0, None), (None, None, None))


class AffordabilitySplitTests(AffordabilityBase):
    """HousingAffordability.save() with the CBS incomes of renters and owners."""

    def setUp(self):
        from housing.models import NeighborhoodSocialProfile, TenureIncome

        super().setUp()
        self.record.delete()
        NeighborhoodSocialProfile.objects.create(neighborhood=self.hood, rentalHousing_pct=50.0, geom=self.hood.geom)
        # implied disposable incomes (EUR/year): renters 20 000, owners 40 000, all 30 000
        TenureIncome.objects.create(city=self.city, year=2024, allNetCost_EUR=500.0, allWoonquote_pct=20.0,
                                    ownerNetCost_EUR=1000.0, ownerWoonquote_pct=30.0, renterNetCost_EUR=500.0, renterWoonquote_pct=30.0)

    def make(self, mortgage):
        from housing.models import HousingAffordability

        return HousingAffordability.objects.create(
            neighborhood=self.hood, year=2024, medianIncome=36000.0, medianExpenditure=20000.0, medianRent=800.0,
            medianMortgage=mortgage, medianHousePrice=300000.0, medianDisposableIncome=0.0, affordabilityIndex=0.0)

    def test_the_model_derives_the_implied_incomes(self):
        from housing.models import TenureIncome

        row = TenureIncome.objects.get()
        self.assertAlmostEqual(row.renterIncome_EUR, 12 * 500 / 0.30)
        self.assertAlmostEqual(row.ownerIncome_EUR, 12 * 1000 / 0.30)
        self.assertAlmostEqual(row.allIncome_EUR, 12 * 500 / 0.20)

    def test_the_stored_burdens_follow_the_split(self):
        record = self.make(mortgage=1200.0)
        # the ratios: renters 20 000 / 30 000, owners 40 000 / 30 000 -> as in the equation test above
        self.assertEqual(record.burdenMethod, chain.TENURE_BURDEN_METHOD)
        self.assertEqual((record.renterBurden_pct, record.ownerBurden_pct), (40.0, 30.0))   # 9 600 / 24 000, 14 400 / 48 000
        self.assertEqual(record.housingCostBurden_pct, 35.0)                              # the mean at 50 % rented
        self.assertEqual(record.affordabilityStressLevel, "moderate")

    def test_without_a_mortgage_the_blended_burden_is_kept(self):
        record = self.make(mortgage=0.0)
        self.assertIsNone(record.ownerBurden_pct)
        self.assertTrue(record.burdenMethod.startswith("blended"))
        self.assertEqual(record.housingCostBurden_pct, 26.67)                             # 12 x 800 / 36 000

    def test_without_tenure_incomes_the_blended_burden_is_kept(self):
        from housing.models import TenureIncome

        TenureIncome.objects.all().delete()
        record = self.make(mortgage=1200.0)
        self.assertIsNone(record.renterBurden_pct)
        self.assertTrue(record.burdenMethod.startswith("blended"))


class WoonlastenImportTests(TestCase):
    """One CBS table (85950NED), one import: RentLevel and TenureIncome."""

    def rows(self):
        def row(group, households, total, ancillary, net, quote, region="GM0153"):
            return {"RegioS": region, "Perioden": "2024JJ00", "EigenaarHuurder": group, "AantalHuishoudens_1": households,
                    "TotaleWoonlasten_2": total, "BijkomendeWoonlasten_4": ancillary, "NettoWoonlasten_3": net, "Woonquote_5": quote}
        return [row("A047047", 24.3, 652, 220, 432, 27.8), row("A047048", 7.0, 1015, 234, 780, 34.5),
                row("T001096", 66.6, 847, 245, 601, 24.1), row("A025403", 35.4, 947, 265, 682, 19.6),
                row("A025404", 31.2, 733, 223, 510, 29.3), row("A025404", 5.0, 700, 200, 500, 30.0, region="GM9999"),
                row("A099999", 1.0, 1, 1, 1, 1)]

    def test_one_import_fills_both_models_for_the_stored_cities_only(self):
        from importer import cbs_woonlasten

        make_city(id=153, cityName="Enschede", geom=make_polygon(257000.0, 470000.0, 2000))
        response = mock.Mock()
        response.raise_for_status = mock.Mock()
        response.json = mock.Mock(side_effect=lambda: {"value": self.rows()})
        with mock.patch("importer.cbs_woonlasten.requests.get", return_value=response) as get:
            result = cbs_woonlasten.fetch({})
        self.assertEqual(result.status, "success")
        self.assertEqual(get.call_count, len(cbs_woonlasten.GROUPS))          # one request per group, one import
        rent, tenure = RentLevel.objects.get(city_id=153, year=2024), TenureIncome.objects.get(city_id=153, year=2024)
        self.assertEqual((rent.corpRent, rent.privateRent, rent.corpHouseholds), (432, 781, 24300))
        self.assertAlmostEqual(tenure.renterIncome_EUR, 12 * 510 / 0.293)
        self.assertEqual(RentLevel.objects.count(), 1)                          # the other city is not stored
