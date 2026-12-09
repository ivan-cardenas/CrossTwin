from django.test import SimpleTestCase

from housing.calculations import chain


class UnitHousingCostTests(SimpleTestCase):
    def test_household_weighted_mean_of_tenure_weighted_costs(self):
        rows = {1: (900.0, 1300.0, 50.0), 2: (1000.0, None, None), 3: (None, None, None)}
        result = chain.unit_housing_cost(rows, {1: 300, 2: 100, 3: 50})
        # hood 1: 0.5 x 900 + 0.5 x 1300 = 1100; hood 2: rent only 1000; hood 3 has nothing
        self.assertAlmostEqual(result['monthly'], (1100 * 300 + 1000 * 100) / 400)
        self.assertAlmostEqual(result['rent'], (900 * 300 + 1000 * 100) / 400)
        self.assertEqual(result['mortgage'], 1300.0)
        self.assertEqual(result['rental_share'], 50.0)

    def test_none_without_any_cost(self):
        self.assertIsNone(chain.unit_housing_cost({1: (None, 0, None)}, {1: 10}))
        self.assertIsNone(chain.unit_housing_cost({}, {}))


class ChooseTenureTests(SimpleTestCase):
    def test_requested_tenure_with_a_cost_wins(self):
        self.assertEqual(chain.choose_tenure('owner', 900.0, 1300.0, 80.0), 'owner')
        self.assertEqual(chain.choose_tenure('renter', 900.0, 1300.0, 10.0), 'renter')

    def test_default_is_the_majority_tenure(self):
        self.assertEqual(chain.choose_tenure(None, 900.0, 1300.0, 50.0), 'renter')
        self.assertEqual(chain.choose_tenure(None, 900.0, 1300.0, 49.0), 'owner')
        self.assertEqual(chain.choose_tenure('bogus', 900.0, 1300.0, 70.0), 'renter')

    def test_falls_back_to_the_tenure_that_has_a_cost(self):
        self.assertEqual(chain.choose_tenure('owner', 900.0, None, 20.0), 'renter')
        self.assertEqual(chain.choose_tenure(None, None, 1300.0, 90.0), 'owner')
        self.assertEqual(chain.choose_tenure(None, 900.0, 1300.0, None), 'renter')
        self.assertIsNone(chain.choose_tenure('renter', None, 0, 50.0))
