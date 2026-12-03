from django.conf.urls import include

"""
URL configuration for DigitalTwin project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""

from django.contrib import admin
from django.urls import path

urlpatterns = [
    path("admin/", admin.site.urls),
    # Log in / log out from the header (Templates/registration/login.html)
    path("accounts/", include("django.contrib.auth.urls")),
    path("watersupply/", include("watersupply.urls")),
    path("housing/", include("housing.urls")),
    path("builtup/", include("builtup.urls")),
    path("urban_heat/", include("urban_heat.urls")),
    path("physicalEnv/", include("physicalEnv.urls")),
    path("weather/", include("weather.urls")),
    path("importer/", include("importer.urls")),
    # OGC API (pygeoapi, lazy-loaded): /ogc/v1/...
    path("ogc/", include('ogcapi.urls')),
    path("", include("mainMap.urls")),
    path("api/", include('core.urls')),
]
