from django.test import SimpleTestCase

from administrative.calculations import demographics


def _row(**kw):
    row = {f: None for f in demographics.PROFILE_FIELDS}
    row.update(kw)
    return row


class DependencyTests(SimpleTestCase):
    def test_known_input(self):
        r = demographics.dependency_ratios({"age0_15_pct": 15, "age15_25_pct": 10, "age25_45_pct": 30,
                                            "age45_65_pct": 25, "age65plus_pct": 20})
        self.assertAlmostEqual(r["young"], 100 * 15 / 65)
        self.assertAlmostEqual(r["old"], 100 * 20 / 65)
        self.assertAlmostEqual(r["total"], 100 * 35 / 65)

    def test_missing_group(self):
        self.assertIsNone(demographics.dependency_ratios({"age0_15_pct": 15}))


class ProfileTests(SimpleTestCase):
    def test_weights_shares_by_residents_and_households(self):
        rows = [
            _row(currentPopulation=1000, households=500, area_km2=1.0, age65plus_pct=10, avgHouseholdSize=2.0,
                 socialAssistance=20, men=490, women=510),
            _row(currentPopulation=3000, households=1000, area_km2=1.0, age65plus_pct=30, avgHouseholdSize=3.0,
                 socialAssistance=None, men=1500, women=1500),
        ]
        p = demographics.profile(rows)
        self.assertEqual(p["currentPopulation"], 4000)
        self.assertAlmostEqual(p["age65plus_pct"], 25.0)                      # (10x1000 + 30x3000) / 4000
        self.assertAlmostEqual(p["avgHouseholdSize"], (2 * 500 + 3 * 1000) / 1500)
        self.assertAlmostEqual(p["density"], 2000.0)
        self.assertAlmostEqual(p["social_assistance_per_1000"], 5.0)         # 20 / 4000 x 1000
        self.assertAlmostEqual(p["men_per_100_women"], 100 * 1990 / 2010)
        self.assertIsNone(p["dependency"])


class HouseholdSizeFallbackTests(SimpleTestCase):
    def test_uses_only_neighborhoods_with_both_counts(self):
        rows = [_row(currentPopulation=2000, households=1000), _row(currentPopulation=5000, households=None)]
        self.assertAlmostEqual(demographics.profile(rows)["avgHouseholdSize"], 2.0)
