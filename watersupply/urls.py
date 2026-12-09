from django.urls import path
from . import views

app_name = "watersupply"

urlpatterns = [
    path('indicators/<str:level>/<str:location>/<int:year>/', views.water_indicators, name='water_indicators'),
    path('indicators/<str:level>/<str:location>/<int:year>/recalculate/',
         views.recalculate_indicators,
         name='recalculate_indicators'),
    path('extraction/<str:level>/<str:location>/', views.extraction_wells, name='extraction_wells'),
    path('extraction/<str:level>/<str:location>/basis/', views.extraction_basis, name='extraction_basis'),
    path('extraction/<str:level>/<str:location>/<int:pk>/edit/', views.extraction_well_edit,
         name='extraction_well_edit'),
    path('unserved/', views.unserved_homes, name='unserved_homes'),
]