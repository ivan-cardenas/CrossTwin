from django.urls import path

from .auth import staff_required
from .views import upload_geodata
from .views_external import get_external_data, start_external_import, get_admin_areas_geojson

app_name = "importer"
# Every importer view is staff-only (importer/auth.py): they write into all
# domain models and start external downloads.
urlpatterns = [
    path("", staff_required(upload_geodata), name="upload_geodata"),
    path("external/", staff_required(get_external_data), name="external_data"),
    path("external/import/", staff_required(json=True)(start_external_import), name="start_external_import"),
    path("external/areas/", staff_required(json=True)(get_admin_areas_geojson), name="admin_areas_geojson"),
]
