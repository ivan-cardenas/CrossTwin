"""
Tenure and rent: the random draw of the rented dwellings from the CBS rental share (PC6 area, else the
neighborhood), the CBS rent per municipality, and the staff endpoint.
"""
import random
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
from housing.models import NeighborhoodSocialProfile, RentLevel, Rentals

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
