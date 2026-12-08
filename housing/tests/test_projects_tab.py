"""The housing panel's Projects tab: list, edit and delete housing projects (housing/views.py)."""
import json

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from housing.models import HousingProject
from watersupply.tests.factories import make_neighborhood, make_polygon


class ProjectsTabTests(TestCase):

    def setUp(self):
        self.hood = make_neighborhood()
        self.city = self.hood.district.city.cityName
        self.project = HousingProject.objects.create(
            neighborhood=self.hood, year=2024, year_expected_completion=2030,
            project_name="Nieuwe wijk", project_description="", project_area=20_000,
            project_units=120, geom=make_polygon(257000.0, 470000.0, 50))
        User = get_user_model()
        self.staff = User.objects.create_user("staff", password="x", is_staff=True)
        self.user = User.objects.create_user("user", password="x")

    def _url(self, name, *extra):
        return reverse(f"housing:{name}", args=("city", self.city, *extra))

    def _edit_data(self, **overrides):
        data = {"project_name": "Renamed", "project_description": "Phase 2", "project_units": 150,
                "year_expected_completion": 2032, "status": "planned"}
        data.update(overrides)
        return data

    def test_list_shows_the_units_projects_with_buttons_for_staff_only(self):
        response = self.client.get(self._url("housing_projects"))
        self.assertContains(response, "Nieuwe wijk")
        self.assertContains(response, "2.0 ha")
        self.assertNotContains(response, "bi-trash")

        self.client.force_login(self.staff)
        response = self.client.get(self._url("housing_projects"))
        self.assertContains(response, "bi-pencil")
        self.assertContains(response, "bi-trash")

    def test_list_of_another_unit_is_empty(self):
        other = make_neighborhood(neighborhoodName="Elsewhere", geom=make_polygon(300000.0, 470000.0, 50))
        response = self.client.get(reverse("housing:housing_projects",
                                           args=("neighborhood", other.neighborhoodName)))
        self.assertContains(response, "No housing projects in Elsewhere")
        self.assertNotContains(response, "Nieuwe wijk")

    def test_panel_carries_the_projects_tab(self):
        response = self.client.get(reverse("housing:housing_indicators", args=("city", self.city, 2025)),
                                   HTTP_HX_REQUEST="true")
        self.assertContains(response, 'class="projects-tab"')
        self.assertContains(response, "Nieuwe wijk")

    def test_staff_edits_a_project(self):
        self.client.force_login(self.staff)
        self.assertContains(self.client.get(self._url("housing_project_edit", self.project.pk)), 'name="project_name"')

        response = self.client.post(self._url("housing_project_edit", self.project.pk), self._edit_data())

        self.assertContains(response, "Saved “Renamed”")
        self.assertEqual(json.loads(response["HX-Trigger"]), {"housing-project-changed": {"id": self.project.pk}})
        self.project.refresh_from_db()
        self.assertEqual((self.project.project_name, self.project.project_units, self.project.year_expected_completion,
                          self.project.project_description), ("Renamed", 150, 2032, "Phase 2"))

    def test_invalid_edit_returns_the_form_with_its_errors(self):
        self.client.force_login(self.staff)
        response = self.client.post(self._url("housing_project_edit", self.project.pk),
                                    self._edit_data(project_units=-5))
        self.assertContains(response, "cannot be negative", status_code=400)
        self.project.refresh_from_db()
        self.assertEqual(self.project.project_units, 120)

    def test_staff_deletes_a_project(self):
        self.client.force_login(self.staff)
        response = self.client.post(self._url("housing_project_delete", self.project.pk))
        self.assertContains(response, "Deleted “Nieuwe wijk”")
        self.assertFalse(HousingProject.objects.exists())

    def test_non_staff_cannot_edit_or_delete(self):
        self.client.force_login(self.user)
        response = self.client.post(self._url("housing_project_edit", self.project.pk), self._edit_data())
        self.assertEqual(response.status_code, 403)
        response = self.client.post(self._url("housing_project_delete", self.project.pk))
        self.assertEqual(response.status_code, 403)
        self.project.refresh_from_db()
        self.assertEqual(self.project.project_name, "Nieuwe wijk")

    def test_delete_needs_post_and_an_existing_project(self):
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(self._url("housing_project_delete", self.project.pk)).status_code, 405)
        self.assertEqual(self.client.post(self._url("housing_project_delete", 999999)).status_code, 404)
