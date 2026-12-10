"""
CBS StatLine 85592NED "Gemiddelde energietarieven voor consumenten" -> Energy.EnergyTariff (catalog entry
CBS_Energy_Tariffs).

National, one row per calendar year (annual periods "YYYYJJ00"), including VAT: the gas and electricity transport
tariff and fixed delivery charge (EUR a year), the contract price and energy tax (plus the ODE levy, charged up to
2022) per m3 / kWh, and the energy tax reduction per connection (EUR a year, negative). The 2023 price cap
(prijsplafond) is not used: the contract price is what a household paid above the cap.
"""
import logging

import requests
from django.db import transaction

from .console import say

logger = logging.getLogger(__name__)

TABLE_ID = "85592NED"
API = f"https://opendata.cbs.nl/ODataApi/OData/{TABLE_ID}/TypedDataSet"
INCLUDING_VAT = "A048944"   # Btw dimension: "Inclusief btw"
COLUMNS = {
    "gasTransport_EUR_yr": ("Transporttarief_1",),
    "gasFixed_EUR_yr": ("VastLeveringstariefVasteEnVar_2",),
    "gasVariable_EUR_m3": ("VariabelLeveringstariefContractprijs_3",),
    "gasTax_EUR_m3": ("Energiebelasting_6", "OpslagDuurzameEnergieODE_5"),
    "elecTransport_EUR_yr": ("Transporttarief_7",),
    "elecFixed_EUR_yr": ("VastLeveringstariefVasteEnVar_8",),
    "elecVariable_EUR_kWh": ("VariabelLeveringstariefContractprijs_9",),
    "elecTax_EUR_kWh": ("Energiebelasting_14", "OpslagDuurzameEnergieODE_13"),
    "taxReduction_EUR_yr": ("VerminderingEnergiebelasting_15",),
}
REQUIRED = ("gasVariable_EUR_m3", "elecVariable_EUR_kWh")


def _result(status, message, created=0, updated=0):
    from .external_data import ImportResult

    return ImportResult(status, message, created, updated)


def parse_rows(rows):
    """
    {year: {model field: value}} of the annual rows including VAT. A field summing several columns (tax + ODE) adds
    the published ones; a column CBS leaves empty counts 0 except the first, which must be published. Years
    without a contract price for gas or electricity are left out.
    """
    parsed = {}
    for row in rows:
        period = str(row.get("Perioden", "")).strip()
        if not period.endswith("JJ00") or str(row.get("Btw", "")).strip() != INCLUDING_VAT:
            continue
        values = {}
        for field, keys in COLUMNS.items():
            first = row.get(keys[0])
            if not isinstance(first, (int, float)):
                values[field] = None
                continue
            values[field] = first + sum(row.get(k) or 0 for k in keys[1:])
        if all(values[f] is not None for f in REQUIRED):
            parsed[int(period[:4])] = {k: (v if v is not None else 0.0) for k, v in values.items()}
    return parsed


def fetch(dataset, bbox=None):
    """Import every annual tariff set of the table."""
    from Energy.models import EnergyTariff

    say("cbs", f"Fetching CBS {TABLE_ID} (consumer energy tariffs) ...")
    columns = sorted({k for keys in COLUMNS.values() for k in keys})
    query = {"$format": "json", "$filter": f"substringof('JJ',Perioden) and Btw eq '{INCLUDING_VAT}'",
             "$select": "Btw,Perioden," + ",".join(columns)}
    try:
        response = requests.get(API, params=query, timeout=60)
        response.raise_for_status()
        rows = response.json().get("value", [])
    except requests.RequestException as exc:
        return _result("error", f"CBS OData request failed: {exc}")
    parsed = parse_rows(rows)
    if not parsed:
        return _result("error", f"CBS {TABLE_ID} returned no annual tariffs.")

    created = updated = 0
    from .batching import deferred_cascades

    with transaction.atomic(), deferred_cascades():
        for year, values in sorted(parsed.items()):
            _, was_created = EnergyTariff.objects.update_or_create(year=year, defaults={**values, "cbsTable": TABLE_ID})
            created += was_created
            updated += not was_created
    return _result("success", f"Imported the consumer energy tariffs of {len(parsed)} year(s) ({min(parsed)}-{max(parsed)}) "
                              f"from CBS {TABLE_ID}: created {created}, updated {updated}.", created, updated)
