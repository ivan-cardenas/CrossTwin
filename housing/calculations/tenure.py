"""
Tenure of the dwellings: which are rented and at what rent (database side; the equations are in
housing/calculations/chain.py: draw_rented, rent_from_housing_cost).

Each dwelling (a Property with the BAG residential function) is rented or owner-occupied. The rented
ones are a seeded random draw from the dwellings of each PC6 postcode area, as many as the CBS rental
share of the area says (administrative.Postcode6.rental_pct); a dwelling whose area has no share (CBS
leaves it out for small areas) uses the share of its neighborhood (KEA, NeighborhoodSocialProfile).
Every other dwelling is owner-occupied, and a dwelling with no share at all is left untouched. A rented
dwelling is given a landlord type (a housing corporation or another landlord) by a second seeded draw at
the municipality's corporation share of tenant households, and the mean rent the CBS publishes for the
tenants of that landlord type in its municipality (housing.RentLevel, latest year); where there is none the
dwelling is counted but gets no row (Rentals needs a rent). A private rental in a city that has an asking
rent per m2 (housing.MarketRent, Pararius, newest quarter) pays that rent times its own area (living area,
else gross area) and times the dwelling's modelled price over the city's mean modelled price (the active WOZ
fit: accessibility, construction year, energy label, ...; 1 without it), like the WOZ value per m2 prices a
dwelling from its area. The other rentals (corporation, or private without a quote) get the CBS mean rent of their
landlord type scaled by area: the mean times the dwelling's area over the mean area of the city's rentals of that
type (chain.area_scaled_rent), so the group's mean rent stays the CBS figure.

The result is stored as housing.Rentals rows with generated = True and the method (share, rent year,
seed), replacing the rows of an earlier run for the same dwellings. Rows entered by hand stay, and a
dwelling that has one is not drawn again (it is rented, whatever the share says).

DAG edge: Property -> Rent (assignment run by staff from the housing dashboard; no receiver)
          Rent -> Income_Expenses (the neighborhoods' affordability records are re-derived afterwards)
"""

import logging
from collections import defaultdict

from django.db import transaction
from django.utils import timezone

from . import chain

logger = logging.getLogger(__name__)

DWELLING = "Residential function"   # BAG woonfunctie label in Property.usageFunction
CHUNK = 5000                        # rows per delete / insert


def _normalise(postal_code):
    return (postal_code or "").replace(" ", "").upper()


def latest_rents(city_ids):
    """{city id: RentLevel} of the newest CBS figure of each city that has a rent."""
    from housing.models import RentLevel

    rents = {}
    for level in RentLevel.objects.filter(city_id__in=city_ids, monthlyRent__isnull=False).order_by("city_id", "-year"):
        rents.setdefault(level.city_id, level)
    return rents


def latest_market_rents(city_ids):
    """{city id: MarketRent} of the newest quarter of each city that has an asking rent per m2."""
    from housing.models import MarketRent

    rents = {}
    for row in MarketRent.objects.filter(city_id__in=city_ids).order_by("city_id", "-year", "-quarter"):
        rents.setdefault(row.city_id, row)
    return rents


def city_mean_prices(city_ids):
    """{city id: mean modelled price per m2 of its dwellings} (the active fit's stored values)."""
    from django.db.models import Avg

    from builtup.models import Property

    return dict(Property.objects.filter(usageFunction__contains=[DWELLING], modelledPrice_EUR_per_sqm__isnull=False,
                                        building__neighborhood__district__city_id__in=list(city_ids))
                .values("building__neighborhood__district__city_id").annotate(mean=Avg("modelledPrice_EUR_per_sqm"))
                .order_by().values_list("building__neighborhood__district__city_id", "mean"))


def assign_tenure(city_id=None, seed=chain.TENURE_SEED):
    """
    Draw the rented dwellings and store them as Rentals; `city_id` limits the run to one municipality.

    Returns {"dwellings", "rented", "owner", "no_share", "no_rent", "market_rent", "seed"}: dwellings considered, rows
    written, dwellings left owner-occupied by the draw, dwellings with no rental share (untouched) and rented
    dwellings left without a row because their municipality has no CBS rent, and rentals priced at the Pararius
    asking rent per m2 of their city.
    """
    from administrative.models import Postcode6
    from builtup.models import Property

    from housing.models import NeighborhoodSocialProfile, Rentals

    dwellings = Property.objects.filter(usageFunction__contains=[DWELLING])
    if city_id is not None:
        dwellings = dwellings.filter(building__neighborhood__district__city_id=city_id)
    rows = list(dwellings.values_list("pk", "postalCode", "building__neighborhood_id",
                                      "building__neighborhood__district__city_id"))
    entered = set(Rentals.objects.filter(generated=False, property_id__in=[r[0] for r in rows])
                  .values_list("property_id", flat=True))

    codes = {_normalise(pc) for _, pc, _, _ in rows} - {""}
    pc_share = dict(Postcode6.objects.filter(code__in=codes, rental_pct__isnull=False).values_list("code", "rental_pct"))
    pc_year = Postcode6.objects.filter(code__in=pc_share).values_list("dataYear", flat=True).order_by("-dataYear").first()
    hood_share = dict(NeighborhoodSocialProfile.objects
                      .filter(neighborhood_id__in={n for _, _, n, _ in rows if n}, rentalHousing_pct__isnull=False)
                      .values_list("neighborhood_id", "rentalHousing_pct"))

    # an area's dwellings: by PC6 code where the area has a share, else by neighborhood
    areas = defaultdict(list)   # (kind, key) -> [(pk, city)]
    no_share = 0
    for pk, pc, hood, city in rows:
        if pk in entered:
            continue
        code = _normalise(pc)
        if code in pc_share:
            areas[("pc6", code)].append((pk, city))
        elif hood in hood_share:
            areas[("neighborhood", hood)].append((pk, city))
        else:
            no_share += 1

    cities = {c for _, c in (d for ds in areas.values() for d in ds) if c}
    rents = latest_rents(cities)
    market = latest_market_rents(cities)
    row_city = {}
    now = timezone.now()
    new, owner, no_rent, considered = [], 0, 0, no_share
    for (kind, key), members in areas.items():
        share = pc_share[key] if kind == "pc6" else hood_share[key]
        city_of = dict(members)
        considered += len(members)
        rented = chain.draw_rented([pk for pk, _ in members], share, seed, f"{kind}:{key}")
        owner += len(members) - len(rented)
        source = f"CBS PC6 rental share {pc_year}" if kind == "pc6" else "KEA neighborhood rental share"
        # landlord type: per municipality, a seeded draw at its corporation share of the tenant households
        by_city = defaultdict(list)
        for pk in rented:
            by_city[city_of[pk]].append(pk)
        for city, city_rented in by_city.items():
            level = rents.get(city)
            if level is None:
                no_rent += len(city_rented)
                continue
            corp_share = level.corpShare_pct
            corporation = set(chain.draw_rented(city_rented, corp_share, seed, f"landlord:{kind}:{key}:{city}"))
            for pk in city_rented:
                # without both household counts the split is unknown: the mean rent of all tenants
                landlord = "" if corp_share is None else chain.CORPORATION if pk in corporation else chain.PRIVATE
                rent = level.rent_of(landlord)
                row_city[pk] = city
                new.append(Rentals(property_id=pk, monthlyRent=rent, annualRent=rent * 12, priceToRentRatio=0,
                                   landlord=landlord, generated=True, last_updated=now,
                                   method=f"{source}; {landlord or 'all-tenant'} rent CBS 85950NED {level.year}; seed {seed}; {chain.TENURE_METHOD}"[:255]))
    # bulk_create skips Rentals.save(): look up the sale price (price-to-rent ratio) and the area (market rent)
    # here and apply the same equations
    prices, areas_sqm, modelled = {}, {}, {}
    for start in range(0, len(new), CHUNK):
        batch = [r.property_id for r in new[start:start + CHUNK]]
        for pk, sale, listing, living, gross, model_price in (
                Property.objects.filter(pk__in=batch)
                .values_list("pk", "salePrice_EUR", "listingPrice_EUR", "livingArea", "grossArea", "modelledPrice_EUR_per_sqm")):
            prices[pk] = sale or listing
            areas_sqm[pk] = living or gross
            modelled[pk] = model_price
    # Every rent is basis per m2 x value factor x area (chain.dwelling_rent), the factor being the dwelling's modelled price
    # over the city's mean, to the landlord type's elasticity. A private rental with a Pararius quote has that quote as its
    # basis; for the others the basis is set so that the mean rent of the city and landlord type stays the CBS figure.
    mean_prices = city_mean_prices(cities)
    priced, scaled = 0, 0
    groups = defaultdict(list)   # (city, landlord) -> [(row, value factor, area)] of the rents priced from the CBS mean
    for r in new:
        city = row_city[r.property_id]
        area = areas_sqm.get(r.property_id)
        eps = chain.rent_elasticity(r.landlord)
        r.referencePrice_EUR_per_sqm = mean_prices.get(city)
        r.valueElasticity = eps
        factor = chain.value_factor(modelled.get(r.property_id), r.referencePrice_EUR_per_sqm, eps)
        quote = market.get(city) if r.landlord == chain.PRIVATE else None
        rent = chain.dwelling_rent(quote.rent_EUR_per_sqm, factor, area) if quote else None
        if rent:
            r.rentBasis_EUR_per_sqm = quote.rent_EUR_per_sqm
            r.monthlyRent = rent
            r.method = (f"{r.method.split('; rent ')[0]}; private rent {quote.source} Q{quote.quarter} {quote.year}"
                        f" x {factor:.2f} (modelled price relative to the city) x area; seed {seed}; {chain.TENURE_METHOD}")[:255]
            priced += 1
        else:
            groups[(city, r.landlord)].append((r, factor, area))
    for members in groups.values():
        # every row of the group still holds the CBS mean rent of its landlord type; a row without an area keeps it
        basis = chain.group_rent_basis(members[0][0].monthlyRent, [(f, a) for _, f, a in members])
        for r, factor, area in members:
            rent = chain.dwelling_rent(basis, factor, area)
            if rent:
                r.rentBasis_EUR_per_sqm = basis
                r.monthlyRent = rent
                r.method = r.method.replace(
                    "; seed ", f"; x (modelled price / city mean)^{r.valueElasticity:.2f} x area / mean area of the city's rentals; seed ", 1)[:255]
                scaled += 1
    for r in new:
        r.annualRent, r.priceToRentRatio = chain.rent_terms(r.monthlyRent, prices.get(r.property_id))

    pks = [pk for ds in areas.values() for pk, _ in ds]
    with transaction.atomic():
        for start in range(0, len(pks), CHUNK):
            Rentals.objects.filter(generated=True, property_id__in=pks[start:start + CHUNK]).delete()
        Rentals.objects.bulk_create(new, batch_size=CHUNK)
    # bulk_create sends no signals: re-derive the affordability of the neighborhoods whose rentals changed
    from housing.signals import _refresh_neighborhood_affordability

    hood_of = {pk: hood for pk, _, hood, _ in rows}
    for hood in {hood_of[pk] for pk in pks if hood_of.get(pk)}:
        try:
            _refresh_neighborhood_affordability(hood)
        except Exception:   # noqa: BLE001 - the rentals are stored; the affordability follows at its next save
            logger.exception("Affordability refresh after the tenure assignment failed")
    return {"dwellings": considered + len(entered), "rented": len(new), "owner": owner,
            "no_share": no_share, "no_rent": no_rent, "market_rent": priced, "area_scaled": scaled, "seed": seed}
