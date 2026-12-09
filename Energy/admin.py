from django.contrib import admin
from .models import *

# Register your models here.
admin.site.register(ElectricityCost)
admin.site.register(EnergyEfficiencyLabels)
admin.site.register(EnergyTariff)
admin.site.register(ConsumerPriceIndex)
