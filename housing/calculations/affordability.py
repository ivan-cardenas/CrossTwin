"""
Database inputs of the affordability stress (HousingAffordability.save(), the dashboard's rate slider).

The equations live in housing/calculations/chain.py; the readers here fetch what they need from the stored
rows: the rental share of the other neighborhoods, the WOZ value of the median home and the DNB mortgage rate
of the year. No receivers and no writes.
"""
SHARE_FROM_PROFILE = "neighborhood's social profile (KEA)"
SHARE_FROM_OTHERS = "mean of the other neighborhoods' social profiles"
PRICE_FROM_WOZ = "CBS mean WOZ value"
PRICE_FROM_INPUT = "stored median house price (input)"
RATE_SOURCE = "DNB new-business rate, yearly mean"


def rental_share(neighborhood_id, profile):
    """
    (rental share %, source) of a neighborhood: its own social profile's, else the mean of the other neighborhoods'
    profiles (never an assumed 50/50); (None, None) when no profile has one.

    DAG edge: Social_Profile -> Affordability_Stress
    """
    from housing import models
    from housing.calculations import chain

    if profile is not None and profile.rentalHousing_pct is not None:
        return profile.rentalHousing_pct, SHARE_FROM_PROFILE
    others = (models.NeighborhoodSocialProfile.objects.exclude(neighborhood_id=neighborhood_id)
              .filter(rentalHousing_pct__isnull=False).values_list("rentalHousing_pct", flat=True))
    share = chain.mean_rental_share(others)
    return (share, SHARE_FROM_OTHERS) if share is not None else (None, None)


def woz_price(neighborhood_id, year):
    """(mean WOZ value in EUR, WOZ year) of the neighborhood: that of `year`, else the closest earlier, else the earliest later; (None, None) without one."""
    from housing.models import WOZValue

    rows = WOZValue.objects.filter(neighborhood_id=neighborhood_id, avgWOZ_EUR__isnull=False)
    row = rows.filter(year__lte=year).order_by("-year").first() or rows.order_by("year").first()
    return (row.avgWOZ_EUR, row.year) if row else (None, None)


def yearly_mortgage_rates():
    """{year: mean % of the headline DNB series (chain.MORTGAGE_HEADLINE)} of the stored monthly rates."""
    from django.db.models import Avg

    from housing.calculations import chain
    from housing.models import MortgageRate

    yearly = MortgageRate.objects.filter(**chain.MORTGAGE_HEADLINE).values("year").annotate(mean=Avg("ratePct"))
    return {r["year"]: round(r["mean"], 2) for r in yearly}


def mortgage_rate(year):
    """(rate %, year it belongs to) the median mortgage of `year` uses; (None, None) without a stored DNB rate."""
    from housing.calculations import chain

    return chain.mortgage_rate_at(yearly_mortgage_rates(), year)


def tenure_factors(city_id, year, rental_share_pct):
    """(renters, owners) factors on the median income of a neighborhood of `city_id` (chain.tenure_income_factors); None without CBS tenure incomes."""
    from housing.calculations import chain
    from housing.models import TenureIncome

    tenure = TenureIncome.for_year(city_id, year) if city_id else None
    if tenure is None:
        return None
    return chain.tenure_income_factors(tenure.renterIncome_EUR, tenure.ownerIncome_EUR, tenure.allIncome_EUR,
                                       rental_share_pct)
