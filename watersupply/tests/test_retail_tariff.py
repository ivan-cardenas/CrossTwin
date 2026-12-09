from django.test import SimpleTestCase

from watersupply.calculations import chain


class MainsLengthTests(SimpleTestCase):
    def test_vitens_mains_per_connection(self):
        # 48 339 km / 2 787 000 connections (Vewin 2024, Vitens area)
        self.assertAlmostEqual(chain.MAINS_M_PER_CONNECTION, 17.3446, places=3)
        self.assertAlmostEqual(chain.NL_MAINS_M_PER_CONNECTION, 13.9877, places=3)   # national, for comparison

    def test_estimate_from_connections(self):
        self.assertAlmostEqual(chain.estimate_mains_km(10_000), 173.446, places=2)
        self.assertEqual(chain.estimate_mains_km(0), 0)
        self.assertIsNone(chain.estimate_mains_km(None))
        self.assertIsNone(chain.estimate_mains_km(-1))

    def test_stored_length_wins_and_new_pipes_add(self):
        self.assertAlmostEqual(chain.mains_km(200.0, 10_000), 200.0)
        self.assertAlmostEqual(chain.mains_km(200.0, 10_000, new_km=5.5), 205.5)

    def test_without_stored_length_the_estimate_is_used(self):
        self.assertAlmostEqual(chain.mains_km(None, 10_000, new_km=1.0), 174.446, places=2)
        self.assertAlmostEqual(chain.mains_km(0, 10_000), 173.446, places=2)

    def test_nothing_known(self):
        self.assertIsNone(chain.mains_km(None, None))


class CapacityChargeTests(SimpleTestCase):
    def test_cost_per_km_2026(self):
        # 56.68 / 1.09 = 52.00 EUR per connection, x 2 787 000 / 48 339 km
        self.assertAlmostEqual(chain.capacity_cost_per_km_EUR_yr(2026), 2998.1, delta=0.5)

    def test_national_density_reproduces_the_published_charge(self):
        km = chain.estimate_mains_km(10_000)
        self.assertAlmostEqual(chain.capacity_charge_EUR_yr(km, 10_000, 2026), 56.68 / 1.09, places=6)
        self.assertAlmostEqual(chain.capacity_charge_EUR_yr(km, 10_000, 2027), 58.53 / 1.09, places=6)

    def test_new_pipes_without_connections_raise_the_charge(self):
        base = chain.capacity_charge_EUR_yr(170.0, 10_000, 2026)
        self.assertGreater(chain.capacity_charge_EUR_yr(180.0, 10_000, 2026), base)

    def test_missing_inputs(self):
        self.assertIsNone(chain.capacity_charge_EUR_yr(None, 10_000, 2026))
        self.assertIsNone(chain.capacity_charge_EUR_yr(170.0, 0, 2026))
        self.assertIsNone(chain.capacity_charge_EUR_yr(170.0, 10_000, 2025))   # no published tariff yet


class PublishedTariffTests(SimpleTestCase):
    def test_years(self):
        self.assertEqual(chain.published_tariff(2026)['volumetric_EUR_m3'], 1.34)
        self.assertEqual(chain.published_tariff(2027)['capacity_EUR_yr'], 58.53)
        self.assertEqual(chain.published_tariff(2030), chain.PUBLISHED_WATER_TARIFF[2027])
        self.assertIsNone(chain.published_tariff(2025))
        self.assertIsNone(chain.published_tariff(None))


class RetailBreakdownTests(SimpleTestCase):
    def test_household_2026(self):
        # 96 m3 a year, well cost 0.40 EUR/m3
        b = chain.retail_tariff_breakdown(0.40, 96, 2026)
        self.assertAlmostEqual(b['production_EUR_yr'], 0.40 / (1 - chain.NON_REVENUE_SHARE) * 96, places=6)
        self.assertAlmostEqual(b['production_EUR_yr'] + b['variable_other_EUR_yr'], 1.34 / 1.09 * 96, places=6)
        self.assertAlmostEqual(b['capacity_EUR_yr'], 56.68 / 1.09, places=6)
        self.assertAlmostEqual(b['bol_EUR_yr'], 0.477 * 96, places=6)
        self.assertTrue(b['bol_known'])
        # the VAT-inclusive water bill is the published tariff exactly: 1.34 x 96 + 56.68
        self.assertAlmostEqual(b['production_EUR_yr'] + b['variable_other_EUR_yr'] + b['capacity_EUR_yr'] + b['vat_EUR_yr'],
                               1.34 * 96 + 56.68, places=6)
        self.assertAlmostEqual(b['total_EUR_yr'], 1.34 * 96 + 56.68 + 0.477 * 96, places=6)   # 231.1
        self.assertAlmostEqual(b['effective_EUR_m3'], b['total_EUR_yr'] / 96)

    def test_2027_bol_unknown_is_not_added(self):
        b = chain.retail_tariff_breakdown(0.40, 96, 2027)
        self.assertFalse(b['bol_known'])
        self.assertEqual(b['bol_EUR_yr'], 0.0)
        self.assertAlmostEqual(b['total_EUR_yr'], 1.38 * 96 + 58.53, places=6)

    def test_no_well_cost_keeps_the_volumetric_tariff_undivided(self):
        b = chain.retail_tariff_breakdown(None, 96, 2026)
        self.assertEqual(b['production_EUR_yr'], 0.0)
        self.assertAlmostEqual(b['variable_other_EUR_yr'], 1.34 / 1.09 * 96, places=6)

    def test_cost_above_the_tariff_leaves_no_remainder(self):
        b = chain.retail_tariff_breakdown(5.0, 96, 2026)
        self.assertEqual(b['variable_other_EUR_yr'], 0.0)
        self.assertAlmostEqual(b['production_EUR_yr'], 1.34 / 1.09 * 96, places=6)   # capped: the bill still equals the tariff

    def test_missing_inputs(self):
        self.assertIsNone(chain.retail_tariff_breakdown(0.40, 96, 2025))
        self.assertIsNone(chain.retail_tariff_breakdown(0.40, None, 2026))


class RetailWaterViewTests(SimpleTestCase):
    """mainMap.views_population._retail_water: the panel's bill from the well cost."""

    def test_bill_in_a_published_year(self):
        from mainMap.views_population import _retail_water

        bill = _retail_water(0.42, 157.1, 2026, {})
        self.assertAlmostEqual(bill['total_EUR_yr'], 1.34 * 157.1 + 56.68 + 0.477 * 157.1, places=6)
        self.assertFalse(bill['projected'])
        self.assertEqual(bill['tariff_year'], 2026)

    def test_earlier_year_is_priced_from_2026_with_the_cpi(self):
        from mainMap.views_population import _retail_water

        cpi = {2025: 100.0, 2026: 102.0}
        bill = _retail_water(0.42, 157.1, 2025, cpi)
        self.assertTrue(bill['projected'])
        self.assertEqual(bill['tariff_year'], 2026)
        self.assertAlmostEqual(bill['total_EUR_yr'], (1.34 * 157.1 + 56.68 + 0.477 * 157.1) * 100 / 102, places=4)

    def test_without_a_well_cost_or_volume(self):
        from mainMap.views_population import _retail_water

        self.assertIsNone(_retail_water(None, 157.1, 2026, {}))
        self.assertIsNone(_retail_water(0.42, None, 2026, {}))


class PassThroughTests(SimpleTestCase):
    """A change in the well cost, the network length or the volume reaches the bill."""

    def test_bill_equals_the_published_tariff_at_the_reference(self):
        b = chain.retail_tariff_breakdown(0.40, 96, 2026, reference_production_EUR_m3=0.40)
        self.assertAlmostEqual(b['total_EUR_yr'], 1.34 * 96 + 56.68 + 0.477 * 96, places=6)

    def test_higher_well_cost_raises_the_bill_by_the_grossed_up_difference(self):
        base = chain.retail_tariff_breakdown(0.40, 96, 2026, reference_production_EUR_m3=0.40)
        dear = chain.retail_tariff_breakdown(0.50, 96, 2026, reference_production_EUR_m3=0.40)
        extra = 0.10 / (1 - chain.NON_REVENUE_SHARE) * 96
        self.assertAlmostEqual(dear['total_EUR_yr'] - base['total_EUR_yr'], extra * (1 + chain.VAT_RATE), places=6)
        self.assertAlmostEqual(dear['variable_other_EUR_yr'], base['variable_other_EUR_yr'], places=6)   # the residual is fixed

    def test_cheaper_wells_lower_the_bill(self):
        base = chain.retail_tariff_breakdown(0.40, 96, 2026, reference_production_EUR_m3=0.40)
        cheap = chain.retail_tariff_breakdown(0.30, 96, 2026, reference_production_EUR_m3=0.40)
        self.assertLess(cheap['total_EUR_yr'], base['total_EUR_yr'])

    def test_volume_scales_the_variable_layers_not_the_fixed_charge(self):
        a = chain.retail_tariff_breakdown(0.40, 96, 2026, 0.40)
        b = chain.retail_tariff_breakdown(0.40, 192, 2026, 0.40)
        self.assertAlmostEqual(b['capacity_EUR_yr'], a['capacity_EUR_yr'])
        self.assertAlmostEqual(b['variable_other_EUR_yr'], 2 * a['variable_other_EUR_yr'])
        self.assertAlmostEqual(b['production_EUR_yr'], 2 * a['production_EUR_yr'])

    def test_capacity_override_follows_the_network(self):
        km = chain.estimate_mains_km(10_000)
        same = chain.capacity_charge_EUR_yr(km, 10_000, 2026)
        longer = chain.capacity_charge_EUR_yr(km + 20, 10_000, 2026)
        b0 = chain.retail_tariff_breakdown(0.40, 96, 2026, 0.40, same)
        b1 = chain.retail_tariff_breakdown(0.40, 96, 2026, 0.40, longer)
        self.assertAlmostEqual(b0['total_EUR_yr'], 1.34 * 96 + 56.68 + 0.477 * 96, places=6)
        self.assertGreater(b1['total_EUR_yr'], b0['total_EUR_yr'])

    def test_published_tariff_year_is_the_nearest_listed(self):
        self.assertEqual(chain.published_tariff_year(2025), 2026)
        self.assertEqual(chain.published_tariff_year(2026), 2026)
        self.assertEqual(chain.published_tariff_year(2030), 2027)


class PanelPassThroughTests(SimpleTestCase):
    def test_well_cost_network_and_year_reach_the_panel_bill(self):
        from mainMap.views_population import _retail_water

        base = _retail_water(0.42, 100, 2026, {}, reference_cost=0.42, mains_km=chain.estimate_mains_km(10_000), connections=10_000)
        self.assertAlmostEqual(base['total_EUR_yr'], 1.34 * 100 + 56.68 + 0.477 * 100, places=4)
        dear = _retail_water(0.60, 100, 2026, {}, 0.42, chain.estimate_mains_km(10_000), 10_000)
        self.assertGreater(dear['total_EUR_yr'], base['total_EUR_yr'])
        longer = _retail_water(0.42, 100, 2026, {}, 0.42, 200.0, 10_000)
        self.assertGreater(longer['total_EUR_yr'], base['total_EUR_yr'])
        later = _retail_water(0.42, 100, 2027, {}, 0.42, chain.estimate_mains_km(10_000), 10_000)
        self.assertAlmostEqual(later['capacity_EUR_yr'], 58.53 / 1.09, places=4)
        self.assertTrue(base['passes_through'])
