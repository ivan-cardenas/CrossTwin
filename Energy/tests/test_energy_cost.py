from django.test import SimpleTestCase

from Energy.calculations import chain

# CBS 85592NED, 2025, including VAT
TARIFF_2025 = {
    "year": 2025, "gasTransport_EUR_yr": 247.55, "gasFixed_EUR_yr": 89.82, "gasVariable_EUR_m3": 0.6352,
    "gasTax_EUR_m3": 0.69957, "elecTransport_EUR_yr": 467.17, "elecFixed_EUR_yr": 107.99,
    "elecVariable_EUR_kWh": 0.1517, "elecTax_EUR_kWh": 0.12286, "taxReduction_EUR_yr": -635.19,
}


class HouseholdEnergyCostTests(SimpleTestCase):
    def test_known_input(self):
        cost = chain.household_energy_cost(1000, 2500, TARIFF_2025)
        self.assertAlmostEqual(cost["gas"], 337.37 + 1000 * 1.33477, places=2)
        self.assertAlmostEqual(cost["electricity"], 575.16 + 2500 * 0.27456 - 635.19, places=2)
        self.assertAlmostEqual(cost["total"], 2298.51, places=2)

    def test_fixed_gas_charges_only_for_connected_dwellings(self):
        cost = chain.household_energy_cost(1000, 2500, TARIFF_2025, gas_free_pct=50)
        self.assertAlmostEqual(cost["gas"], 337.37 / 2 + 1334.77, places=2)

    def test_total_never_negative_and_missing_inputs(self):
        self.assertEqual(chain.household_energy_cost(0, 100, TARIFF_2025)["total"], 0.0)
        self.assertIsNone(chain.household_energy_cost(None, None, TARIFF_2025))
        self.assertIsNone(chain.household_energy_cost(1000, 2500, None))

    def test_expense_quote(self):
        self.assertAlmostEqual(chain.expense_quote_pct(2000, 40000), 5.0)
        self.assertIsNone(chain.expense_quote_pct(2000, None))


class PumpElectricityPriceTests(SimpleTestCase):
    def test_pump_price_is_contract_price_plus_tax_without_connection_charges(self):
        """DAG edge: Energy_Cost -> Energy_Consumption."""
        self.assertAlmostEqual(chain.pump_electricity_price_EUR_kWh(TARIFF_2025), 0.1517 + 0.12286)

    def test_no_tariff_gives_none(self):
        self.assertIsNone(chain.pump_electricity_price_EUR_kWh(None))
