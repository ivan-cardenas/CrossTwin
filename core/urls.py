from django.urls import path
from . import views

app_name = "core"

urlpatterns = [
    path('raster/<str:app_label>/<str:layer_name>/tiles/', views.get_raster_tiles, name='raster-tiles'),
    path('raster/<str:app_label>/<str:layer_name>/info/', views.get_raster_info),
    path('raster/<str:app_label>/<str:layer_name>/blocks/', views.get_raster_blocks, name='raster-blocks'),
    path('console/', views.console_feed, name='console-feed'),
    path('whatif/reset/', views.whatif_reset, name='whatif-reset'),
]