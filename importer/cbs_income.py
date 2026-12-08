"""
CBS "Kerncijfers wijken en buurten" -> housing.HousingAffordability.medianIncome (catalog entries CBS_Income_<year>).

The same table per year as the WOZ values (cbs_woz.py), keyed on the buurt code in `WijkenEnBuurten`
(= `Neighborhood.id`). CBS publishes no median household income per buurt; the closest household figure is the
mean *standardised* disposable income of the private households ("gestandaardiseerd inkomen", x 1 000 EUR: the
disposable income of a household corrected for its size and composition, the basis of the Eurostat overburden
threshold). It is stored as `medianIncome`, with the table and measure in `incomeSource`, because the record has no
other income of the neighborhood. A buurt without a value (CBS withholds it for small buurten) gets no record. The same rows give the share of the
buurt's households in the national 40 % with the lowest and the 20 % with the highest disposable income
(`lowIncomeShare_pct`, `highIncomeShare_pct`): the spread of incomes around the mean that the household stress uses.

Only neighborhoods already stored are written. A row's own save() derives the house price (CBS WOZ value),
the rent (median of the stored rentals), the mortgage payment (DNB rate) and the stress level.
"""
import logging

import requests
from django.contrib.gis.geos import Polygon
from django.db import transaction

from .console import say

logger = logging.getLogger(__name__)

API = "https://opendata.cbs.nl/ODataApi/OData/{table_id}/TypedDataSet"
PAGE_SIZE = 10000
INCOME_UNIT_EUR = 1000   # CBS publishes the income in x 1 000 EUR
MEASURE = "mean standardised disposable household income (not a median)"


def _result(status, message, created=0, updated=0):
    from .external_data import ImportResult

    return ImportResult(status, message, created, updated)


def parse_rows(rows, income_key, low_key=None, high_key=None):
    """
    {buurt code: (annual income in EUR, % of households in the national low 40 %, % in the top 20 %)} from CBS rows.
    Only "BU" codes are kept (gemeenten "GM" and wijken "WK" are dropped); a missing or non-positive income leaves the
    buurt out, a missing share is None.
    """
    def number(value):
        return float(value) if isinstance(value, (int, float)) else None

    parsed = {}
    for row in rows:
        code = str(row.get("WijkenEnBuurten", "")).strip()
        value = row.get(income_key)
        if code.startswith("BU") and isinstance(value, (int, float)) and value > 0:
            parsed[code] = (value * INCOME_UNIT_EUR, number(row.get(low_key)) if low_key else None,
                            number(row.get(high_key)) if high_key else None)
    return parsed


def fetch(dataset, bbox=None):
    """Import the income of every stored neighborhood of the cities inside `bbox` (WGS84) as an affordability record of the table's year."""
    from administrative.models import City, Neighborhood
    from housing.models import HousingAffordability

    params = dataset.get("params", {})
    table_id, year, income_key = dataset["table_id"], params["year"], params["income_key"]
    low_key, high_key = params.get("low_key"), params.get("high_key")

    cities = City.objects.all()
    if bbox:
        area = Polygon.from_bbox(bbox)
        area.srid = 4326
        area.transform(City._meta.get_field("geom").srid)
        cities = cities.filter(geom__intersects=area.buffer(1))
    city_pks = list(cities.values_list("pk", flat=True))
    if not city_pks:
        return _result("success", "No cities found within the selected area.")
    stored = set(Neighborhood.objects.filter(district__city_id__in=city_pks).values_list("pk", flat=True))
    if not stored:
        return _result("success", "No neighborhoods stored for these cities; import neighborhoods first.")

    region_filter = " or ".join(f"startswith(WijkenEnBuurten,'BU{pk:04d}')" for pk in city_pks)
    query = {"$format": "json", "$top": PAGE_SIZE, "$filter": f"({region_filter})",
             "$select": ",".join(["WijkenEnBuurten", income_key] + [k for k in (low_key, high_key) if k])}
    say("cbs", f"Fetching CBS {table_id} (income {year}) for {len(city_pks)} municipality(ies) ...")
    try:
        response = requests.get(API.format(table_id=table_id), params=query, timeout=120)
        response.raise_for_status()
        rows = response.json().get("value", [])
    except requests.RequestException as exc:
        return _result("error", f"CBS OData request failed: {exc}")
    if len(rows) >= PAGE_SIZE:
        say("WARNING", f"CBS {table_id}: hit the {PAGE_SIZE}-row cap, results may be truncated")

    parsed = {code: values for code, values in parse_rows(rows, income_key, low_key, high_key).items() if code in stored}
    if not parsed:
        return _result("success", "No stored neighborhood has an income in this CBS table.")

    source = f"CBS {table_id} {income_key}: {MEASURE}"
    created = updated = 0
    with transaction.atomic():
        existing = {r.neighborhood_id: r for r in HousingAffordability.objects.filter(year=year, neighborhood_id__in=parsed)}
        for code, (income, low, high) in parsed.items():
            row = existing.get(code) or HousingAffordability(neighborhood_id=code, year=year)
            created += row.pk is None
            updated += row.pk is not None
            row.medianIncome, row.incomeSource = income, source
            row.lowIncomeShare_pct, row.highIncomeShare_pct = low, high
            row.save()
    missing = len(stored) - len(parsed)
    return _result("success", f"Imported the income of {len(parsed)} neighborhood(s) for {year} from CBS {table_id}: "
                              f"created {created}, updated {updated}"
                              + (f"; {missing} stored neighborhood(s) without a CBS value." if missing else "."),
                   created, updated)
