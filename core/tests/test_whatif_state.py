"""Slider positions remembered per visitor (core/whatif_state.py) and read by the indicator panels."""
from unittest import mock

from django.test import RequestFactory, SimpleTestCase, TestCase
from django.urls import reverse

from core import whatif_state
from mainMap.views_population import _water_inputs
from watersupply.tests.factories import make_city, make_consumption_capita


def _request(query=None, session=None):
    request = RequestFactory().get("/", query or {})
    request.session = {} if session is None else session
    return request


class WhatIfStateTests(SimpleTestCase):
    def test_remember_validates_numbers_tokens_and_ranges(self):
        request = _request()
        state = whatif_state.remember(request, {
            "consumption": "100", "rain_mm": "9999", "season": "dry", "climate": "bad value!",
            "mortgage_rate": "nan", "household_size": "abc", "unknown": "1"})
        self.assertEqual(state, {"consumption": 100.0, "season": "dry"})

    def test_every_panel_slider_is_remembered(self):
        request = _request()
        values = {"consumption": 120, "rain_mm": 30, "season": "wet", "treatment_eff": 95, "wq_sensitivity": 5, "climate": "2050_Hd", "climate_heat": "2050_Hd",
                  "ta_c": 25, "rh_pct": 60, "wind_ms": 3, "kdown_wm2": 700, "vegetation_pct": 20,
                  "household_size": 2.4, "alone_pct": 35, "mortgage_rate": 4.5, "hpi_long_run": 3,
                  "green_added_ha": 12, "energy_price_pct": 50, "tenure": "owner"}
        self.assertEqual(set(values), set(whatif_state.KEYS))
        stored = whatif_state.remember(request, {k: str(v) for k, v in values.items()})
        self.assertEqual(set(stored), set(values))

    def test_params_remembers_the_request_and_fills_the_rest(self):
        session = {}
        whatif_state.params(_request({"consumption": "100", "year": "2025"}, session))
        result = whatif_state.params(_request({"rain_mm": "40"}, session))
        self.assertEqual(result, {"rain_mm": "40", "consumption": 100.0})
        self.assertEqual(whatif_state.params(_request({"consumption": "150"}, session))["consumption"], "150")

    def test_reset_and_no_session(self):
        session = {}
        whatif_state.params(_request({"consumption": "100"}, session))
        whatif_state.reset(_request(session=session))
        self.assertEqual(whatif_state.read(_request(session=session)), {})
        bare = RequestFactory().get("/")
        self.assertEqual(whatif_state.remember(bare, {"consumption": "100"}), {})
        self.assertEqual(whatif_state.params(bare), {})


class SlidersAcrossPanelsTests(TestCase):
    def setUp(self):
        self.city = make_city()
        make_consumption_capita(city=self.city, year=2025, consumption_capita_L_d=135.0)

    def test_each_panel_recalculation_stores_its_sliders(self):
        self.client.get(reverse("watersupply:recalculate_indicators", args=("city", "Nowhere", 2025)),
                        {"consumption": 100, "rain_mm": 30, "season": "dry"})
        self.client.get(reverse("housing:recalculate_indicators", args=("city", "Nowhere", 2025)),
                        {"mortgage_rate": 4.5, "household_size": 2.4})
        self.client.get(reverse("builtup:recalculate_indicators", args=("city", "Nowhere", 2025)),
                        {"green_added_ha": 12})
        stored = self.client.session["whatif"]
        self.assertEqual(stored, {"consumption": 100.0, "rain_mm": 30.0, "season": "dry",
                                  "mortgage_rate": 4.5, "household_size": 2.4, "green_added_ha": 12.0})

    def test_a_panel_reads_what_another_stored(self):
        self.client.get(reverse("watersupply:recalculate_indicators", args=("city", "Nowhere", 2025)),
                        {"climate": "2050_Hd"})
        with mock.patch("watersupply.views.compute_indicators", return_value=({"province": None}, {})) as compute:
            self.client.get(reverse("watersupply:water_indicators", args=("city", "Nowhere", 2025)))
        self.assertEqual(compute.call_args.args[3]["climate"], "2050_Hd")

    def test_water_inputs_use_the_stored_consumption(self):
        self.assertEqual(_water_inputs(self.city, [], 2025)[0], 135.0)
        self.assertEqual(_water_inputs(self.city, [], 2025, consumption_override=100.0)[0], 100.0)

    def test_reset_endpoint_forgets_the_sliders_and_needs_post(self):
        self.client.get(reverse("watersupply:recalculate_indicators", args=("city", "Nowhere", 2025)),
                        {"consumption": 100})
        self.assertEqual(self.client.get(reverse("core:whatif-reset")).status_code, 405)
        self.assertEqual(self.client.post(reverse("core:whatif-reset")).status_code, 204)
        self.assertEqual(self.client.session.get("whatif", {}), {})
