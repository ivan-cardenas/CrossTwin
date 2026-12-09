"""
CBS StatLine 83131NED "Consumentenprijzen; prijsindex 2015=100" -> Energy.ConsumerPriceIndex (catalog entry CBS_CPI).

National, one row per calendar year (annual periods "YYYYJJ00") of the all-spending category: the CPI of all
households (2015 = 100) and its change against the previous year. The table is discontinued (last year 2025);
years after it are projected in Energy/calculations/prices.py.
"""
import logging

import requests
from django.db import transaction

from .console import say

logger = logging.getLogger(__name__)

TABLE_ID = "83131NED"
API = f"https://opendata.cbs.nl/ODataApi/OData/{TABLE_ID}/TypedDataSet"
ALL_SPENDING = "T001112  "   # Bestedingscategorieen "Alle bestedingen" (the key is padded with two spaces)
INDEX, CHANGE = "CPI_1", "JaarmutatieCPI_5"


def _result(status, message, created=0, updated=0):
    from .external_data import ImportResult

    return ImportResult(status, message, created, updated)


def parse_rows(rows):
    """{year: {index, change_pct}} of the annual all-spending rows that carry an index."""
    parsed = {}
    for row in rows:
        period = str(row.get("Perioden", "")).strip()
        value = row.get(INDEX)
        if not period.endswith("JJ00") or not isinstance(value, (int, float)):
            continue
        if row.get("Bestedingscategorieen") is not None and str(row["Bestedingscategorieen"]).strip() != ALL_SPENDING.strip():
            continue
        change = row.get(CHANGE)
        parsed[int(period[:4])] = {"index": float(value), "change_pct": change if isinstance(change, (int, float)) else None}
    return parsed


def fetch(dataset, bbox=None):
    """Import every annual value of the national consumer price index."""
    from Energy.models import ConsumerPriceIndex

    say("cbs", f"Fetching CBS {TABLE_ID} (consumer price index) ...")
    query = {"$format": "json",
             "$filter": f"Bestedingscategorieen eq '{ALL_SPENDING}' and substringof('JJ',Perioden)",
             "$select": f"Bestedingscategorieen,Perioden,{INDEX},{CHANGE}"}
    try:
        response = requests.get(API, params=query, timeout=60)
        response.raise_for_status()
        rows = response.json().get("value", [])
    except requests.RequestException as exc:
        return _result("error", f"CBS OData request failed: {exc}")
    parsed = parse_rows(rows)
    if not parsed:
        return _result("error", f"CBS {TABLE_ID} returned no annual index values.")

    created = updated = 0
    with transaction.atomic():
        for year, values in sorted(parsed.items()):
            _, was_created = ConsumerPriceIndex.objects.update_or_create(
                year=year, defaults={**values, "cbsTable": TABLE_ID})
            created += was_created
            updated += not was_created
    return _result("success", f"Imported the consumer price index of {len(parsed)} year(s) ({min(parsed)}-{max(parsed)}) "
                              f"from CBS {TABLE_ID}: created {created}, updated {updated}.", created, updated)
