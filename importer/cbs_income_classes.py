"""
CBS StatLine 83739NED "Welvaart van huishoudens; kerncijfers" -> housing.IncomeClassMean (catalog entry CBS_Income_Classes).

National, one row per year and 10 % group of the private households ranked by standardised disposable income
(`KenmerkenVanHuishoudens` 1020870 ... 1020960 = "Gestandaardiseerd inkomen: 1e ... 10e 10%-groep"): the mean
standardised income of the group (x 1 000 EUR). chain.class_means turns the ten deciles of a year into the national low 40 % /
middle 40 % / top 20 % that the households of a neighborhood are spread over (housing/calculations/households.py).
"""
import logging

import requests
from django.db import transaction
from django.utils import timezone

from .console import say

logger = logging.getLogger(__name__)

TABLE_ID = "83739NED"
API = f"https://opendata.cbs.nl/ODataApi/OData/{TABLE_ID}/TypedDataSet"
FIRST_DECILE_CODE = 1020870          # then +10 per decile: 1020870, 1020880, ..., 1020960
INCOME_KEY = "GemiddeldGestandaardiseerdInkomen_3"
INCOME_UNIT_EUR = 1000               # CBS publishes x 1 000 EUR


def _result(status, message, created=0, updated=0):
    from .external_data import ImportResult

    return ImportResult(status, message, created, updated)


def decile_of(code):
    """Decile 1-10 of a `KenmerkenVanHuishoudens` code, None for any other group."""
    try:
        number = int(str(code).strip())
    except ValueError:
        return None
    offset = number - FIRST_DECILE_CODE
    return offset // 10 + 1 if 0 <= offset <= 90 and offset % 10 == 0 else None


def parse_rows(rows):
    """{(year, decile): mean income in EUR} from CBS rows; only annual periods ("YYYYJJ00") of the ten groups with a value."""
    parsed = {}
    for row in rows:
        period, decile, value = str(row.get("Perioden", "")).strip(), decile_of(row.get("KenmerkenVanHuishoudens")), row.get(INCOME_KEY)
        if period.endswith("JJ00") and decile and isinstance(value, (int, float)):
            parsed[(int(period[:4]), decile)] = value * INCOME_UNIT_EUR
    return parsed


def fetch(dataset, bbox=None):
    """Import the national mean income of every decile and year."""
    from housing.models import IncomeClassMean

    codes = " or ".join(f"KenmerkenVanHuishoudens eq '{FIRST_DECILE_CODE + 10 * i}'" for i in range(10))
    query = {"$format": "json", "$filter": f"({codes})", "$select": f"KenmerkenVanHuishoudens,Perioden,{INCOME_KEY}"}
    say("cbs", f"Fetching CBS {TABLE_ID} (income by 10 % group) ...")
    try:
        response = requests.get(API, params=query, timeout=60)
        response.raise_for_status()
        rows = response.json().get("value", [])
    except requests.RequestException as exc:
        return _result("error", f"CBS OData request failed: {exc}")
    parsed = parse_rows(rows)
    if not parsed:
        return _result("error", "CBS returned no income by 10 % group.")

    created = updated = 0
    with transaction.atomic():
        existing = {(r.year, r.decile): r for r in IncomeClassMean.objects.all()}
        for (year, decile), income in sorted(parsed.items()):
            row = existing.get((year, decile))
            if row is None:
                IncomeClassMean.objects.create(year=year, decile=decile, meanIncome_EUR=income)
                created += 1
            elif row.meanIncome_EUR != income:
                row.meanIncome_EUR, row.last_updated = income, timezone.now()
                row.save(update_fields=["meanIncome_EUR", "last_updated"])
                updated += 1
    years = sorted({y for y, _ in parsed})
    return _result("success", f"Imported the mean income of {len(parsed)} household group(s) {years[0]}-{years[-1]} from CBS "
                              f"{TABLE_ID}: created {created}, updated {updated}.", created, updated)
