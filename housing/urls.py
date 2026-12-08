from django.urls import path
from . import views

app_name = "housing"

urlpatterns = [
    path('price-model/fit/', views.price_model_fit, name='price_model_fit'),
    path('price-model/refreeze/', views.price_model_refreeze, name='price_model_refreeze'),
    path('price-model/reprice/', views.price_model_reprice, name='price_model_reprice'),
    path('price-model/delete-old/', views.price_model_delete_old, name='price_model_delete_old'),
    path('tenure/assign/', views.tenure_assign, name='tenure_assign'),
    path('households/assign/', views.household_assign, name='household_assign'),
    path('projects/<str:level>/<str:location>/', views.housing_projects, name='housing_projects'),
    path('projects/<str:level>/<str:location>/<int:pk>/edit/', views.housing_project_edit, name='housing_project_edit'),
    path('projects/<str:level>/<str:location>/<int:pk>/delete/', views.housing_project_delete,
         name='housing_project_delete'),
    path('indicators/<str:level>/<str:location>/<int:year>/', views.housing_indicators, name='housing_indicators'),
    path('indicators/<str:level>/<str:location>/<int:year>/recalculate/',
         views.recalculate_indicators,
         name='recalculate_indicators'),
    path('indicators/<str:level>/<str:location>/<int:year>/json/',
         views.housing_indicators_json,
         name='housing_indicators_json'),
]
