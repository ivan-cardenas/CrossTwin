from django.test import SimpleTestCase

from Energy.calculations import chain, prices
from importer.cbs_cpi import parse_rows

CPI = {2024: 130.0, 2025: 135.0}
T2024 = {"year": 2024, "gasTransport_EUR_yr": 100.0, "gasFixed_EUR_yr": 50.0, "gasVariable_EUR_m3": 1.0,
         "gasTax_EUR_m3": 0.5, "elecTransport_EUR_yr": 100.0, "elecFixed_EUR_yr": 50.0,
         "elecVariable_EUR_kWh": 0.2, "elecTax_EUR_kWh": 0.1, "taxReduction_EUR_yr": -500.0}
T2025 = {**T2024, "year": 2025, "gasVariable_EUR_m3": 2.0}


class PriceProjectionTests(SimpleTestCase):
    def test_cpi_index_published_future_and_past(self):
        self.assertEqual(prices.cpi_index(CPI, 2025), 135.0)
        self.assertAlmostEqual(prices.cpi_index(CPI, 2027), 135.0 * 1.02 ** 2)   # pinned: 2 % a year after the last
        self.assertEqual(prices.cpi_index(CPI, 2000), 130.0)
        self.assertIsNone(prices.cpi_index({}, 2025))

    def test_inflation_factor(self):
        self.assertAlmostEqual(prices.inflation_factor(CPI, 2024, 2025), 135 / 130)
        self.assertEqual(prices.inflation_factor(CPI, 2025, 2025), 1.0)
        self.assertIsNone(prices.inflation_factor({}, 2024, 2025))

    def test_project_value_without_cpi_is_unchanged(self):
        self.assertEqual(prices.project_value(1.5, 2024, 2030, {}), 1.5)
        self.assertIsNone(prices.project_value(None, 2024, 2030, CPI))
        self.assertAlmostEqual(prices.project_value(1.0, 2025, 2026, CPI), 1.02)

    def test_observed_year_is_exact(self):
        t = prices.tariff_for_year([T2024, T2025], 2024, CPI)
        self.assertFalse(t["projected"])
        self.assertEqual(t["gasVariable_EUR_m3"], 1.0)

    def test_future_year_inflates_prices_not_the_tax_reduction(self):
        t = prices.tariff_for_year([T2024, T2025], 2027, CPI)
        factor = 1.02 ** 2
        self.assertTrue(t["projected"])
        self.assertEqual((t["year"], t["price_year"]), (2025, 2027))
        self.assertAlmostEqual(t["gasVariable_EUR_m3"], 2.0 * factor)
        self.assertEqual(t["taxReduction_EUR_yr"], -500.0)

    def test_earlier_year_deflates_the_first_tariff(self):
        t = prices.tariff_for_year([T2024, T2025], 2020, CPI)
        self.assertEqual(t["year"], 2024)
        self.assertAlmostEqual(t["gasVariable_EUR_m3"], 1.0)   # CPI before the first year is held: factor 1

    def test_without_cpi_keeps_the_nearest_tariff(self):
        t = prices.tariff_for_year([T2024, T2025], 2030, {})
        self.assertFalse(t["projected"])
        self.assertEqual(t["gasVariable_EUR_m3"], 2.0)
        self.assertIsNone(prices.tariff_for_year([], 2030, CPI))

    def test_projected_tariff_prices_the_household(self):
        t = prices.tariff_for_year([T2025], 2026, CPI)
        base = chain.household_energy_cost(1000, 2500, T2025)["total"]
        # every price scaled by 1.02, the tax reduction (negative, inside the electricity part) is not
        self.assertGreater(chain.household_energy_cost(1000, 2500, t)["total"], base)


class CpiImportTests(SimpleTestCase):
    def test_parse_rows_keeps_annual_all_spending(self):
        rows = [{"Bestedingscategorieen": "T001112  ", "Perioden": "2025JJ00", "CPI_1": 134.56, "JaarmutatieCPI_5": 3.3},
                {"Bestedingscategorieen": "T001112  ", "Perioden": "2025MM01", "CPI_1": 133.0, "JaarmutatieCPI_5": 3.0},
                {"Bestedingscategorieen": "CPI010000", "Perioden": "2025JJ00", "CPI_1": 140.0, "JaarmutatieCPI_5": 4.0},
                {"Bestedingscategorieen": "T001112  ", "Perioden": "1996JJ00", "CPI_1": 69.0, "JaarmutatieCPI_5": None}]
        self.assertEqual(parse_rows(rows), {2025: {"index": 134.56, "change_pct": 3.3},
                                            1996: {"index": 69.0, "change_pct": None}})
