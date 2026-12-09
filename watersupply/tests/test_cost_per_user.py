"""
DAG edge NumberUsers -> Water_Tariff_Afford: the overall water supply cost is
divided over the total number of users (OPEX.costPerUser_EUR_yr).
"""
from unittest import mock

from django.conf import settings
from django.contrib.gis.geos import Point
from django.test import SimpleTestCase, TestCase

from builtup.models import Building, Property
from housing.models import HouseholdSize
from importer.batching import deferred_cascades
from watersupply import signals
from watersupply.calculations import chain
from watersupply.models import OPEX, UsersLocation

from .factories import make_neighborhood, make_polygon

RD = settings.COORDINATE_SYSTEM
X, Y = 257000.0, 470000.0


class CostPerUserEquationTests(SimpleTestCase):
    def test_pinned_value(self):
        self.assertEqual(chain.cost_per_user_EUR_yr(600.0, 6), 100.0)

    def test_without_inputs_is_none(self):
        self.assertIsNone(chain.cost_per_user_EUR_yr(None, 6))
        self.assertIsNone(chain.cost_per_user_EUR_yr(600.0, 0))
        self.assertIsNone(chain.cost_per_user_EUR_yr(600.0, None))


class CostPerUserTests(TestCase):
    def setUp(self):
        self.hood = make_neighborhood()
        self.city = self.hood.district.city
        Building.objects.create(id=1, buildingType="residential", geom=make_polygon(X, Y, 450))
        HouseholdSize.objects.create(city=self.city, year=2025, population=100_000, households=50_000)  # 2.0

    def _dwelling(self, x=X, y=Y):
        return Property.objects.create(name="p", grossArea=80, usageFunction=["Residential function"],
                                       geom=Point(x, y, srid=RD))

    def test_cost_is_divided_over_the_users_and_follows_them(self):
        for dx in (-200, 0, 200):
            self._dwelling(X + dx)                      # 3 homes x 2.0 = 6 users
        opex = OPEX.objects.create(year=2025, UnitaryOPEX_EUR_m3=1.0, totalOPEX_EUR=600.0)
        self.assertEqual((opex.users_count, opex.costPerUser_EUR_yr), (6, 100.0))

        self._dwelling(X, Y + 100)                      # a fourth home: 8 users
        opex.refresh_from_db()
        self.assertEqual((opex.users_count, opex.costPerUser_EUR_yr), (8, 75.0))

        Property.objects.filter(pk=Property.objects.latest('pk').pk).first().delete()
        opex.refresh_from_db()
        self.assertEqual(opex.users_count, 6)

    def test_without_users_the_stored_value_is_kept(self):
        opex = OPEX.objects.create(year=2025, UnitaryOPEX_EUR_m3=1.0, totalOPEX_EUR=600.0)
        self.assertIsNone(opex.costPerUser_EUR_yr)
        OPEX.objects.filter(pk=opex.pk).update(costPerUser_EUR_yr=42.0, users_count=14)
        opex.refresh_from_db()
        opex.save()
        self.assertEqual(opex.costPerUser_EUR_yr, 42.0)

    def test_deferred_import_refreshes_the_opex_once(self):
        OPEX.objects.create(year=2025, UnitaryOPEX_EUR_m3=1.0, totalOPEX_EUR=600.0)
        with mock.patch.object(signals, '_resave', wraps=signals._resave) as resave:
            with deferred_cascades():
                for i in range(5):
                    self._dwelling(X - 400 + i * 10, Y + 400)
        refreshed = [obj for call in resave.call_args_list for obj in call.args[0]
                     if isinstance(obj, OPEX)]
        self.assertEqual(len(refreshed), 1)
        self.assertEqual(OPEX.objects.get().users_count,
                         UsersLocation.objects.get(neighborhood=self.hood).usersTotal)
