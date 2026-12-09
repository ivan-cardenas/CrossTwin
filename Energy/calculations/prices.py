"""
Household tariffs projected to any year with the consumer price index (pure functions; the view reads the rows).

The observed tariffs (CBS 85592NED energy, the metered water tariff) are nominal prices of one year. For another
year the tariff of the nearest observed year is multiplied by CPI(year) / CPI(observed year), so the share of the
household income a bill takes keeps following the year. CPI years CBS has not published (after the last imported
year) continue the last index at FUTURE_INFLATION_PCT a year; years before the first keep the first index.

DAG edges: Energy_Cost -> Income_Expenses, Water_Tariff_Afford -> Income_Expenses (the tariff of a year)
"""

# Annual inflation applied to the years after the last published CPI: the European Central Bank's medium-term
# price stability target (ECB Governing Council strategy assessment, 8 July 2021).
FUTURE_INFLATION_PCT = 2.0

# Tariff fields that are not prices of the year: the year markers and the tax reduction, a fixed amount per
# connection set by law (the energy price what-if keeps it too).
NON_PRICE_FIELDS = ("year", "taxReduction_EUR_yr", "price_year", "projected")


def cpi_index(cpi, year, future_pct=FUTURE_INFLATION_PCT):
    """CPI of `year` from {year: index}: the published value, the last one compounded at `future_pct` % a year
    for later years, the first one for earlier years. None without an index or a year."""
    if not cpi or year is None:
        return None
    if year in cpi:
        return cpi[year]
    first, last = min(cpi), max(cpi)
    if year < first:
        return cpi[first]
    return cpi[last] * (1.0 + future_pct / 100.0) ** (year - last)


def inflation_factor(cpi, from_year, to_year, future_pct=FUTURE_INFLATION_PCT):
    """Price level of `to_year` over that of `from_year` (1.0 for the same year); None when either is unknown."""
    start, end = cpi_index(cpi, from_year, future_pct), cpi_index(cpi, to_year, future_pct)
    if not start or end is None:
        return None
    return end / start


def project_value(value, from_year, to_year, cpi, future_pct=FUTURE_INFLATION_PCT):
    """`value` (a price of `from_year`) in the prices of `to_year`; unchanged without a CPI, None stays None."""
    if value is None:
        return None
    factor = inflation_factor(cpi, from_year, to_year, future_pct)
    return value * factor if factor is not None else value


def tariff_for_year(history, year, cpi, future_pct=FUTURE_INFLATION_PCT):
    """
    The energy tariff of `year` from the observed tariff dicts (each with its 'year'): the observed one when
    CBS published that year, else the nearest observed year (the latest earlier, else the earliest later) with
    every price component inflated to `year`. The result keeps 'year' of the observed tariff and adds 'price_year'
    (the year it is priced in) and 'projected' (True when inflated). None without any tariff.
    """
    if not history or year is None:
        return None
    by_year = {t["year"]: t for t in history}
    if year in by_year:
        return {**by_year[year], "price_year": year, "projected": False}
    earlier = [y for y in by_year if y < year]
    base_year = max(earlier) if earlier else min(by_year)
    factor = inflation_factor(cpi, base_year, year, future_pct)
    base = by_year[base_year]
    if factor is None:
        return {**base, "price_year": base_year, "projected": False}
    return {**{k: (v if k in NON_PRICE_FIELDS else v * factor) for k, v in base.items()},
            "price_year": year, "projected": True}
