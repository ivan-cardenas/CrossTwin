"""
Demographic profile of an administrative unit from the CBS Wijken en Buurten figures stored on its neighborhoods
(age groups, sex, household make-up, benefits, cars). Read-only: aggregated on request, nothing is stored.

Percentages of residents are averaged weighted by the residents of each neighborhood, percentages and means of
households by its households; a neighborhood without the figure is left out of that figure (CBS suppresses small
counts).
"""

AGE_GROUPS = (   # (field, label) in the order of CBS
    ("age0_15_pct", "0–14"),
    ("age15_25_pct", "15–24"),
    ("age25_45_pct", "25–44"),
    ("age45_65_pct", "45–64"),
    ("age65plus_pct", "65+"),
)
PROFILE_FIELDS = ("currentPopulation", "households", "area_km2", "onePersonHouseholds_pct", "men", "women",
                  *(f for f, _ in AGE_GROUPS), "householdsWithChildren_pct", "avgHouseholdSize", "gasUse_m3",
                  "electricityUse_kWh", "gasFreeDwellings_pct", "socialAssistance", "aowRecipients", "carsPerHousehold",
                  "energyDataSource")
PER_RESIDENT = {f for f, _ in AGE_GROUPS}
PER_HOUSEHOLD = {"onePersonHouseholds_pct", "householdsWithChildren_pct", "avgHouseholdSize", "gasUse_m3",
                 "electricityUse_kWh", "gasFreeDwellings_pct", "carsPerHousehold"}
COUNTS = {"currentPopulation", "households", "men", "women", "socialAssistance", "aowRecipients"}


def _weighted(rows, field, weight):
    num = den = 0.0
    for row in rows:
        value, w = row.get(field), row.get(weight)
        if value is None or not w:
            continue
        num += value * w
        den += w
    return num / den if den else None


def _sum(rows, field):
    values = [row[field] for row in rows if row.get(field) is not None]
    return sum(values) if values else None


def per_thousand(count, population):
    """Count per 1 000 residents; None without both."""
    return 1000.0 * count / population if count is not None and population else None


def dependency_ratios(age_pct):
    """
    {'young', 'old', 'total'} dependency ratios in % from the age shares {field: %}: residents aged 0-14 and 65+
    over those aged 15-64 (the UN / Eurostat definition). None without all five groups.
    """
    if any(age_pct.get(f) is None for f, _ in AGE_GROUPS):
        return None
    working = age_pct["age15_25_pct"] + age_pct["age25_45_pct"] + age_pct["age45_65_pct"]
    if not working:
        return None
    young, old = age_pct["age0_15_pct"], age_pct["age65plus_pct"]
    return {"young": 100.0 * young / working, "old": 100.0 * old / working, "total": 100.0 * (young + old) / working}


def profile(rows):
    """
    Pure: the demographic profile of a group of neighborhoods, each a dict with PROFILE_FIELDS. Counts are summed,
    resident shares weighted by currentPopulation, household figures by households.
    """
    out = {f: _sum(rows, f) for f in COUNTS}
    for f in PER_RESIDENT:
        out[f] = _weighted(rows, f, "currentPopulation")
    for f in PER_HOUSEHOLD:
        out[f] = _weighted(rows, f, "households")
    population = out["currentPopulation"]
    area = _sum(rows, "area_km2")
    out["area_km2"] = area
    out["density"] = population / area if population and area else None
    if out["avgHouseholdSize"] is None:
        # residents over households of the neighborhoods that report both
        paired = [r for r in rows if r.get("currentPopulation") and r.get("households")]
        if paired:
            out["avgHouseholdSize"] = sum(r["currentPopulation"] for r in paired) / sum(r["households"] for r in paired)
    out["age_groups"] = [{"key": f, "label": label, "pct": out[f]} for f, label in AGE_GROUPS]
    out["dependency"] = dependency_ratios(out)
    out["men_per_100_women"] = 100.0 * out["men"] / out["women"] if out["men"] and out["women"] else None
    out["social_assistance_per_1000"] = per_thousand(out["socialAssistance"], population)
    out["aow_per_1000"] = per_thousand(out["aowRecipients"], population)
    out["energy_source"] = next((r["energyDataSource"] for r in rows if r.get("energyDataSource")), "")
    out["neighborhoods"] = len(rows)
    return out


def unit_profile(unit):
    """The demographic profile of an administrative unit (any level) from its neighborhoods; None without any."""
    from administrative.admin_units import neighborhoods_within

    rows = list(neighborhoods_within(unit).values("pk", *PROFILE_FIELDS))
    return profile(rows) if rows else None
