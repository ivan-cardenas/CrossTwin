from django.test import SimpleTestCase

from watersupply.calculations import chain


class HouseholdWaterCostTests(SimpleTestCase):
    def test_known_input(self):
        m3, eur = chain.household_water_cost(120, 2.0, 1.10)
        self.assertAlmostEqual(m3, 87.6)
        self.assertAlmostEqual(eur, 96.36)

    def test_missing_input(self):
        self.assertIsNone(chain.household_water_cost(None, 2.0, 1.1))
        self.assertIsNone(chain.household_water_cost(120, None, 1.1))
        self.assertIsNone(chain.household_water_cost(120, 2.0, None))
