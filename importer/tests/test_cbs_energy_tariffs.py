from django.test import SimpleTestCase

from importer.cbs_energy_tariffs import parse_rows


class ParseRowsTests(SimpleTestCase):
    def test_keeps_annual_rows_incl_vat_and_adds_ode(self):
        rows = [
            {"Btw": "A048944", "Perioden": "2021JJ00", "Transporttarief_1": 187.85, "VastLeveringstariefVasteEnVar_2": 69,
             "VariabelLeveringstariefContractprijs_3": 0.295, "OpslagDuurzameEnergieODE_5": 0.10297, "Energiebelasting_6": 0.42176,
             "Transporttarief_7": 257.35, "VastLeveringstariefVasteEnVar_8": 69.02, "VariabelLeveringstariefContractprijs_9": 0.0725,
             "OpslagDuurzameEnergieODE_13": 0.0363, "Energiebelasting_14": 0.11408, "VerminderingEnergiebelasting_15": -558.56},
            {"Btw": "A048945", "Perioden": "2021JJ00", "VariabelLeveringstariefContractprijs_3": 0.2,
             "VariabelLeveringstariefContractprijs_9": 0.1},
            {"Btw": "A048944", "Perioden": "2021MM01", "VariabelLeveringstariefContractprijs_3": 0.2,
             "VariabelLeveringstariefContractprijs_9": 0.1},
        ]
        parsed = parse_rows(rows)
        self.assertEqual(list(parsed), [2021])
        self.assertAlmostEqual(parsed[2021]["gasTax_EUR_m3"], 0.42176 + 0.10297)
        self.assertAlmostEqual(parsed[2021]["elecTax_EUR_kWh"], 0.11408 + 0.0363)
        self.assertEqual(parsed[2021]["taxReduction_EUR_yr"], -558.56)

    def test_year_without_contract_price_is_left_out(self):
        self.assertEqual(parse_rows([{"Btw": "A048944", "Perioden": "2020JJ00", "Transporttarief_1": 100}]), {})
