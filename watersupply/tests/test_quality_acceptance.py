"""
The water-quality game: treatment efficiency -> samples meeting the standards -> acceptance -> collection.
DAG edges: WT_Efficiency -> Samples_WQ -> User_Acceptance_WS -> CollectionRatio
"""
from django.test import SimpleTestCase

from watersupply.calculations import chain
from watersupply.views import MOCK_DATA, _build_indicators, _quality_whatif

DATA = {
    'water_quality': {'compliance_pct': 100.0, 'treatment_efficiency': 98.0},
    'collection_ratio': 90.0,
    'opex_recovery': {'revenue_EUR': 1000.0, 'total_opex_EUR': 2000.0, 'recovery_pct': 50.0},
}


class QualityGameTests(SimpleTestCase):
    def test_untouched_sliders_keep_the_observed_values(self):
        out = _quality_whatif(DATA)
        self.assertEqual((out['collection_ratio'], out['opex_revenue_EUR'], out['opex_recovery_pct']),
                         (90.0, 1000.0, 50.0))

    def test_worse_treatment_lowers_payment(self):
        # compliance 100 * 88.2 / 98 = 90; acceptance 1 - 5 * 9 / 100 = 0.55
        out = _quality_whatif(DATA, treatment_eff=88.2, sensitivity=5.0)
        self.assertEqual(out['wq_compliance_pct'], 90.0)
        self.assertEqual(out['wq_acceptance_pct'], 55.0)
        self.assertEqual(out['collection_ratio'], 49.5)
        self.assertEqual(out['opex_revenue_EUR'], 550.0)
        self.assertEqual(out['opex_recovery_pct'], 27.5)

    def test_indifferent_users_keep_paying(self):
        self.assertEqual(_quality_whatif(DATA, treatment_eff=60.0, sensitivity=0.0)['collection_ratio'], 90.0)

    def test_collection_never_exceeds_all_meters(self):
        data = {**DATA, 'water_quality': {'compliance_pct': 90.0, 'treatment_efficiency': 88.2}}
        self.assertEqual(_quality_whatif(data, treatment_eff=98.0)['collection_ratio'], 100.0)

    def test_bounds(self):
        self.assertEqual(chain.user_acceptance_share(0.0, 20.0), 0.0)
        self.assertEqual(chain.compliance_pct_at_efficiency(99.0, 90.0, 100.0), 100.0)
        self.assertEqual(chain.acceptance_collection_factor(0.5, 0.0), 1.0)

    def test_no_records_uses_the_assumed_baseline(self):
        out = _quality_whatif({})
        self.assertTrue(out['wq_baseline_assumed'])
        self.assertEqual((out['wq_compliance_pct'], out['collection_ratio']), (99.9, None))

    def test_slider_reaches_the_indicators(self):
        base = _build_indicators(MOCK_DATA)
        worse = _build_indicators(MOCK_DATA, treatment_eff=80.0)
        self.assertLess(worse['collection_ratio'], base['collection_ratio'])
        self.assertLess(worse['opex_covered_percent'], base['opex_covered_percent'])
