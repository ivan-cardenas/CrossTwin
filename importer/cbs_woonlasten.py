"""
CBS StatLine 85950NED "Woonlasten, woonquote" -> housing.RentLevel and housing.TenureIncome (catalog entry
CBS_Housing_Costs).

One table, one import: per municipality and year (2015-) it reads the tenants of a housing corporation and of other
landlords (mean total and ancillary housing cost, households: RentLevel, the rent of a rented dwelling) and all
households, owners and tenants (mean net housing cost and woonquote: TenureIncome, the split of a neighborhood's
median income between renters and owners). Only the municipalities already imported are stored, the household type
is "all" (T001139).
"""
import logging

import requests
from django.db import transaction

from .console import say

logger = logging.getLogger(__name__)

TABLE_ID = "85950NED"
API = f"https://opendata.cbs.nl/ODataApi/OData/{TABLE_ID}/TypedDataSet"
ALL_HOUSEHOLDS = "T001139"   # HuishoudensEnWoningkenmerken: all household types

# EigenaarHuurder code -> (RentLevel field prefix or None, TenureIncome field prefix or None)
GROUPS = {
    "A047047": ("corp", None),        # tenant of a housing corporation
    "A047048": ("private", None),     # tenant of another landlord
    "T001096": (None, "all"),         # all households
    "A025403": (None, "owner"),       # owner
    "A025404": (None, "renter"),      # tenant
}
COLUMNS = ["RegioS", "Perioden", "EigenaarHuurder", "AantalHuishoudens_1", "TotaleWoonlasten_2",
           "BijkomendeWoonlasten_4", "NettoWoonlasten_3", "Woonquote_5"]


def _result(status, message, created=0, updated=0):
    from .external_data import ImportResult

    return ImportResult(status, message, created, updated)


def _number(value):
    return value if isinstance(value, (int, float)) else None


def parse_rows(rows, city_ids):
    """
    ({(city id, year): RentLevel fields}, {(city id, year): TenureIncome fields}) from CBS rows; rows of a city that
    is not in `city_ids`, of an unknown group or with a malformed period are skipped. A figure CBS leaves out stays
    out (None is not stored, so another import never blanks a stored value).
    """
    rent, tenure = {}, {}
    for row in rows:
        group = GROUPS.get(str(row.get("EigenaarHuurder", "")).strip())
        period, region = str(row.get("Perioden", "")).strip(), str(row.get("RegioS", "")).strip()
        if not group or len(period) < 4 or not region.startswith("GM") or not region[2:].strip().isdigit():
            continue
        key = (int(region[2:]), int(period[:4]))
        if key[0] not in city_ids:
            continue
        rent_prefix, tenure_prefix = group
        if rent_prefix:
            households = _number(row.get("AantalHuishoudens_1"))
            fields = {f"{rent_prefix}TotalCost_EUR": _number(row.get("TotaleWoonlasten_2")),
                      f"{rent_prefix}AncillaryCost_EUR": _number(row.get("BijkomendeWoonlasten_4")),
                      f"{rent_prefix}Households": None if households is None else round(households * 1000)}   # x 1 000
            rent.setdefault(key, {}).update({k: v for k, v in fields.items() if v is not None})
        if tenure_prefix:
            fields = {f"{tenure_prefix}NetCost_EUR": _number(row.get("NettoWoonlasten_3")),
                      f"{tenure_prefix}Woonquote_pct": _number(row.get("Woonquote_5"))}
            tenure.setdefault(key, {}).update({k: v for k, v in fields.items() if v is not None})
    return rent, tenure


def fetch(dataset, bbox=None):
    """Import the rents of the tenants and the tenure incomes of every stored municipality."""
    from administrative.models import City
    from housing.models import RentLevel, TenureIncome

    city_ids = set(City.objects.values_list("pk", flat=True))
    if not city_ids:
        return _result("success", "No cities are imported yet: import the municipalities first.", 0)
    say("cbs", f"Fetching CBS {TABLE_ID} (housing costs of tenants and owners) ...")
    rows = []
    try:
        for code in GROUPS:   # one request per group keeps each answer under CBS's 10 000-row cap
            query = {"$format": "json", "$top": 10000, "$select": ",".join(COLUMNS),
                     "$filter": f"EigenaarHuurder eq '{code}' and HuishoudensEnWoningkenmerken eq '{ALL_HOUSEHOLDS}' "
                                f"and startswith(RegioS,'GM') and substringof('JJ00',Perioden)"}
            response = requests.get(API, params=query, timeout=120)
            response.raise_for_status()
            rows.extend(response.json().get("value", []))
            say("cbs", f"  {code}: {len(rows)} row(s) so far")
    except requests.RequestException as exc:
        return _result("error", f"CBS OData request failed: {exc}")
    rent, tenure = parse_rows(rows, city_ids)
    if not rent and not tenure:
        return _result("error", f"CBS {TABLE_ID} returned no rows for the stored municipalities.")

    created = updated = 0
    with transaction.atomic():
        for model, records in ((RentLevel, rent), (TenureIncome, tenure)):
            for (city_id, year), fields in records.items():
                _, was_created = model.objects.update_or_create(city_id=city_id, year=year, defaults=fields)
                created += was_created
                updated += not was_created
    years = sorted({year for _, year in {**rent, **tenure}})
    return _result("success", f"Imported the housing costs of {len({c for c, _ in {**rent, **tenure}})} municipalities, "
                              f"{years[0]}-{years[-1]}: {len(rent)} rent and {len(tenure)} tenure-income records "
                              f"(created {created}, updated {updated}).", created, updated)
