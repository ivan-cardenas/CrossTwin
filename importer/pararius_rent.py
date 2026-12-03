"""
Pararius asking rent per m2 per city and quarter -> housing.MarketRent (catalog entry PARARIUS_RENT).

The source is the Flourish chart "vierkantemeterprijzen alle grote steden" (a line chart, one column per city,
one row per quarter, EUR per m2 per month, source label "Pararius"). Its embed page carries the whole table as
`_Flourish_data`; this module reads it from there, so no key is needed. The chart is updated every quarter:
import again to add the new one. The page and the figures are Pararius's: keep the source label with the values.

City names of the chart are matched to the imported municipalities by name; a few are districts or towns of a
municipality (Den Bosch, The Hague, Hoofddorp, Voorburg, Zaandam) and have an alias. A name that matches no
imported city is still stored (city null) and counted in the result message.
"""
import json
import logging
import re

import requests
from django.db import transaction

from .console import say

logger = logging.getLogger(__name__)

EMBED_URL = "https://flo.uri.sh/visualisation/30423398/embed"
SOURCE = "Pararius"
NATIONAL = "National"
RENT_RANGE = (3.0, 100.0)   # EUR per m2 per month: values outside it are not asking rents (a parse slip)

# chart name -> normalised municipality name (see normalise())
ALIASES = {
    "denbosch": "shertogenbosch",
    "thehague": "sgravenhage",
    "hoofddorp": "haarlemmermeer",
    "voorburg": "leidschendamvoorburg",
    "zaandam": "zaanstad",
}


def normalise(name):
    """A city name as a match key: lower case, no parenthesised province code ('Hengelo (O)'), letters only."""
    return re.sub(r"[^a-z]", "", re.sub(r"\(.*?\)", "", str(name).lower()))


def _json_after(html, name):
    marker = f"{name} = "
    start = html.index(marker) + len(marker)
    return json.JSONDecoder().raw_decode(html[start:])[0]


def parse_embed(html):
    """
    [(region, year, quarter, EUR per m2)] from the Flourish embed page. The chart repeats a column when a
    city is listed twice (Zwolle): the first one is kept. Raises ValueError when the page has no table.
    """
    try:
        names = _json_after(html, "_Flourish_data_column_names")["data"]["value"]
        table = _json_after(html, "_Flourish_data")["data"]
    except (ValueError, KeyError):
        raise ValueError("The Flourish page has no data table (the chart moved or changed).") from None
    parsed, seen = [], set()
    for row in table:
        match = re.fullmatch(r"\s*Q([1-4])\s+(\d{4})\s*", str(row.get("label", "")))
        if not match:
            continue
        quarter, year = int(match.group(1)), int(match.group(2))
        for index, (name, value) in enumerate(zip(names, row.get("value", []))):
            number = re.search(r"\d+(?:[.,]\d+)?", str(value))   # "€20.92": the currency sign may be garbled
            if not number or (name, year, quarter) in seen:
                continue
            rent = float(number.group(0).replace(",", "."))
            if RENT_RANGE[0] <= rent <= RENT_RANGE[1]:
                seen.add((name, year, quarter))
                parsed.append((name, year, quarter, rent))
    return parsed


def match_cities(names, cities):
    """{chart name: City id} for the names that match a city of `cities` ({id: city name})."""
    by_key = {normalise(n): pk for pk, n in cities.items()}
    matched = {}
    for name in set(names):
        key = ALIASES.get(normalise(name), normalise(name))
        if name != NATIONAL and key in by_key:
            matched[name] = by_key[key]
    return matched


def _result(status, message, created=0, updated=0):
    from .external_data import ImportResult

    return ImportResult(status, message, created, updated)


def fetch(dataset, bbox=None):
    """Import every city and quarter of the chart."""
    from administrative.models import City
    from housing.models import MarketRent

    url = dataset.get("url") or EMBED_URL
    say("pararius", f"Fetching the Pararius rent chart {url} ...")
    try:
        response = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=60)
        response.raise_for_status()
        parsed = parse_embed(response.content.decode("utf-8", errors="replace"))
    except requests.RequestException as exc:
        return _result("error", f"Request failed: {exc}")
    except ValueError as exc:
        return _result("error", str(exc))
    if not parsed:
        return _result("error", "The Pararius chart has no rent values.")

    matched = match_cities([p[0] for p in parsed], dict(City.objects.values_list("pk", "cityName")))
    created = updated = 0
    with transaction.atomic():
        for region, year, quarter, rent in parsed:
            _, was_created = MarketRent.objects.update_or_create(
                region=region, year=year, quarter=quarter,
                defaults={"rent_EUR_per_sqm": rent, "city_id": matched.get(region), "source": SOURCE})
            created += was_created
            updated += not was_created
    regions = {p[0] for p in parsed}
    unmatched = sorted(r for r in regions if r != NATIONAL and r not in matched)
    quarters = sorted({(p[1], p[2]) for p in parsed})
    message = (f"Imported {len(parsed)} asking rents of {len(regions)} regions, Q{quarters[0][1]} {quarters[0][0]} to "
               f"Q{quarters[-1][1]} {quarters[-1][0]}: created {created}, updated {updated}. "
               f"{len(matched)} matched an imported city.")
    if unmatched:
        message += f" Not matched (city left empty): {', '.join(unmatched)}."
    return _result("success", message, created, updated)
