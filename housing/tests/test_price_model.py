"""
Accessibility -> modelled price (Phase 4 of docs/ACCESSIBILITY_PLAN.md): the equation over the amenity
categories, the hedonic fit with its redundancy and influence screening, the edge Accessibility -> Property,
the dashboard parity and the staff endpoints.
"""
import datetime
import math
from unittest import mock

import numpy as np
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.gis.geos import Point
from django.test import Client, SimpleTestCase, TestCase, tag
from django.urls import reverse
from shapely.geometry import box

from administrative.models import Postcode6
from builtup.calculations import chain as access_chain
from builtup.models import Accessibility, Building, Property
from builtup.signals import accessibility_changed
from watersupply.tests.factories import make_city, make_neighborhood, make_polygon

from housing import views
from housing.calculations import chain, postcode_woz, price_model, property_price
from housing.models import NeighborhoodSocialProfile, PostcodePrice, PriceModel, WOZValue

SRID = settings.COORDINATE_SYSTEM
DWELLING = ["Residential function"]
SUPERMARKET, STATION = "walk:supermarket", "bike:train_station"
# Distances derived from the accessibility model, so the tests follow its parameters (builtup/calculations/chain.py):
# NEAR_M is inside the full-value distance (term value 100), CUTOFF_M is where the decay reaches F_AT_CUTOFF.
NEAR_M = access_chain.FULL_VALUE_M["walk"]
CUTOFF_M = access_chain.CUTOFF_M["walk"]
BETAS = {SUPERMARKET: 0.004, STATION: 0.002}
# the city-wide equation of a fit: ln price = a + sum beta A + gamma z + mu_c, times the smearing factor
PREDICTION = {"form": "linear", "intercept": 11.0, "terms": BETAS, "controls": {"constructionYear": -0.002, "ses": 0.1},
              "control_means": {"constructionYear": 1960.0, "ses": 0.0}, "cities": {"153": 0.0, "503": 0.05}, "smearing": 1.02}


def value_at(category, metres, mode="walk"):
    """The 0-100 value of a term of a building whose nearest amenity of the category is `metres` away."""
    return chain.term_values({category: [metres]}, mode)[chain.term_key(mode, category)]


# ── the equation ─────────────────────────────────────────────────────

class PriceEquationTests(SimpleTestCase):
    """One equation for the whole city: the same intercept, betas and control coefficients for every dwelling."""

    def price(self, **kwargs):
        args = dict(prediction=PREDICTION, access={SUPERMARKET: 70.0, STATION: 50.0},
                    controls={"constructionYear": 1970.0, "ses": 0.5}, city=153, form="linear")
        args.update(kwargs)
        return chain.modelled_price_per_sqm(**args)

    def test_linear_price_pinned(self):
        expected = 1.02 * math.exp(11.0 + 0.004 * 70 + 0.002 * 50 - 0.002 * 1970 + 0.1 * 0.5)
        self.assertAlmostEqual(self.price(), expected)
        self.assertAlmostEqual(self.price(), 1825.85, places=2)

    def test_log1p_price_pinned(self):
        prediction = {**PREDICTION, "terms": {SUPERMARKET: 0.4, STATION: 0.2}, "intercept": 2.0}
        expected = 1.02 * math.exp(2.0 + 0.4 * math.log(71.0) + 0.2 * math.log(51.0) - 0.002 * 1970 + 0.05)
        self.assertAlmostEqual(self.price(prediction=prediction, form="log1p"), expected)

    def test_the_form_comes_from_the_prediction_when_not_given(self):
        log_form = {**PREDICTION, "form": "log1p", "terms": {SUPERMARKET: 0.4, STATION: 0.2}}
        self.assertAlmostEqual(self.price(prediction=log_form, form=None), self.price(prediction=log_form, form="log1p"))

    def test_the_municipality_effect_is_the_only_difference_between_two_municipalities(self):
        self.assertAlmostEqual(self.price(city=503) / self.price(city=153), math.exp(0.05))

    def test_a_better_access_raises_the_price_by_the_beta_everywhere(self):
        for city in (153, 503):
            base = self.price(city=city)
            better = self.price(city=city, access={SUPERMARKET: 80.0, STATION: 50.0})
            self.assertAlmostEqual(better / base, math.exp(0.004 * 10))

    def test_the_woz_level_is_not_an_input(self):
        import inspect

        self.assertNotIn("woz", " ".join(inspect.signature(chain.modelled_price_per_sqm).parameters))

    def test_the_socio_economic_status_is_a_control(self):
        # kept (docs/notebooks/price_model_exploration.ipynb, section 12): dropping it moves its effect onto the amenity terms
        self.assertIn("ses", price_model.CONTROLS)

    def test_a_control_the_dwelling_lacks_is_the_mean_of_the_fit(self):
        lacking = self.price(controls={"constructionYear": None, "ses": 0.5})
        at_mean = self.price(controls={"constructionYear": 1960.0, "ses": 0.5})
        self.assertAlmostEqual(lacking, at_mean)
        self.assertIsNone(self.price(prediction={**PREDICTION, "control_means": {}}, controls={}))

    def test_a_fit_on_one_municipality_has_no_municipality_effect(self):
        prediction = {**PREDICTION, "cities": {}}
        self.assertAlmostEqual(self.price(prediction=prediction, city=None), self.price(prediction=prediction, city=999))

    def test_a_municipality_the_fit_has_no_effect_for_gives_none(self):
        self.assertIsNone(self.price(city=999))
        self.assertIsNone(self.price(city=None))

    def test_missing_inputs_give_none(self):
        self.assertIsNone(self.price(access={}))                          # no stored accessibility: the stored price is kept
        self.assertIsNone(self.price(access={SUPERMARKET: 70.0}))         # a term of the fit without a value
        self.assertIsNone(self.price(prediction={**PREDICTION, "intercept": None}))
        self.assertIsNone(self.price(prediction={}))

    def test_unknown_form_is_an_error(self):
        with self.assertRaises(ValueError):
            chain.access_transform(50.0, "cubic")

    def test_there_is_no_woz_anchor_valuation_shift_or_nvm_factor(self):
        for name in ("woz_valuation_year", "valuation_quarter", "market_factor", "price_index", "annual_price_per_sqm",
                     "BETA_MULT_MAX", "ACCESS_DELTA_MAX", "MAX_ABS_LOG_EFFECT", "access_log_effect"):
            self.assertFalse(hasattr(chain, name), name)


class TermTests(SimpleTestCase):
    def test_a_term_is_a_mode_and_a_category(self):
        self.assertEqual(chain.term_key("walk", "train_station"), "walk:train_station")
        self.assertEqual(chain.split_term("bike:tram_metro_stop"), ("bike", "tram_metro_stop"))

    def test_candidates_are_every_category_on_both_modes(self):
        terms = chain.candidate_terms()
        self.assertEqual(len(terms), 2 * len(access_chain.CATEGORIES))
        self.assertEqual(len(set(terms)), len(terms))
        for category in ("supermarket", "train_station", "bus_stop", "park"):
            self.assertIn(chain.term_key("walk", category), terms)
            self.assertIn(chain.term_key("bike", category), terms)

    def test_term_values_follow_the_distance_decay_of_the_score(self):
        values = chain.term_values({"supermarket": [NEAR_M], "shop": [NEAR_M], "bus_stop": [CUTOFF_M]}, "walk")
        self.assertEqual(len(values), len(access_chain.CATEGORIES))
        self.assertAlmostEqual(values["walk:supermarket"], 100.0)          # inside the full-value distance
        self.assertAlmostEqual(values["walk:shop"], 100 * 1.0 / 1.75)      # only the nearest of three weighted shops
        self.assertAlmostEqual(values["walk:bus_stop"], 100 * 0.05 / 1.5, places=3)   # at the cut-off, 1st of 2 stops
        self.assertEqual(values["walk:train_station"], 0.0)                # nothing reachable
        self.assertEqual(chain.term_values(None, "bike")["bike:park"], 0.0)

    def test_the_score_is_the_weighted_mean_of_the_terms(self):
        distances = {"supermarket": [400.0], "school": [900.0, 1500.0], "park": [200.0]}
        values = chain.term_values(distances, "walk")
        weight_sum = sum(w for w, _ in access_chain.CATEGORIES.values())
        score = sum(access_chain.CATEGORIES[c][0] * values[chain.term_key("walk", c)] for c in access_chain.CATEGORIES) / weight_sum
        self.assertAlmostEqual(score, access_chain.accessibility_score(distances, "walk"))


# ── the fit, on synthetic areas ──────────────────────────────────────

def synthetic(n=10, seed=1, noise=0.02, form="linear", spatial=0.0, cities=True, collinear=False, landscape=False):
    """
    An n x n grid of 100 m square areas; ln price = known betas on two terms + controls + noise (+ a smooth field).
    The other candidate terms are made to be screened out: a near copy of the supermarket term (redundant), a pure
    noise term (no influence), a constant one (no variation); `collinear` adds a term that is a blend of the two real ones.
    `landscape` adds the dwelling area and the surface variability (two more regressors: the clustered errors of a 10 x 10
    grid with a handful of municipalities leave little power for the amenity terms, so the screening tests do without them).
    """
    rng = np.random.default_rng(seed)
    extra = np.random.default_rng(seed + 1000)    # the area and the surface variability: a separate stream, the other draws stay as they were
    field = np.zeros((n, n))
    if spatial:
        e = rng.normal(0, 1, (n, n))
        for _ in range(4):
            e = (e + np.roll(e, 1, 0) + np.roll(e, -1, 0) + np.roll(e, 1, 1) + np.roll(e, -1, 1)) / 5
        field = spatial * e / e.std()
    transform = np.log1p if form == "log1p" else (lambda v: v)
    b_super, b_station = (0.4, 0.2) if form == "log1p" else (0.004, 0.002)
    rows = []
    for i in range(n):
        for j in range(n):
            supermarket, station = 20 + 7 * i + rng.normal(0, 3), 30 + 5 * j + rng.normal(0, 3)
            terms = {SUPERMARKET: supermarket, STATION: station,
                     "walk:shop": supermarket + rng.normal(0, 6),
                     "walk:library": rng.uniform(0, 100),
                     "walk:park": 0.0}
            if collinear:
                terms["bike:bus_stop"] = 0.5 * supermarket + 0.5 * station + rng.normal(0, 0.5)
            year, share, label = 1950 + rng.normal(0, 20), rng.uniform(0, 1), rng.uniform(3, 8)
            ses = rng.normal(0, 1)
            rng.uniform(0, 5)    # (the former distance draw, kept so the stream of the other draws is unchanged)
            rows.append({
                "id": f"{i}-{j}", "city": (i // 4) * 2 + j // 4 if cities else 1,
                "terms": terms, "weight": 100 + int(rng.integers(0, 50)),
                "x": i * 100 + 50, "y": j * 100 + 50, "geom": box(i * 100, j * 100, i * 100 + 100, j * 100 + 100),
                "buildingAge": 2024 - year, **chain.age_band_dummies(2024 - year),
                "apartmentShare": share, "energyLabel": label, "ses": ses,
                **({chain.DWELLING_AREA: extra.uniform(60, 140), chain.DSM_SD: extra.uniform(1, 5)} if landscape else {}),
                "lnPrice": 8 + b_super * transform(supermarket) + b_station * transform(station) - 0.002 * (year - 1950)
                           + 0.1 * ses + field[i, j] + rng.normal(0, noise)})
    return rows


FAST = dict(permutations=99)


@tag("slow")
class HedonicFitTests(SimpleTestCase):
    def test_the_fit_recovers_known_betas(self):
        fit = price_model.fit_hedonic(synthetic(), **FAST)
        self.assertEqual(fit["form"], "linear")
        self.assertAlmostEqual(fit["termBetas"][SUPERMARKET], 0.004, delta=0.0008)
        self.assertAlmostEqual(fit["termBetas"][STATION], 0.002, delta=0.0008)
        self.assertGreater(fit["r2"], 0.9)
        self.assertEqual(fit["n"], 100)
        self.assertEqual(fit["design"], "cross_section")
        self.assertIn(chain.PRICE_LABEL, fit["method"])
        self.assertIn("2 of 5 terms", fit["method"])

    def test_only_the_screened_terms_get_a_beta(self):
        fit = price_model.fit_hedonic(synthetic(), **FAST)
        self.assertEqual(sorted(fit["termBetas"]), sorted([SUPERMARKET, STATION]))
        self.assertEqual(sorted(fit["spec"]["terms"]), sorted([SUPERMARKET, STATION]))
        self.assertEqual(fit["screening"]["candidates"], 5)
        self.assertEqual(fit["screening"]["kept"], 2)

    def test_a_near_copy_of_a_term_is_redundant(self):
        report = price_model.fit_hedonic(synthetic(), **FAST)["screening"]["terms"]
        self.assertEqual(report["walk:shop"]["status"], "dropped")
        self.assertIn("redundant with walk:supermarket", report["walk:shop"]["reason"])
        self.assertEqual(report["walk:shop"]["redundant_with"], SUPERMARKET)
        self.assertEqual(report[SUPERMARKET]["status"], "kept")     # the one that tracks the price more is the one kept

    def test_a_constant_term_has_too_little_variation(self):
        report = price_model.fit_hedonic(synthetic(), **FAST)["screening"]["terms"]
        self.assertEqual(report["walk:park"]["status"], "dropped")
        self.assertIn("too little variation", report["walk:park"]["reason"])

    def test_a_term_unrelated_to_the_price_has_too_little_influence(self):
        report = price_model.fit_hedonic(synthetic(), **FAST)["screening"]["terms"]
        self.assertEqual(report["walk:library"]["status"], "dropped")
        self.assertIn("too little influence", report["walk:library"]["reason"])
        self.assertRegex(report["walk:library"]["reason"], "not significant|negligible effect")

    def test_a_negligible_effect_is_dropped_even_when_significant(self):
        with mock.patch.object(price_model, "MIN_EFFECT_PER_SD", 0.04):
            fit = price_model.fit_hedonic(synthetic(), **FAST)
        report = fit["screening"]["terms"]
        self.assertEqual(sorted(fit["termBetas"]), [SUPERMARKET])      # 0.002 x sd 15 = 3 % per sd, under 4 %
        self.assertIn("negligible effect", report[STATION]["reason"])
        self.assertLess(report[STATION]["p"], price_model.INFLUENCE_P)  # significant, and still dropped

    def test_collinear_terms_are_dropped_until_the_vif_is_acceptable(self):
        fit = price_model.fit_hedonic(synthetic(collinear=True), **FAST)
        report = fit["screening"]["terms"]
        # the bus-stop term is a blend of the supermarket and station terms (|r| < 0.9 with each, VIF huge); the shop
        # term is a copy of the supermarket one: two independent pieces of information are left, so two terms are kept
        group = [SUPERMARKET, "walk:shop", STATION, "bike:bus_stop"]
        self.assertEqual(sum(report[t]["status"] == "kept" for t in group), 2)
        self.assertTrue(any("collinear" in report[t]["reason"] for t in group))
        for term in fit["termBetas"]:
            self.assertLessEqual(report[term]["vif"], price_model.VIF_MAX)

    def test_the_kept_terms_report_their_statistics(self):
        report = price_model.fit_hedonic(synthetic(), **FAST)["screening"]["terms"][SUPERMARKET]
        for key in ("beta", "beta_no_controls", "p", "effect_per_sd", "vif", "corr_price", "sd"):
            self.assertIsNotNone(report[key], key)
        self.assertAlmostEqual(report["effect_per_sd"], abs(report["coef"]) * report["sd"], places=4)

    def test_no_detectable_category_is_a_clear_error(self):
        rows = synthetic()
        for row in rows:
            row["lnPrice"] = 8.0                               # the price depends on nothing
        with self.assertRaisesRegex(price_model.PriceModelError, "No amenity category"):
            price_model.fit_hedonic(rows, **FAST)

    def test_variance_inflation_pinned(self):
        import pandas as pd

        rng = np.random.default_rng(3)
        a = rng.normal(0, 1, 400)
        frame = pd.DataFrame({"weight": 1.0, "a__x": a, "b__y": rng.normal(0, 1, 400)})
        frame["c__z"] = frame["a__x"] + 0.1 * rng.normal(0, 1, 400)       # r2 with a ~ 0.99
        vif = price_model.variance_inflation(frame, ["a:x", "b:y", "c:z"])
        self.assertLess(vif["b:y"], 1.1)
        self.assertGreater(vif["a:x"], 50)
        self.assertEqual(price_model.variance_inflation(frame, ["a:x"]), {"a:x": 1.0})

    def test_the_fit_stores_one_equation_for_the_whole_city(self):
        fit = price_model.fit_hedonic(synthetic(), **FAST)
        prediction = fit["prediction"]
        self.assertEqual(prediction["terms"], fit["termBetas"])
        self.assertEqual(sorted(prediction["controls"]), sorted(fit["spec"]["controls"]))
        self.assertEqual(sorted(prediction["control_means"]), sorted(fit["spec"]["controls"]))
        self.assertEqual(prediction["form"], fit["form"])
        self.assertEqual(len(prediction["cities"]), len({row["city"] for row in synthetic()}))
        self.assertTrue(0.9 < prediction["smearing"] < 1.1)

    def test_the_equation_reproduces_the_calibration_data(self):
        rows = synthetic()
        fit = price_model.fit_hedonic(rows, **FAST)
        prediction, total, observed, weights = fit["prediction"], 0.0, 0.0, 0.0
        for row in rows:
            price = chain.modelled_price_per_sqm(prediction, row["terms"], row, row["city"])
            self.assertIsNotNone(price)
            total += row["weight"] * price
            observed += row["weight"] * math.exp(row["lnPrice"])
            weights += row["weight"]
        self.assertAlmostEqual(total / observed, 1.0, delta=0.02)                  # the level of the WOZ values is reproduced
        # and the areas are priced by the same coefficients: the correlation with the observed values is high
        predicted = [chain.modelled_price_per_sqm(prediction, r["terms"], r, r["city"]) for r in rows]
        self.assertGreater(np.corrcoef(predicted, [math.exp(r["lnPrice"]) for r in rows])[0, 1], 0.95)

    def test_a_fit_on_one_municipality_has_no_municipality_effects_in_the_equation(self):
        prediction = price_model.fit_hedonic(synthetic(cities=False), **FAST)["prediction"]
        self.assertEqual(prediction["cities"], {})

    def test_an_exploratory_fit_stores_an_equation_too(self):
        prediction = price_model.fit_hedonic(synthetic(n=3, cities=False), use_controls=False, exploratory=True, **FAST)["prediction"]
        self.assertEqual(prediction["controls"], {})
        self.assertIn("intercept", prediction)

    def test_without_controls_is_reported_beside(self):
        fit = price_model.fit_hedonic(synthetic(landscape=True), **FAST)
        self.assertIsNotNone(fit["screening"]["terms"][SUPERMARKET]["beta_no_controls"])
        self.assertIn(SUPERMARKET, fit["coefficientsNoControls"])
        present = [c for c in price_model.CONTROLS if c != "rentalShare" and len({row[c] for row in synthetic(landscape=True) if c in row}) > 1]   # the rows carry no rental share; a band nobody is in is constant
        self.assertEqual(sorted(fit["spec"]["controls"]), sorted(present))
        self.assertIn(chain.DSM_SD, fit["spec"]["controls"])
        self.assertIn(chain.DWELLING_AREA, fit["spec"]["controls"])
        self.assertEqual(fit["spec"]["errors"], "clustered by municipality")

    def test_a_form_that_is_logarithmic_is_picked(self):
        fit = price_model.fit_hedonic(synthetic(form="log1p", noise=0.005), **FAST)
        self.assertEqual(fit["form"], "log1p")
        self.assertAlmostEqual(fit["termBetas"][SUPERMARKET], 0.4, delta=0.08)
        comparison = fit["formComparison"]
        self.assertGreater(comparison["log1p"]["cv_r2"], comparison["linear"]["cv_r2"])
        self.assertLess(comparison["log1p"]["aic"], comparison["linear"]["aic"])

    def test_noise_without_spatial_structure_passes_the_diagnostic(self):
        fit = price_model.fit_hedonic(synthetic(noise=0.05), **FAST)
        self.assertGreater(fit["moransP"], price_model.MORAN_ALPHA)
        self.assertEqual(fit["spatialModel"], "ols")
        self.assertTrue(fit["diagnosticPassed"])
        self.assertIsNone(fit["spatialLambda"])

    def test_an_injected_spatial_error_is_flagged_and_a_spatial_model_fitted(self):
        fit = price_model.fit_hedonic(synthetic(spatial=0.08, noise=0.02, n=14), **FAST)   # 14 x 14: the era bands cost degrees of freedom of the clustered errors
        self.assertLess(fit["moransP"], price_model.MORAN_ALPHA)
        self.assertGreater(fit["moransI"], 0.1)
        self.assertIsNotNone(fit["spatialLambda"])
        self.assertIsNotNone(fit["moransISem"])
        self.assertEqual(fit["spatialModel"], "sem")
        self.assertTrue(0.0 < fit["r2"] < 1.0)                                  # centered R2, not statsmodels' uncentered ~1
        self.assertLess(abs(fit["r2"] - fit["spec"]["r2_ols"]), 0.4)
        self.assertLess(abs(fit["moransISem"]), abs(fit["moransI"]))
        self.assertIn(SUPERMARKET, fit["termBetas"])

    def test_the_fit_is_deterministic(self):
        first = price_model.fit_hedonic(synthetic(spatial=0.08, n=14), **FAST)
        second = price_model.fit_hedonic(synthetic(spatial=0.08, n=14), **FAST)
        self.assertEqual((first["moransI"], first["moransP"], first["termBetas"], first["screening"]),
                         (second["moransI"], second["moransP"], second["termBetas"], second["screening"]))

    def test_the_screening_report_is_json_safe(self):
        import json

        fit = price_model.fit_hedonic(synthetic(collinear=True), **FAST)
        json.dumps(fit["screening"], allow_nan=False)
        json.dumps(fit["termBetas"], allow_nan=False)

    def test_one_municipality_clusters_by_the_cluster_key_when_the_rows_carry_one(self):
        rows = synthetic(cities=False)
        for row in rows:
            row["cluster"] = f"P{int(row['x'] // 200)}"
        fit = price_model.fit_hedonic(rows, **FAST)
        self.assertEqual(fit["spec"]["errors"], "clustered by neighborhood")
        self.assertEqual(fit["spec"]["clusters"], 5)
        self.assertFalse(fit["spec"]["fixed_effects"])
        self.assertAlmostEqual(fit["termBetas"][SUPERMARKET], 0.004, delta=0.001)

    def test_a_control_that_is_mostly_missing_is_dropped_not_imputed(self):
        rows = synthetic()
        for row in rows[:30]:
            row["energyLabel"] = None
        fit = price_model.fit_hedonic(rows, **FAST)
        self.assertIn("energyLabel", fit["spec"]["dropped_controls"])
        self.assertEqual(fit["n"], 100)

    def test_one_municipality_uses_robust_errors_and_no_fixed_effects(self):
        fit = price_model.fit_hedonic(synthetic(cities=False), **FAST)
        self.assertEqual(fit["spec"]["errors"], "HC1 (one municipality)")
        self.assertFalse(fit["spec"]["fixed_effects"])
        self.assertAlmostEqual(fit["termBetas"][SUPERMARKET], 0.004, delta=0.001)

    def test_exploratory_fit_without_controls_runs_on_a_small_area(self):
        rows = synthetic(n=3, cities=False)
        with self.assertRaisesRegex(price_model.PriceModelError, "at least 30"):
            price_model.fit_hedonic(rows, **FAST)
        fit = price_model.fit_hedonic(rows, use_controls=False, exploratory=True, **FAST)
        self.assertEqual(fit["n"], 9)
        self.assertEqual(fit["spec"]["controls"], [])
        self.assertTrue(fit["spec"]["exploratory"])
        self.assertIn("exploratory, not interpretable", fit["method"])
        self.assertIn(chain.PRICE_LABEL, fit["method"])
        with self.assertRaisesRegex(price_model.PriceModelError, "at least 8"):
            price_model.fit_hedonic(synthetic(n=2, cities=False), use_controls=False, exploratory=True, **FAST)

    def test_too_few_areas_is_a_clear_error(self):
        with self.assertRaisesRegex(price_model.PriceModelError, "at least 30"):
            price_model.fit_hedonic(synthetic(n=4), **FAST)
        with self.assertRaises(price_model.PriceModelError):
            price_model.fit_hedonic([], **FAST)

    def test_too_few_areas_for_the_parameters_is_a_clear_error(self):
        with mock.patch.object(price_model, "MIN_OBS_PER_PARAMETER", 50):
            with self.assertRaisesRegex(price_model.PriceModelError, "per parameter"):
                price_model.fit_hedonic(synthetic(), **FAST)

    def test_rows_without_any_term_are_a_clear_error(self):
        rows = synthetic()
        for row in rows:
            row["terms"] = {}
        with self.assertRaisesRegex(price_model.PriceModelError, "per amenity category"):
            price_model.fit_hedonic(rows, **FAST)

    def test_queen_contiguity_includes_corners(self):
        neighbors = price_model.queen_neighbors([box(0, 0, 1, 1), box(1, 1, 2, 2), box(5, 5, 6, 6)])
        self.assertEqual(neighbors, {0: [1], 1: [0], 2: []})


# ── the edge, the stored value and the dashboard ─────────────────────

class PropertyPriceTests(TestCase):
    """DAG edge: Accessibility -> Property. One equation for the city, applied to each dwelling's own variables."""

    def setUp(self):
        self.city = make_city(id=503, cityName="Delft")
        self.hood = make_neighborhood(id="BU05030101", city=self.city)
        self.building = Building.objects.create(id=1, buildingType="residential", constructionYear=1970,
                                                geom=make_polygon(257000.0, 470000.0, 30))
        self.other = Building.objects.create(id=2, buildingType="residential", constructionYear=1970,
                                             geom=make_polygon(257200.0, 470000.0, 30))
        self.home = self._dwelling(257000.0, "7511 AA")
        self.neighbour = self._dwelling(257200.0, "7511AB")
        for code, woz in (("7511AA", 5000.0), ("7511AB", 3000.0)):    # the WOZ values differ, the variables do not
            PostcodePrice.objects.create(postcode6=code, year=2024, avgWOZ_EUR=woz * 90, meanArea_sqm=90.0, dwellings=10,
                                         city=self.city, neighborhood=self.hood, baselineAccessWalk=60.0, baselineAccessBike=50.0,
                                         baselineCategories={SUPERMARKET: 60.0})
        self.prediction = {"form": "linear", "intercept": 7.0, "terms": {SUPERMARKET: 0.004}, "controls": {"constructionYear": -0.002},
                           "control_means": {"constructionYear": 1960.0}, "cities": {"503": 0.0}, "smearing": 1.0}
        self.model = PriceModel.objects.create(n=100, wozYear=2024, form="linear", termBetas=self.prediction["terms"],
                                               prediction=self.prediction, isActive=True, method=chain.PRICE_METHOD)

    def _dwelling(self, x, postal_code):
        return Property.objects.create(name="p", grossArea=90, usageFunction=DWELLING, unitaryPrice_EUR_per_sqm=4000.0,
                                       postalCode=postal_code, geom=Point(x, 470000.0, srid=SRID))

    def _supermarket(self, building, metres):
        """The nearest supermarket of the building is `metres` away on the walk network."""
        Accessibility.objects.update_or_create(
            building=building, mode="walk",
            defaults=dict(score=50.0, method="m1", distances={"supermarket": [metres]}, geom=Point(257000.0, 470000.0, srid=SRID)))

    def _send(self, *buildings, mode="walk"):
        accessibility_changed.send(sender=Building, mode=mode, building_ids=[b.pk for b in buildings])

    def price(self, prop):
        prop.refresh_from_db()
        return prop.modelledPrice_EUR_per_sqm

    def expected(self, metres, year=1970):
        return math.exp(7.0 + 0.004 * value_at("supermarket", metres) - 0.002 * year)

    def test_an_accessibility_change_reprices_the_dwellings_of_that_building_only(self):
        self._supermarket(self.building, NEAR_M)
        self._supermarket(self.other, NEAR_M)
        self._send(self.building)
        self.assertAlmostEqual(self.price(self.home), self.expected(NEAR_M), places=2)
        self.assertIsNone(self.price(self.neighbour))

    def test_reprice_re_derives_the_generated_rent_of_the_dwelling(self):
        """DAG edge Property -> Rent on the bulk path: bulk_update sends no signal, reprice() refreshes the rents itself."""
        from housing.models import Rentals

        self._supermarket(self.building, NEAR_M)
        self._supermarket(self.other, NEAR_M)
        Property.objects.filter(pk=self.home.pk).update(modelledPrice_EUR_per_sqm=1.0)
        self.home.refresh_from_db()
        rental = Rentals.objects.create(property=self.home, monthlyRent=1.0, generated=True, rentBasis_EUR_per_sqm=5.0,
                                        referencePrice_EUR_per_sqm=1.0, valueElasticity=1.0)
        self.assertAlmostEqual(rental.monthlyRent, 5.0 * 90.0)
        property_price.reprice()
        rental.refresh_from_db()
        self.assertAlmostEqual(rental.monthlyRent, 5.0 * self.price(self.home) * 90.0, places=4)

    def test_the_woz_value_is_calibration_not_an_input(self):
        self._supermarket(self.building, NEAR_M)
        self._supermarket(self.other, NEAR_M)
        property_price.reprice()
        self.assertAlmostEqual(self.price(self.home), self.price(self.neighbour))     # WOZ 5000 against 3000 per m2
        PostcodePrice.objects.filter(postcode6="7511AA").update(avgWOZ_EUR=999_000.0)
        property_price.reprice()
        self.assertAlmostEqual(self.price(self.home), self.expected(NEAR_M), places=2)

    def test_a_new_amenity_nearby_raises_the_price_and_the_label_and_fit_are_stored(self):
        self._supermarket(self.building, 1000.0)
        self._send(self.building)
        before = self.price(self.home)
        self._supermarket(self.building, NEAR_M)      # a supermarket was added next door
        self._send(self.building)
        self.assertAlmostEqual(self.price(self.home) / before, math.exp(0.004 * (100.0 - value_at("supermarket", 1000.0))), places=2)
        self.home.refresh_from_db()
        self.assertEqual(self.home.priceModel_id, self.model.pk)
        self.assertIn(chain.PRICE_LABEL, self.home.priceMethod)
        self.assertIn("WOZ 2024", self.home.priceMethod)
        self.assertIn("1 terms", self.home.priceMethod)
        self.assertEqual(self.home.unitaryPrice_EUR_per_sqm, 4000.0)   # the observed price is untouched

    def test_each_category_is_priced_with_its_own_beta(self):
        prediction = {**self.prediction, "terms": {SUPERMARKET: 0.004, "walk:train_station": -0.003}}
        PriceModel.objects.filter(pk=self.model.pk).update(termBetas=prediction["terms"], prediction=prediction)
        Accessibility.objects.create(building=self.building, mode="walk", score=50.0, method="m1",
                                     distances={"supermarket": [NEAR_M], "train_station": [NEAR_M]},
                                     geom=Point(257000.0, 470000.0, srid=SRID))
        self._send(self.building)
        self.assertAlmostEqual(self.price(self.home), math.exp(7.0 + 0.004 * 100 - 0.003 * 100 - 0.002 * 1970), places=2)

    def test_the_controls_of_the_building_are_used_and_a_missing_one_is_the_fit_mean(self):
        self._supermarket(self.building, NEAR_M)
        Building.objects.filter(pk=self.building.pk).update(constructionYear=1920)
        self._send(self.building)
        self.assertAlmostEqual(self.price(self.home), self.expected(NEAR_M, year=1920), places=2)
        Building.objects.filter(pk=self.building.pk).update(constructionYear=1005)      # a BAG placeholder
        self._send(self.building)
        self.assertAlmostEqual(self.price(self.home), self.expected(NEAR_M, year=1960), places=2)

    def test_a_municipality_the_fit_does_not_know_keeps_the_stored_value(self):
        Property.objects.filter(pk=self.home.pk).update(modelledPrice_EUR_per_sqm=1234.0)
        PostcodePrice.objects.update(city=None)
        self._supermarket(self.building, NEAR_M)
        self._send(self.building)
        self.assertEqual(self.price(self.home), 1234.0)

    def test_without_a_fit_nothing_is_written(self):
        PriceModel.objects.update(isActive=False)
        self._supermarket(self.building, NEAR_M)
        self._send(self.building)
        self.assertIsNone(self.price(self.home))

    def test_a_fit_without_the_equation_writes_nothing(self):
        PriceModel.objects.update(prediction={})
        self._supermarket(self.building, NEAR_M)
        self._send(self.building)
        self.assertIsNone(self.price(self.home))

    def test_missing_inputs_keep_the_stored_value(self):
        Property.objects.filter(pk=self.home.pk).update(modelledPrice_EUR_per_sqm=1234.0)
        self._send(self.building)                          # no distances stored for the building
        self.assertEqual(self.price(self.home), 1234.0)
        PostcodePrice.objects.all().delete()               # the dwelling's postcode area is not stored
        self._supermarket(self.building, NEAR_M)
        self._send(self.building)
        self.assertEqual(self.price(self.home), 1234.0)

    def test_only_dwellings_are_priced(self):
        shop = Property.objects.create(name="s", grossArea=50, usageFunction=["Shop function"], postalCode="7511AA",
                                       geom=Point(257005.0, 470000.0, srid=SRID))
        self._supermarket(self.building, NEAR_M)
        self._send(self.building)
        self.assertIsNone(self.price(shop))

    def test_a_signal_with_many_buildings_is_one_refresh(self):
        self._supermarket(self.building, NEAR_M)
        self._supermarket(self.other, 300.0)
        with mock.patch.object(property_price, "reprice", wraps=property_price.reprice) as reprice:
            self._send(self.building, self.other)
        self.assertEqual(reprice.call_count, 1)
        self.assertIsNotNone(self.price(self.home))
        self.assertIsNotNone(self.price(self.neighbour))

    def test_a_failure_never_blocks_the_source_save(self):
        with mock.patch.object(property_price, "reprice", side_effect=RuntimeError("boom")):
            with self.assertLogs("housing.signals", level="ERROR"):
                self._send(self.building)

    def test_empty_signal_does_nothing(self):
        with mock.patch.object(property_price, "reprice") as reprice:
            accessibility_changed.send(sender=Building, mode="walk", building_ids=[])
        reprice.assert_not_called()

    def test_reprice_of_everything_matches_the_signal_path(self):
        self._supermarket(self.building, NEAR_M)
        self._supermarket(self.other, NEAR_M)
        self.assertEqual(property_price.reprice(), 2)
        self.assertAlmostEqual(self.price(self.home), self.price(self.neighbour))

    # dashboard parity and the market what-if ------------------------------------------

    def _mp(self, prefix=None):
        summary, model = property_price.unit_summary([self.hood.pk], postcode_prefix=prefix)
        return {"summary": summary, "model": model}

    def test_dashboard_with_default_controls_equals_the_stored_mean(self):
        self._supermarket(self.building, NEAR_M)
        self._supermarket(self.other, 700.0)
        property_price.reprice()
        indicators = views._modelled_price_indicators(self._mp())
        stored = list(Property.objects.filter(usageFunction__contains=DWELLING).values_list("modelledPrice_EUR_per_sqm", flat=True))
        self.assertTrue(indicators["mp_available"])
        self.assertAlmostEqual(indicators["mp_price"], sum(stored) / len(stored), delta=0.51)   # price is rounded to whole EUR
        self.assertEqual(indicators["mp_priced"], 2)
        self.assertFalse(indicators["mp_whatif"])
        self.assertEqual(indicators["mp_level"], 4000)                                          # mean CBS WOZ of the two areas

    def test_the_dashboard_uses_the_chain_factor_of_the_stored_equation(self):
        self._supermarket(self.building, NEAR_M)
        property_price.reprice()
        stored = Property.objects.get(pk=self.home.pk).modelledPrice_EUR_per_sqm
        direct = chain.modelled_price_per_sqm(self.prediction, {SUPERMARKET: value_at("supermarket", NEAR_M)},
                                              {"constructionYear": 1970}, 503)
        self.assertAlmostEqual(stored, direct, places=1)
        shown = property_price.mean_price(self._mp(prefix="7511AA")["summary"])
        self.assertAlmostEqual(shown["price"], direct, places=1)

    def test_the_card_lists_the_kept_and_the_screened_out_terms(self):
        screening = {"candidates": 3, "kept": 1, "terms": {
            SUPERMARKET: {"status": "kept", "reason": "", "beta": 0.004, "p": 0.01, "effect_per_sd": 0.08, "vif": 1.2},
            "walk:shop": {"status": "dropped", "reason": "redundant with walk:supermarket (|r| = 0.99 >= 0.9)"},
            "walk:park": {"status": "dropped", "reason": "too little variation (sd 0.00 < 1 score points)"}}}
        PriceModel.objects.filter(pk=self.model.pk).update(screening=screening)
        self._supermarket(self.building, NEAR_M)
        property_price.reprice()
        model = views._modelled_price_indicators(self._mp())["mp_model"]
        self.assertEqual([(t["category"], t["mode"]) for t in model["kept"]], [("supermarket", "walk")])
        self.assertEqual({t["term"] for t in model["dropped"]}, {"walk:shop", "walk:park"})
        self.assertEqual((model["candidates"], model["id"]), (3, self.model.pk))

    def test_card_without_a_fit_says_so_and_stays_unavailable(self):
        PriceModel.objects.update(isActive=False)
        indicators = views._modelled_price_indicators(self._mp())
        self.assertFalse(indicators["mp_available"])
        self.assertFalse(indicators["mp_has_model"])

    def test_panel_renders_the_card_without_market_or_accessibility_sliders(self):
        self._supermarket(self.building, NEAR_M)
        property_price.reprice()
        url = reverse("housing:housing_indicators", args=["neighborhood", self.hood.pk, 2025])
        response = Client().get(url, HTTP_HX_REQUEST="true")
        self.assertNotContains(response, 'id="market-growth-slider"')
        self.assertNotContains(response, 'id="beta-slider"')
        self.assertNotContains(response, 'id="access-delta-slider"')
        self.assertNotContains(response, "Accessibility Effect")
        self.assertNotContains(response, "Accessibility Change")
        self.assertNotContains(response, "NVM")
        self.assertContains(response, "Modelled Price")
        self.assertNotContains(response, "Fit price model")           # staff only
        self.assertNotContains(response, "data-add-amenity")
        staff = get_user_model().objects.create_user("s", password="x", is_staff=True)
        client = Client()
        client.force_login(staff)
        html = client.get(url, HTTP_HX_REQUEST="true").content.decode()
        self.assertIn("Fit price model", html)
        self.assertIn('data-add-amenity="builtup.Facility"', html)
        self.assertNotIn("Fit on neighborhoods", html)
        self.assertNotIn("data-price-model-unit", html)

    def test_recalculate_ignores_the_removed_parameters(self):
        self._supermarket(self.building, NEAR_M)
        property_price.reprice()
        url = reverse("housing:recalculate_indicators", args=["neighborhood", self.hood.pk, 2025])
        response = Client().get(url, {"market_growth": "999", "beta_mult": "-5", "access_delta": "50"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Modelled Price")
        self.assertContains(response, chain.PRICE_LABEL)


@tag("slow")
class PriceModelEndpointTests(TestCase):
    def setUp(self):
        self.staff = get_user_model().objects.create_user("staff", password="x", is_staff=True)
        self.url_fit = reverse("housing:price_model_fit")
        self.url_reprice = reverse("housing:price_model_reprice")

    def test_only_staff_may_fit_or_reprice(self):
        client = Client()
        self.assertEqual(client.post(self.url_fit).status_code, 403)
        self.assertEqual(client.post(self.url_reprice).status_code, 403)
        self.assertEqual(client.get(self.url_fit).status_code, 405)

    def test_a_fit_that_cannot_be_made_is_a_409_with_the_reason(self):
        client = Client()
        client.force_login(self.staff)
        response = client.post(self.url_fit)
        self.assertEqual(response.status_code, 409)
        self.assertIn("WOZ", response.json()["error"])

    def test_reprice_without_a_fit_is_a_409(self):
        client = Client()
        client.force_login(self.staff)
        self.assertEqual(client.post(self.url_reprice).status_code, 409)

    def test_exploratory_mode_is_passed_on_and_never_applied(self):
        client = Client()
        client.force_login(self.staff)
        fit = price_model.fit_hedonic(synthetic(n=3, cities=False), use_controls=False, exploratory=True, **FAST)
        with mock.patch.object(price_model, "build_rows", return_value=(synthetic(n=3, cities=False), [], [])), \
                mock.patch.object(postcode_woz, "prepare"), \
                mock.patch.object(price_model, "latest_woz_year", return_value=2024), \
                mock.patch.object(price_model, "fit_hedonic", return_value=fit) as fitted, \
                mock.patch.object(property_price, "reprice") as reprice:
            body = client.post(self.url_fit, {"mode": "exploratory"}).json()
        self.assertEqual(fitted.call_args.kwargs, {"use_controls": False, "exploratory": True, "cluster_name": "neighborhood"})
        self.assertTrue(body["exploratory"])
        self.assertEqual(body["repriced"], 0)
        self.assertIsNone(PriceModel.active())
        self.assertEqual(PriceModel.objects.count(), 1)
        reprice.assert_not_called()

    def test_a_unit_is_not_a_parameter_any_more(self):
        client = Client()
        client.force_login(self.staff)
        with mock.patch.object(price_model, "fit_and_store", side_effect=price_model.PriceModelError("stop")) as fitted:
            client.post(self.url_fit, {"unit": "neighborhood"})
        self.assertEqual(fitted.call_args.kwargs, {"use_controls": True, "exploratory": False})

    def test_a_fit_is_stored_activated_and_reported(self):
        client = Client()
        client.force_login(self.staff)
        fit = price_model.fit_hedonic(synthetic(), **FAST)
        with mock.patch.object(price_model, "build_rows", return_value=(synthetic(), [], [])), \
                mock.patch.object(postcode_woz, "prepare"), \
                mock.patch.object(price_model, "latest_woz_year", return_value=2024), \
                mock.patch.object(price_model, "fit_hedonic", return_value=fit):
            first = client.post(self.url_fit).json()
            second = client.post(self.url_fit).json()
        self.assertEqual(PriceModel.objects.count(), 2)
        self.assertEqual(list(PriceModel.objects.filter(isActive=True).values_list("pk", flat=True)), [second["id"]])
        self.assertEqual(PriceModel.active().pk, second["id"])
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(second["label"], chain.PRICE_LABEL)
        self.assertEqual((second["terms_kept"], second["terms_candidates"]), (2, 5))
        self.assertEqual(PriceModel.active().wozYear, 2024)
        self.assertEqual(sorted(PriceModel.active().betas), sorted([SUPERMARKET, STATION]))


class BuildingAgeTests(SimpleTestCase):
    PRED = {"controls": {"buildingAge": -0.004}}

    def test_age_is_the_year_minus_the_construction_year(self):
        self.assertEqual(chain.building_age(1970, 2026), 56)
        self.assertIsNone(chain.building_age(None, 2026))

    def test_a_building_ages_by_its_own_construction_year(self):
        factor = lambda cy, year, base=2024: chain.building_age_factor(self.PRED, cy, year, base)
        self.assertAlmostEqual(factor(1970, 2034), math.exp(-0.04))
        self.assertEqual(factor(1970, 2024), 1.0)                       # parity: the WOZ year is the stored price
        self.assertEqual(factor(None, 2034), 1.0)                       # no year: the fit's mean age, which does not age
        self.assertEqual(factor(1005, 2034), 1.0)                       # BAG placeholder
        self.assertIsNone(factor(2040, 2034))                           # not built yet in the scenario year
        self.assertEqual(chain.building_age_factor({"controls": {}}, 1970, 2034, 2024), 1.0)
        self.assertEqual(factor(1970, None), 1.0)

    def test_mean_factor_weights_the_groups_by_their_stored_prices_and_skips_unbuilt_ones(self):
        groups = [(1970, 3000.0, 1), (None, 1000.0, 1), (2040, 9000.0, 3)]
        expected = (3000.0 * math.exp(-0.04) + 1000.0) / 4000.0
        self.assertAlmostEqual(chain.mean_age_factor(self.PRED, groups, 2034, 2024), expected)
        self.assertEqual(chain.mean_age_factor(self.PRED, groups, 2024, 2024), 1.0)
        self.assertEqual(chain.mean_age_factor(self.PRED, None, 2034, 2024), 1.0)

    def test_mean_factor_equals_repricing_each_building_at_the_scenario_year(self):
        pred = {"form": "linear", "intercept": 7.0, "terms": {SUPERMARKET: 0.004}, "cities": {}, "smearing": 1.0,
                "controls": {"buildingAge": -0.004}, "control_means": {"buildingAge": 50.0}}
        price = lambda cy, year: chain.modelled_price_per_sqm(
            pred, {SUPERMARKET: 60.0}, {"buildingAge": chain.building_age(cy, year)}, None)
        years = [1930, 1970, 2005]
        groups = [(cy, price(cy, 2024), 1) for cy in years]
        scenario = sum(price(cy, 2040) for cy in years) / 3
        stored = sum(price(cy, 2024) for cy in years) / 3
        self.assertAlmostEqual(stored * chain.mean_age_factor(pred, groups, 2040, 2024), scenario)


class ResidualBandTests(SimpleTestCase):
    def test_bands_are_weighted_quantiles_with_their_mean_residual(self):
        x = list(range(1, 41))
        residual = [0.1 if v <= 20 else -0.1 for v in x]
        bands = price_model.residual_bands(x, residual, [1.0] * 40, bands=4, min_areas=5)
        self.assertEqual([b["n"] for b in bands], [10, 10, 10, 10])
        self.assertEqual((bands[0]["lo"], bands[0]["hi"], bands[0]["x"]), (1, 10, 5.5))
        self.assertEqual([b["residual"] for b in bands], [0.1, 0.1, -0.1, -0.1])

    def test_equal_values_stay_in_one_band_and_thin_bands_are_dropped(self):
        x = [0.0] * 30 + [1.0, 2.0, 3.0, 4.0]
        bands = price_model.residual_bands(x, [0.0] * 34, [1.0] * 34, bands=4, min_areas=5)
        self.assertEqual([(b["lo"], b["hi"], b["n"]) for b in bands], [(0, 0, 30)])

    def test_partial_residual_point_sits_on_the_curve_plus_the_band_residual(self):
        pred = {"form": "linear", "terms": {}, "controls": {"ses": 0.5}, "control_means": {"ses": 0.0}}
        point = chain.partial_residual_points(pred, "ses", [{"x": 1.0, "residual": 0.1}])[0]
        self.assertAlmostEqual(point[1], (math.exp(0.5 + 0.1) - 1) * 100)

    def test_a_control_that_the_amenity_terms_explain_has_a_high_vif_and_correlation(self):
        import pandas as pd
        rng = np.random.default_rng(1)
        a = rng.normal(size=200)
        frame = pd.DataFrame({"walk__shop": a, "distCentre_km": -a + rng.normal(scale=0.1, size=200),
                              "ses": rng.normal(size=200), "weight": np.ones(200)})
        out = price_model.control_collinearity(frame, ["walk:shop"], ["distCentre_km", "ses"])
        self.assertGreater(out["distCentre_km"]["vif"], 10)
        self.assertGreater(abs(out["distCentre_km"]["max_corr"]), 0.9)
        self.assertEqual(out["distCentre_km"]["max_corr_term"], "walk:shop")
        self.assertLess(out["ses"]["vif"], 2)


class ModelInputTests(TestCase):
    def test_building_controls_of_a_postcode_area(self):
        city = make_city(id=503, cityName="Delft")
        make_neighborhood(id="BU05030101", city=city)
        Building.objects.create(id=1, buildingType="residential", usageFunction=DWELLING, constructionYear=1970,
                                energyLabel="C", geom=make_polygon(257000.0, 470000.0, 30))
        Building.objects.create(id=2, buildingType="residential", usageFunction=DWELLING, constructionYear=1005,
                                energyLabel="A", geom=make_polygon(257200.0, 470000.0, 30))
        for building, code, x in ((1, "7511 AA", 257000.0), (2, "7511AA", 257200.0)):
            Property.objects.create(name="a", grossArea=60, usageFunction=DWELLING, postalCode=code, building_id=building,
                                    geom=Point(x, 470000.0, srid=SRID))
        controls = postcode_woz.building_controls(["7511AA"])["7511AA"]
        self.assertEqual(controls["constructionYear"], 1970)              # the 1005 placeholder is ignored
        self.assertAlmostEqual(controls["energyLabel"], (price_model.ENERGY_ORDINAL["C"] + price_model.ENERGY_ORDINAL["A"]) / 2)

    def test_coverage_boundary_and_more_bag_than_cbs(self):
        class Row:
            def __init__(self, dwellings, area_dwellings):
                self.postcode6, self.dwellings, self.areaDwellings = "x", dwellings, area_dwellings
        kept, excluded = price_model.split_by_coverage([Row(1000, 800), Row(1000, 799), Row(1000, 1220), Row(None, 50)])
        self.assertEqual(len(kept), 2)          # exactly 80 % and more BAG dwellings than the CBS stock both stay
        self.assertEqual(len(excluded), 2)

    def test_a_fit_that_lacks_areas_names_the_excluded_ones(self):
        staff = get_user_model().objects.create_user("c", password="x", is_staff=True)
        excluded = [{"id": "7511AA", "coverage": 0.04, "area_dwellings": 43, "dwellings": 1000}]
        client = Client()
        client.force_login(staff)
        with mock.patch.object(price_model, "build_rows", return_value=(synthetic(n=2, cities=False), [], excluded)), \
                mock.patch.object(postcode_woz, "prepare"), \
                mock.patch.object(price_model, "latest_woz_year", return_value=2024):
            response = client.post(reverse("housing:price_model_fit"))
        self.assertEqual(response.status_code, 409)
        self.assertIn("1 areas were left out", response.json()["error"])
        self.assertIn("80%", response.json()["error"])

    def test_latest_woz_year_is_the_newest_year_with_baselines_of_every_kind(self):
        self.assertIsNone(price_model.latest_woz_year())
        full = dict(avgWOZ_EUR=450_000.0, meanArea_sqm=90.0, baselineAccessWalk=50.0, baselineAccessBike=50.0)
        PostcodePrice.objects.create(postcode6="7511AA", year=2023, baselineCategories={SUPERMARKET: 50.0}, **full)
        PostcodePrice.objects.create(postcode6="7511AA", year=2024, avgWOZ_EUR=450_000.0, meanArea_sqm=90.0,
                                     baselineAccessWalk=50.0, baselineCategories={SUPERMARKET: 50.0})   # no bike baseline
        PostcodePrice.objects.create(postcode6="7511AA", year=2025, baselineCategories={}, **full)       # no term baselines
        self.assertEqual(price_model.latest_woz_year(), 2023)
        PostcodePrice.objects.create(postcode6="7511AB", year=2025, baselineCategories={SUPERMARKET: 50.0}, **full)
        self.assertEqual(price_model.latest_woz_year(), 2025)           # the newest year available, not the year before


class PostcodeFitTests(TestCase):
    """PC6 postcode areas as the fitting unit: the rows, the frozen baselines and the repricing."""

    def setUp(self):
        self.city = make_city(id=153, cityName="Enschede", geom=make_polygon(257000.0, 470000.0, 2000))
        self.hood = make_neighborhood(id="BU01530101", city=self.city, geom=make_polygon(257000.0, 470000.0, 1000))
        NeighborhoodSocialProfile.objects.create(neighborhood=self.hood, socioEconomicStatus=0.4, geom=self.hood.geom)
        self.building = Building.objects.create(id=1, buildingType="residential", usageFunction=DWELLING, constructionYear=1970,
                                                energyLabel="C", geom=make_polygon(257000.0, 470000.0, 30))
        self.other = Building.objects.create(id=2, buildingType="residential", usageFunction=DWELLING, constructionYear=1950,
                                             energyLabel="A", geom=make_polygon(257200.0, 470000.0, 30))
        self.area = Postcode6.objects.create(
            code="7511AA", dataYear=2023, meanWOZ_EUR=360_000.0, dwellings=10, multiFamilyDwellings=5, rental_pct=40.0,
            geom=make_polygon(257000.0, 470000.0, 100))
        self.area2 = Postcode6.objects.create(
            code="7511AB", dataYear=2023, meanWOZ_EUR=450_000.0, dwellings=10, multiFamilyDwellings=0, rental_pct=10.0,
            geom=make_polygon(257200.0, 470000.0, 100))
        for i in range(10):    # the BAG postcode comes with a space in some sources
            self._dwelling(257000.0 + i, "7511 AA", building=self.building)
            self._dwelling(257200.0 + i, "7511AB", area=100.0, building=self.other)
        for building, metres, score_walk, score_bike in ((self.building, NEAR_M, 50.0, 60.0), (self.other, 1000.0, 70.0, 80.0)):
            for mode, score in (("walk", score_walk), ("bike", score_bike)):
                Accessibility.objects.create(building=building, mode=mode, score=score, method="m1",
                                             distances={"supermarket": [metres]},
                                             network_snapshot=datetime.date(2026, 11, 1),
                                             geom=Point(257000.0, 470000.0, srid=SRID))

    def _dwelling(self, x, postal_code, area=90.0, building=None):
        return Property.objects.create(name="p", grossArea=area, usageFunction=DWELLING, postalCode=postal_code, building=building,
                                       geom=Point(x, 470000.0, srid=SRID))

    def test_prepare_writes_one_row_per_area_with_the_per_m2_value_and_the_baselines(self):
        rows = postcode_woz.prepare()
        self.assertEqual(len(rows), 2)
        row = PostcodePrice.objects.get(postcode6="7511AA", year=2023)
        self.assertAlmostEqual(row.woz_per_sqm, 4000.0)                  # 360 000 / 90 m2
        self.assertEqual((row.postcode4, row.areaDwellings, row.dwellings), ("7511", 10, 10))
        self.assertAlmostEqual(row.multiFamilyShare_pct, 50.0)
        self.assertEqual(row.rentalShare_pct, 40.0)
        self.assertEqual((row.neighborhood_id, row.city_id), (self.hood.pk, 153))
        self.assertEqual((row.baselineAccessWalk, row.baselineAccessBike, row.baselineMethod), (50.0, 60.0, "m1"))
        self.assertEqual(row.method, chain.WOZ_METHOD)

    def test_the_baseline_of_every_term_is_the_mean_value_of_the_area(self):
        postcode_woz.prepare()
        near = PostcodePrice.objects.get(postcode6="7511AA").baselineCategories
        far = PostcodePrice.objects.get(postcode6="7511AB").baselineCategories
        self.assertEqual(len(near), len(chain.candidate_terms()))
        self.assertEqual(near["walk:supermarket"], 100.0)                 # NEAR_M: inside the full-value distance
        self.assertAlmostEqual(far["walk:supermarket"], round(value_at("supermarket", 1000.0), 2))
        self.assertAlmostEqual(far["bike:supermarket"], round(value_at("supermarket", 1000.0, "bike"), 2))
        self.assertEqual(near["walk:train_station"], 0.0)                 # none reachable

    def test_the_baseline_is_frozen_but_the_statistics_are_refreshed(self):
        postcode_woz.prepare()
        Accessibility.objects.filter(building=self.building, mode="walk").update(score=90.0, distances={"supermarket": [1500.0]})
        Postcode6.objects.filter(code="7511AA").update(meanWOZ_EUR=450_000.0)
        postcode_woz.prepare()
        row = PostcodePrice.objects.get(postcode6="7511AA")
        self.assertEqual(PostcodePrice.objects.count(), 2)               # updated, not duplicated
        self.assertEqual(row.baselineAccessWalk, 50.0)                   # frozen
        self.assertEqual(row.baselineCategories["walk:supermarket"], 100.0)   # frozen
        self.assertAlmostEqual(row.woz_per_sqm, 5000.0)                  # refreshed

    def test_a_row_frozen_before_the_terms_existed_gets_them_once_and_keeps_its_scores(self):
        postcode_woz.prepare()
        PostcodePrice.objects.filter(postcode6="7511AA").update(baselineCategories={}, baselineAccessWalk=55.0)
        postcode_woz.prepare()
        row = PostcodePrice.objects.get(postcode6="7511AA")
        self.assertEqual(row.baselineCategories["walk:supermarket"], 100.0)
        self.assertEqual(row.baselineAccessWalk, 55.0)                   # the aggregate score stays as it was frozen

    def test_prepare_without_postcode_areas_says_what_to_import(self):
        Postcode6.objects.all().delete()
        with self.assertRaisesRegex(ValueError, "PC6"):
            postcode_woz.prepare()

    def test_a_suppressed_woz_value_gives_no_row(self):
        Postcode6.objects.filter(code="7511AB").update(meanWOZ_EUR=None)
        self.assertEqual([r.postcode6 for r in postcode_woz.prepare()], ["7511AA"])

    def test_the_newest_statistics_year_is_prepared_by_default(self):
        Postcode6.objects.filter(code="7511AA").update(dataYear=2024)
        self.assertEqual(postcode_woz.latest_year(), 2024)
        self.assertEqual({r.year for r in postcode_woz.prepare()}, {2024})

    def test_rows_carry_the_terms_the_controls_the_cluster_and_the_weight(self):
        postcode_woz.prepare()
        rows, price_rows, excluded = price_model.build_rows(2023)
        row = next(r for r in rows if r["id"] == "7511AA")
        self.assertEqual((row["city"], row["cluster"], row["weight"]), (153, self.hood.pk, 10))   # clustered by the neighborhood under the area
        self.assertAlmostEqual(row["lnPrice"], math.log(4000.0))
        self.assertEqual(row["terms"]["walk:supermarket"], 100.0)
        self.assertEqual(len(row["terms"]), len(chain.candidate_terms()))
        self.assertAlmostEqual(row["apartmentShare"], 0.5)
        self.assertAlmostEqual(row["rentalShare"], 0.4)
        self.assertEqual(row["buildingAge"], 2023 - 1970)       # age in the WOZ year of the fit
        self.assertEqual(row["ageBand_50_65"], 1.0)             # 53 years old
        self.assertEqual(sum(row[name] for name in chain.AGE_BAND_CONTROLS), 1.0)
        self.assertEqual(row[chain.DWELLING_AREA], 90.0)
        self.assertEqual(row["energyLabel"], price_model.ENERGY_ORDINAL["C"])
        self.assertEqual(row["ses"], 0.4)
        self.assertNotIn("distCentre_km", row)                  # screened out of the model
        self.assertEqual(excluded, [])
        self.assertEqual(len(price_rows), 2)

    def test_an_area_with_a_thin_bag_sample_is_left_out(self):
        Postcode6.objects.filter(code="7511AB").update(dwellings=1000)       # 10 BAG dwellings of 1 000 in the CBS stock
        postcode_woz.prepare()
        rows, _price_rows, excluded = price_model.build_rows(2023)
        self.assertEqual([r["id"] for r in rows], ["7511AA"])
        self.assertEqual([(e["id"], e["coverage"]) for e in excluded], [("7511AB", 0.01)])

    PREDICTION = {"form": "linear", "intercept": 7.0, "terms": {SUPERMARKET: 0.004}, "controls": {},
                  "control_means": {}, "cities": {"153": 0.0}, "smearing": 1.0}

    def _model(self):
        return PriceModel.objects.create(n=100, wozYear=2023, form="linear", isActive=True,
                                         termBetas=self.PREDICTION["terms"], prediction=self.PREDICTION)

    def test_a_pc6_fit_prices_each_dwelling_by_its_own_variables_not_its_postcode_woz(self):
        postcode_woz.prepare()
        model = self._model()
        Accessibility.objects.filter(building=self.building, mode="walk").update(distances={"supermarket": [1000.0]})
        written = property_price.reprice(building_ids=[self.building.pk, self.other.pk])
        self.assertEqual(written, 20)
        home = Property.objects.filter(building=self.building).first()
        self.assertAlmostEqual(home.modelledPrice_EUR_per_sqm, round(math.exp(7.0 + 0.004 * value_at("supermarket", 1000.0)), 2), places=2)
        self.assertEqual(home.priceModel_id, model.pk)
        neighbour = Property.objects.filter(building=self.other).first()     # the same distance, in the area with a higher WOZ value
        self.assertAlmostEqual(neighbour.modelledPrice_EUR_per_sqm, home.modelledPrice_EUR_per_sqm, places=2)
        self.assertEqual(chain.PRICE_LABEL in home.priceMethod, True)

    def test_the_controls_of_the_postcode_area_and_the_dwelling_reach_the_price(self):
        postcode_woz.prepare()
        prediction = {**self.PREDICTION, "controls": {"apartmentShare": 0.1, "rentalShare": 0.2, "energyLabel": 0.05,
                                                       "distCentre_km": -0.3, "ses": 0.4},
                      "control_means": {"apartmentShare": 0.0, "rentalShare": 0.0, "energyLabel": 0.0, "distCentre_km": 0.0, "ses": 0.0}}
        PriceModel.objects.create(n=100, wozYear=2023, form="linear", isActive=True, termBetas=prediction["terms"], prediction=prediction)
        property_price.reprice()
        home = Property.objects.filter(building=self.building).first()
        expected = math.exp(7.0 + 0.004 * 100.0 + 0.1 * 0.5 + 0.2 * 0.4 + 0.05 * price_model.ENERGY_ORDINAL["C"]
                            - 0.3 * (math.hypot(home.geom.x - 257000.0, home.geom.y - 470000.0) / 1000.0) + 0.4 * 0.4)
        self.assertAlmostEqual(home.modelledPrice_EUR_per_sqm, round(expected, 2), places=1)

    def test_a_dwelling_with_an_unknown_postcode_keeps_its_stored_value(self):
        postcode_woz.prepare()
        self._model()
        stray = self._dwelling(257005.0, "9999ZZ", building=self.building)
        Property.objects.filter(pk=stray.pk).update(modelledPrice_EUR_per_sqm=1234.0)
        property_price.reprice()
        self.assertEqual(Property.objects.get(pk=stray.pk).modelledPrice_EUR_per_sqm, 1234.0)

    def test_the_dashboard_of_a_postcode_unit_counts_only_its_own_dwellings(self):
        postcode_woz.prepare()
        self._model()
        property_price.reprice()
        summary, model = property_price.unit_summary([self.hood.pk], postcode_prefix="7511AA")
        self.assertEqual(summary["priced"], 10)
        self.assertAlmostEqual(summary["stored_mean"], math.exp(7.0 + 0.004 * 100.0), places=1)
        self.assertAlmostEqual(summary["level_mean"], 4000.0, places=1)
        self.assertEqual(model.betas, {SUPERMARKET: 0.004})
        everything, _model = property_price.unit_summary([self.hood.pk])
        self.assertEqual(everything["priced"], 20)
        self.assertAlmostEqual(everything["level_mean"], 4250.0, places=1)

    def test_there_is_no_neighborhood_fit(self):
        self.assertFalse(hasattr(price_model, "_neighborhood_rows"))
        self.assertFalse(hasattr(price_model, "latest_neighborhood_year"))
        self.assertNotIn("unit", [f.name for f in PriceModel._meta.get_fields()])
        with self.assertRaises(TypeError):
            price_model.fit_and_store(unit="neighborhood")
        for field in ("baselineAccessWalk", "baselineAccessBike", "baselineMethod", "baselineSnapshot"):
            self.assertNotIn(field, [f.name for f in WOZValue._meta.get_fields()])


class RefreezeTests(PostcodeFitTests):
    """The baselines can be frozen again after the accessibility was recomputed with other settings."""

    def test_refreeze_overwrites_the_baselines_and_prepare_alone_does_not(self):
        postcode_woz.prepare()
        Accessibility.objects.filter(building=self.building, mode="walk").update(distances={"supermarket": [1500.0]})
        postcode_woz.prepare()
        self.assertEqual(PostcodePrice.objects.get(postcode6="7511AA").baselineCategories["walk:supermarket"], 100.0)
        postcode_woz.prepare(refreeze=True)
        row = PostcodePrice.objects.get(postcode6="7511AA")
        self.assertAlmostEqual(row.baselineCategories["walk:supermarket"], round(value_at("supermarket", 1500.0), 2))

    def test_the_endpoint_is_staff_only_and_reports(self):
        url = reverse("housing:price_model_refreeze")
        self.assertEqual(Client().post(url).status_code, 403)
        staff = get_user_model().objects.create_user("r", password="x", is_staff=True)
        client = Client()
        client.force_login(staff)
        self.assertEqual(client.get(url).status_code, 405)
        body = client.post(url).json()
        self.assertIn("2 postcode areas", body["message"])


class ControlRowsTests(SimpleTestCase):
    def test_the_card_quotes_the_price_change_per_step_of_each_control(self):
        model = PriceModel(
            spec={"controls": ["constructionYear", "energyLabel"], "dropped_controls": ["ses", "rentalShare"], "controls_requested": True},
            coefficients={"constructionYear": {"coef": 0.002, "p": 0.01}, "energyLabel": {"coef": 0.03, "p": 0.2}})
        kept, dropped = views._control_rows(model)
        by_name = {c["control"]: c for c in kept}
        self.assertAlmostEqual(by_name["constructionYear"]["effect_pct"], (math.exp(0.02) - 1) * 100)   # +10 years
        self.assertEqual(by_name["constructionYear"]["step"], "+10 years")
        self.assertAlmostEqual(by_name["energyLabel"]["effect_pct"], (math.exp(0.03) - 1) * 100)
        self.assertEqual([c["control"] for c in dropped], ["ses", "rentalShare"])

    def test_a_fit_without_controls_lists_none_as_dropped(self):
        model = PriceModel(spec={"controls": [], "dropped_controls": list(price_model.CONTROLS), "controls_requested": False}, coefficients={})
        self.assertEqual(views._control_rows(model), ([], []))


class ResponseCurveTests(SimpleTestCase):
    """chain.response_curve: the stored equation drawn, one variable at a time."""

    PREDICTION = {"form": "log1p", "terms": {"walk:supermarket": 0.5}, "controls": {"buildingAge": -0.004},
                  "control_means": {"buildingAge": 40.0}}

    def test_term_curve_is_zero_at_score_zero_and_bends_with_log1p(self):
        curve = dict(chain.response_curve(self.PREDICTION, "walk:supermarket"))
        self.assertEqual(curve[0], 0.0)
        self.assertAlmostEqual(curve[100], (math.exp(0.5 * math.log1p(100)) - 1) * 100, places=6)
        self.assertGreater(curve[10] - curve[0], curve[100] - curve[90])   # concave: log1p

    def test_age_curve_is_zero_at_the_mean_age(self):
        curve = dict(chain.response_curve(self.PREDICTION, "buildingAge"))
        self.assertAlmostEqual(curve[40], 0.0, places=9)
        self.assertAlmostEqual(curve[100], (math.exp(-0.004 * 60) - 1) * 100, places=6)

    def test_unknown_variable_has_no_curve(self):
        self.assertEqual(chain.response_curve(self.PREDICTION, "walk:park"), [])
        self.assertEqual(chain.response_curve({}, "buildingAge"), [])
        self.assertEqual(chain.response_curve(self.PREDICTION, "ses"), [])   # not in the fit

    def test_every_control_of_the_fit_gets_a_curve_through_zero_at_its_mean(self):
        prediction = {"form": "linear", "terms": {}, "controls": {"apartmentShare": 0.3, "energyLabel": 0.02, "ses": 0.1, "distCentre_km": -0.01},
                      "control_means": {"apartmentShare": 0.5, "energyLabel": 5.0, "ses": 0.0, "distCentre_km": 6.0}}
        for name in prediction["controls"]:
            curve = chain.response_curve(prediction, name)
            self.assertGreater(len(curve), 5, name)
            self.assertTrue(any(abs(pct) < 1e-9 for _x, pct in curve), name)   # the mean lies on the grid


# ── era bands of the building age ────────────────────────────────────

class AgeBandTests(SimpleTestCase):
    BANDS = {"ageBand_20_35": -0.01, "ageBand_35_50": -0.15, "ageBand_50_65": -0.14, "ageBand_65_85": -0.19, "ageBand_85_up": -0.28}
    PRED = {"controls": BANDS, "control_means": {"ageBand_20_35": 0.1, "ageBand_35_50": 0.3, "ageBand_50_65": 0.1,
                                                 "ageBand_65_85": 0.2, "ageBand_85_up": 0.3}}

    def test_each_age_is_in_exactly_one_band_and_the_youngest_is_the_reference(self):
        expect = {0: None, 19.9: None, 20: "ageBand_20_35", 34.9: "ageBand_20_35", 35: "ageBand_35_50", 64: "ageBand_50_65",
                  65: "ageBand_65_85", 85: "ageBand_85_up", 163: "ageBand_85_up", -4: None}
        for age, band in expect.items():
            dummies = chain.age_band_dummies(age)
            self.assertEqual(sum(dummies.values()), 0.0 if band is None else 1.0, age)
            if band:
                self.assertEqual(dummies[band], 1.0, age)

    def test_no_age_gives_no_indicator_so_the_fit_mean_is_used(self):
        self.assertEqual(set(chain.age_band_dummies(None).values()), {None})
        controls = {"ageBand_20_35": 0.0}
        self.assertEqual(chain.age_effect(self.PRED, None), None)
        self.assertEqual(controls, {"ageBand_20_35": 0.0})

    def test_the_age_effect_is_the_coefficient_of_the_band(self):
        self.assertEqual(chain.age_effect(self.PRED, 10), 0.0)
        self.assertEqual(chain.age_effect(self.PRED, 40), -0.15)
        self.assertEqual(chain.age_effect(self.PRED, 120), -0.28)

    def test_a_building_steps_down_when_it_crosses_into_an_older_band_and_not_inside_one(self):
        factor = lambda cy, year: chain.building_age_factor(self.PRED, cy, year, 2024)
        self.assertAlmostEqual(factor(1990, 2030), math.exp(-0.15 - (-0.01)))    # 34 -> 40 years
        self.assertEqual(factor(1970, 2030), 1.0)                               # 54 -> 60, same band
        self.assertEqual(factor(1985, 2028), 1.0)                               # 39 -> 43, same band

    def test_the_curve_variable_is_the_age_not_its_indicators(self):
        names = chain.curve_variables({**self.PRED, "controls": {**self.BANDS, "ses": 0.1}})
        self.assertEqual(names, ["buildingAge", "ses"])
        self.assertEqual(chain.curve_variables({"controls": {"buildingAge": -0.004}}), ["buildingAge"])   # a fit before the bands

    def test_the_age_curve_is_a_step_against_the_mean_of_the_fit(self):
        mean = sum(self.BANDS[b] * self.PRED["control_means"][b] for b in self.BANDS)
        self.assertAlmostEqual(chain.response_effect(self.PRED, "buildingAge", 40), -0.15 - mean)
        self.assertAlmostEqual(chain.response_effect(self.PRED, "buildingAge", 5), 0.0 - mean)
        steps = dict(chain.response_curve(self.PRED, "buildingAge"))
        self.assertGreater(steps[0], steps[100])                                # older is cheaper
        self.assertEqual(steps[70], steps[80])                                  # flat inside the band

    def test_an_equation_with_bands_prices_a_dwelling_by_its_band(self):
        prediction = {"form": "linear", "intercept": 8.0, "terms": {SUPERMARKET: 0.0}, "cities": {}, "smearing": 1.0,
                      "controls": self.BANDS, "control_means": self.PRED["control_means"]}
        price = lambda age: chain.modelled_price_per_sqm(prediction, {SUPERMARKET: 50.0}, chain.age_band_dummies(age), None)
        self.assertAlmostEqual(price(10), math.exp(8.0))
        self.assertAlmostEqual(price(40), math.exp(8.0 - 0.15))
        self.assertAlmostEqual(price(None), math.exp(8.0 + sum(self.BANDS[b] * self.PRED["control_means"][b] for b in self.BANDS)))


# ── zonal statistic of the surface model ─────────────────────────────

class ZonalStatisticTests(TestCase):
    """7511AA (x 256900-257100) sits on a flat roof of height 3 m; 7511AB (x 257100-257300) on alternating 0 / 10 m columns (std 5 m)."""

    def setUp(self):
        import tempfile

        import rasterio
        from rasterio.transform import from_origin

        from physicalEnv.models import DigitalSurfaceModel

        self.city = make_city(id=153, cityName="Enschede", geom=make_polygon(257000.0, 470000.0, 2000))
        self.hood = make_neighborhood(id="BU01530101", city=self.city, geom=make_polygon(257000.0, 470000.0, 1000))
        self.building = Building.objects.create(id=1, buildingType="residential", usageFunction=DWELLING, constructionYear=1970,
                                                energyLabel="C", geom=make_polygon(257000.0, 470000.0, 30))
        Building.objects.create(id=2, buildingType="residential", usageFunction=DWELLING, constructionYear=1970,
                                energyLabel="C", geom=make_polygon(257200.0, 470000.0, 30))
        for code, x, building in (("7511AA", 257000.0, 1), ("7511AB", 257200.0, 2)):
            Postcode6.objects.create(code=code, dataYear=2023, meanWOZ_EUR=360_000.0, dwellings=10, multiFamilyDwellings=5,
                                     rental_pct=40.0, geom=make_polygon(x, 470000.0, 100))
            for i in range(10):
                Property.objects.create(name="p", grossArea=90.0, usageFunction=DWELLING, postalCode=code, building_id=building,
                                        geom=Point(x + i, 470000.0, srid=SRID))
        for building in (1, 2):
            for mode in ("walk", "bike"):
                Accessibility.objects.create(building_id=building, mode=mode, score=50.0, method="m1", distances={"supermarket": [NEAR_M]},
                                             network_snapshot=datetime.date(2026, 11, 1), geom=Point(257000.0, 470000.0, srid=SRID))
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = f"{self.dir.name}/dsm.tif"
        data = np.full((200, 400), 3.0, dtype="float32")
        data[:, 200::2] = 10.0
        data[:, 201::2] = 0.0
        with rasterio.open(self.path, "w", driver="GTiff", height=200, width=400, count=1, dtype="float32", nodata=-9999.0,
                           crs=f"EPSG:{SRID}", transform=from_origin(256900.0, 470100.0, 1.0, 1.0)) as dst:
            dst.write(data, 1)
        self.surface = DigitalSurfaceModel.objects.create(year=2026, source="PDOK test", cog_path=self.path,
                                                           date=datetime.datetime(2026, 5, 1, tzinfo=datetime.timezone.utc))

    def test_the_standard_deviation_is_the_population_std_of_the_cells_inside(self):
        from housing.calculations import zonal

        flat, mixed = zonal.zonal_std(self.path, [make_polygon(257000.0, 470000.0, 100)[0], make_polygon(257200.0, 470000.0, 100)[0]], SRID)
        self.assertEqual(flat, (0.0, 200 * 200))
        self.assertAlmostEqual(mixed[0], 5.0)
        self.assertEqual(mixed[1], 200 * 200)

    def test_cell_std_needs_enough_cells_and_ignores_non_finite_ones(self):
        from housing.calculations import zonal

        self.assertEqual(zonal.cell_std([1.0, 2.0, 3.0]), (None, 3))
        values = [0.0, 10.0] * 100 + [float("nan"), float("inf")]
        self.assertEqual(zonal.cell_std(values), (5.0, 200))

    def test_an_area_outside_the_raster_or_with_too_few_cells_has_no_value(self):
        from housing.calculations import zonal

        outside, tiny = zonal.zonal_std(self.path, [make_polygon(260000.0, 470000.0, 100)[0], make_polygon(257000.0, 470000.0, 4)[0]], SRID)
        self.assertEqual(outside, (None, 0))
        self.assertEqual(tiny[0], None)

    def test_a_raster_in_another_crs_gives_the_same_statistic(self):
        import rasterio
        from rasterio.warp import Resampling, calculate_default_transform, reproject

        from housing.calculations import zonal

        path = f"{self.dir.name}/dsm_3857.tif"
        with rasterio.open(self.path) as src:
            transform, width, height = calculate_default_transform(src.crs, "EPSG:3857", src.width, src.height, *src.bounds, resolution=0.5)
            with rasterio.open(path, "w", driver="GTiff", height=height, width=width, count=1, dtype="float32", nodata=-9999.0,
                               crs="EPSG:3857", transform=transform) as dst:
                reproject(rasterio.band(src, 1), rasterio.band(dst, 1), resampling=Resampling.nearest)
        flat, = zonal.zonal_std(path, [make_polygon(257000.0, 470000.0, 80)[0]], SRID)
        self.assertAlmostEqual(flat[0], 0.0, places=3)
        self.assertGreater(flat[1], 100)

    def test_prepare_stores_the_statistic_with_its_source_and_method(self):
        from housing.calculations import zonal

        postcode_woz.prepare()
        flat, mixed = (PostcodePrice.objects.get(postcode6=code) for code in ("7511AA", "7511AB"))
        self.assertEqual(flat.dsmSd_m, 0.0)
        self.assertAlmostEqual(mixed.dsmSd_m, 5.0)
        self.assertEqual(mixed.dsmCells, 200 * 200)
        self.assertIn("PDOK test 2026, 2026-05-01, dsm.tif", mixed.dsmSource)
        self.assertEqual(mixed.dsmMethod, zonal.DSM_METHOD)

    def test_the_statistic_is_not_recomputed_until_the_surface_model_changes(self):
        from housing.calculations import zonal

        postcode_woz.prepare()
        with mock.patch.object(zonal, "zonal_std", wraps=zonal.zonal_std) as spy:
            postcode_woz.prepare()
            spy.assert_not_called()
            from physicalEnv.models import DigitalSurfaceModel

            DigitalSurfaceModel.objects.create(year=2027, source="PDOK test", cog_path=self.path)
            postcode_woz.prepare()
            spy.assert_called_once()
        self.assertIn("2027", PostcodePrice.objects.get(postcode6="7511AB").dsmSource)

    def test_an_area_no_surface_model_covers_is_stamped_without_a_value(self):
        Postcode6.objects.filter(code="7511AB").update(geom=make_polygon(260000.0, 470000.0, 100))
        postcode_woz.prepare()
        row = PostcodePrice.objects.get(postcode6="7511AB")
        self.assertIsNone(row.dsmSd_m)
        self.assertEqual(row.dsmCells, 0)
        self.assertTrue(row.dsmSource)

    def test_without_a_surface_model_file_nothing_is_written(self):
        from physicalEnv.models import DigitalSurfaceModel

        DigitalSurfaceModel.objects.all().delete()
        postcode_woz.prepare()
        self.assertIsNone(PostcodePrice.objects.get(postcode6="7511AA").dsmSd_m)
        self.assertEqual(PostcodePrice.objects.get(postcode6="7511AA").dsmSource, "")

    def test_the_rows_of_the_fit_carry_the_surface_variability_and_the_dwelling_area(self):
        postcode_woz.prepare()
        rows, _price_rows, _excluded = price_model.build_rows(2023)
        by_id = {r["id"]: r for r in rows}
        self.assertEqual(by_id["7511AA"][chain.DSM_SD], 0.0)
        self.assertAlmostEqual(by_id["7511AB"][chain.DSM_SD], 5.0)
        self.assertEqual(by_id["7511AB"][chain.DWELLING_AREA], 90.0)

    def test_a_dwelling_takes_the_variability_of_its_area_and_its_own_area_kept_inside_the_fits_range(self):
        postcode_woz.prepare()
        prediction = {"form": "linear", "intercept": 7.0, "terms": {SUPERMARKET: 0.0}, "cities": {"153": 0.0}, "smearing": 1.0,
                      "controls": {chain.DSM_SD: 0.05, chain.DWELLING_AREA: -0.002, "ageBand_50_65": -0.1},
                      "control_means": {chain.DSM_SD: 0.0, chain.DWELLING_AREA: 0.0, "ageBand_50_65": 0.0},
                      "control_ranges": {chain.DWELLING_AREA: [70.0, 80.0]}}
        PriceModel.objects.create(n=100, wozYear=2023, form="linear", isActive=True, termBetas=prediction["terms"], prediction=prediction)
        property_price.reprice()
        home = Property.objects.filter(postalCode="7511AB").first()
        expected = math.exp(7.0 + 0.05 * 5.0 - 0.002 * 80.0 - 0.1)       # 90 m2 is clipped to the fit's 80; 53 years old: 50-65 band
        self.assertAlmostEqual(home.modelledPrice_EUR_per_sqm, round(expected, 2), places=1)
        flat = Property.objects.filter(postalCode="7511AA").first()
        self.assertAlmostEqual(flat.modelledPrice_EUR_per_sqm, round(math.exp(7.0 - 0.002 * 80.0 - 0.1), 2), places=1)

    def test_dwelling_controls_ignore_an_area_outside_the_range_of_a_dwelling(self):
        inputs = {"city": 153, "neighborhood": None, "apartmentShare": None, "rentalShare": None, "dsmSd": 2.0}
        controls = property_price.dwelling_controls(inputs, (0.0, 0.0), (1970, "C"), {}, {}, ref_year=2023, area=5000.0,
                                                    ranges={chain.DWELLING_AREA: [50.0, 150.0]})
        self.assertIsNone(controls[chain.DWELLING_AREA])           # 5 000 m2 is no dwelling: the fit's mean is used
        self.assertEqual(controls[chain.DSM_SD], 2.0)
        self.assertEqual(controls["ageBand_50_65"], 1.0)
        inside = property_price.dwelling_controls(inputs, (0.0, 0.0), (1970, "C"), {}, {}, ref_year=2023, area=200.0,
                                                  ranges={chain.DWELLING_AREA: [50.0, 150.0]})
        self.assertEqual(inside[chain.DWELLING_AREA], 150.0)


class DeleteOldModelsTests(TestCase):
    def _fit(self, active):
        from housing.models import PriceModel
        return PriceModel.objects.create(n=10, wozYear=2023, isActive=active)

    def test_staff_deletes_all_but_the_active_fit(self):
        from django.contrib.auth import get_user_model
        from housing.models import PriceModel
        old, new = self._fit(False), self._fit(True)
        staff = get_user_model().objects.create_user("pm_staff", password="x", is_staff=True)
        self.client.force_login(staff)
        response = self.client.post("/housing/price-model/delete-old/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(PriceModel.objects.values_list("pk", flat=True)), [new.pk])

    def test_non_staff_is_refused_and_nothing_is_deleted(self):
        from housing.models import PriceModel
        self._fit(False), self._fit(True)
        self.assertEqual(self.client.post("/housing/price-model/delete-old/").status_code, 403)
        self.assertEqual(PriceModel.objects.count(), 2)

    def test_without_an_active_fit_nothing_is_deleted(self):
        from django.contrib.auth import get_user_model
        from housing.models import PriceModel
        self._fit(False)
        self.client.force_login(get_user_model().objects.create_user("pm_staff2", password="x", is_staff=True))
        self.assertEqual(self.client.post("/housing/price-model/delete-old/").status_code, 409)
        self.assertEqual(PriceModel.objects.count(), 1)
