"""
Cross-model updates for the housing demand chain (DPSIR / core/DAG.dot).

Dependency chain implemented here (source -> dependent):

    City population (save, or the Neighborhood->District->City cascade)
    PopulationProjection (CBS median forecast)
    HouseholdSize (CBS persons per home, per city and year)
        -> HousingSupplyDemand.demand_units  (population / persons per home)
        -> Property.residents                (every dwelling holds that average)
    Property saved/created (a new dwelling)
        -> its own residents
    HousingProject completed with a generated layout (New_Units)
        -> builtup streets, buildings and dwellings (builtup/calculations/materialise.py)

Conventions (see administrative/signals.py and watersupply/signals.py): every
receiver has a dispatch_uid and skips raw saves, dependents are refreshed by
re-saving them so their own save() logic runs, and a failure while refreshing
is logged, never raised. Nothing here writes back to a model that feeds the
chain, so there are no loops. Property.residents of a whole city is written with
one queryset.update() (no signals), so the layer cache is bumped by hand.
"""
import logging
import threading
from contextlib import contextmanager

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models.signals import post_delete, post_save, pre_save
from django.dispatch import receiver

from administrative.models import City, PopulationProjection
from administrative.calculations.population import DEFAULT_SCENARIO
from administrative.signals import city_population_changed
from builtup.models import Property
from builtup.signals import accessibility_changed, residents_changed
from Energy.models import EnergyTariff
from watersupply.models import ConsumptionCapita, MeteredResidential, UsersLocation
from core.cache import bump_layer_version

from administrative.models import Neighborhood

from .calculations import chain
from .models import (
    HouseholdSize, HousingAffordability, HousingProject, HousingSupplyDemand, MortgageRate,
    NeighborhoodSocialProfile, Rentals, ResidentialProperty, WOZValue,
)

logger = logging.getLogger(__name__)

DWELLING = "Residential function"   # BAG woonfunctie label in Property.usageFunction

# Per-thread set of cities whose housing refresh is postponed; None when not deferring.
_deferred = threading.local()


# ── helpers ──────────────────────────────────────────────────────────

def _resave(objects):
    """save() each object so its own derived fields run; a bad record never blocks the source save."""
    for obj in objects:
        try:
            obj.save()
        except ValidationError as exc:
            logger.warning("Could not refresh %s: %s", obj, exc)


def _dwellings_of_neighborhood(neighborhood_id):
    return Property.objects.filter(usageFunction__contains=[DWELLING], building__neighborhood_id=neighborhood_id)


def _set_city_residents(city_id):
    """
    Every dwelling of the city holds its neighborhood's CBS mean household size, else the city's latest average
    size (chain.dwelling_residents; None without either). One set-based UPDATE per neighborhood, so no
    per-property signal.

    DAG edge: Household_Size -> Property
    """
    size = HouseholdSize.latest(city_id)
    city_size = size.average_size if size else None
    changed = 0
    for hood_id, hood_size in (Neighborhood.objects.filter(district__city_id=city_id)
                               .values_list("pk", "avgHouseholdSize")):
        changed += _dwellings_of_neighborhood(hood_id).update(
            residents=chain.dwelling_residents(hood_size, city_size))
    if changed:
        bump_layer_version(Property, ResidentialProperty)
        residents_changed.send(sender=Property, city_id=city_id)


def _set_neighborhood_residents(neighborhood_id, city_id):
    """
    The dwellings of one neighborhood after its CBS mean household size changed (chain.dwelling_residents).
    Under a bulk import the city is queued instead and refreshed once.

    DAG edge: Household_Size -> Property
    """
    pending = getattr(_deferred, "pending", None)
    if pending is not None:
        pending.add(city_id)
        return
    hood_size = Neighborhood.objects.filter(pk=neighborhood_id).values_list("avgHouseholdSize", flat=True).first()
    size = HouseholdSize.latest(city_id)
    residents = chain.dwelling_residents(hood_size, size.average_size if size else None)
    stale = _dwellings_of_neighborhood(neighborhood_id)
    stale = stale.filter(residents__isnull=False) if residents is None else stale.exclude(residents=residents)
    if stale.update(residents=residents):
        bump_layer_version(Property, ResidentialProperty)
        residents_changed.send(sender=Property, city_id=city_id)


def _rederive_household_sizes(city_id):
    """
    Refill HouseholdSize.population / average_size from the stored forecast, for
    a forecast imported after the households (or corrected since). A queryset
    update(), not save(): re-saving would fire household_size_changed, which
    comes back here.

    DAG edge: Total_Population -> Household_Size
    """
    for row in HouseholdSize.objects.filter(city_id=city_id):
        population, size = row.derive()
        if (population, size) != (row.population, row.average_size):
            HouseholdSize.objects.filter(pk=row.pk).update(population=population, average_size=size)


def _refresh_city_housing(city_id):
    """Recompute the city's household sizes, its demand records and the residents of its dwellings."""
    pending = getattr(_deferred, "pending", None)
    if pending is not None:
        pending.add(city_id)
        return
    _rederive_household_sizes(city_id)
    _resave(HousingSupplyDemand.objects.filter(city_id=city_id))
    _set_city_residents(city_id)


def _refresh_neighborhood_affordability(neighborhood_id):
    """Re-save the neighborhood's affordability records so their stress level is derived again."""
    pending = getattr(_deferred, "neighborhoods", None)
    if pending is not None:
        pending.add(neighborhood_id)
        return
    _resave(HousingAffordability.objects.filter(neighborhood_id=neighborhood_id))


RENT_CHUNK = 5000   # rentals re-saved per query


def _refresh_rents(property_ids):
    """
    Re-save the generated rentals of these properties so their rent follows the dwelling's value again
    (Rentals.save()). Under a bulk import the ids are queued instead and re-saved once at the end.

    DAG edge: Property -> Rent
    """
    pending = getattr(_deferred, "rents", None)
    if pending is not None:
        pending.update(property_ids)
        return
    ids = sorted(property_ids)
    for start in range(0, len(ids), RENT_CHUNK):
        rentals = Rentals.objects.filter(generated=True, property_id__in=ids[start:start + RENT_CHUNK],
                                         rentBasis_EUR_per_sqm__isnull=False).select_related("property")
        # only a rent that really changes is saved (and refreshes its neighborhood's affordability)
        _resave([r for r in rentals if (rent := r.value_rent()) and abs(rent - r.monthlyRent) > 1e-9])


@contextmanager
def deferred_housing_refresh():
    """
    Postpone the housing refresh until the block ends, then run it once per
    affected city (and once per neighborhood whose social profile changed: the
    Klimaateffectatlas import fills it layer by layer). A CBS forecast import
    saves ~84 projection rows per city and a property import thousands of
    dwellings; without this each would redo the city's demand and the whole
    city's residents. Nested uses defer to the outermost one.
    """
    if getattr(_deferred, "pending", None) is not None:
        yield
        return

    _deferred.pending = set()
    _deferred.neighborhoods = set()
    _deferred.rents = set()
    try:
        yield
    except BaseException:
        pending, _deferred.pending = _deferred.pending, None
        neighborhoods, _deferred.neighborhoods = _deferred.neighborhoods, None
        rents, _deferred.rents = _deferred.rents, None
        try:
            _flush_housing_refresh(pending, neighborhoods, rents)
        except Exception:
            # e.g. the transaction is already broken; don't mask the original error
            logger.exception("Deferred housing refresh failed after an aborted block")
        raise
    else:
        pending, _deferred.pending = _deferred.pending, None
        neighborhoods, _deferred.neighborhoods = _deferred.neighborhoods, None
        rents, _deferred.rents = _deferred.rents, None
        _flush_housing_refresh(pending, neighborhoods, rents)


def _flush_housing_refresh(city_ids, neighborhood_ids=(), rent_property_ids=()):
    neighborhood_ids = set(neighborhood_ids)
    for city_id in city_ids:
        _refresh_city_housing(city_id)
    if rent_property_ids:
        # the re-saved rentals queue their neighborhoods, so each affordability record is derived once
        _deferred.neighborhoods = queued = set()
        try:
            _refresh_rents(rent_property_ids)
        finally:
            _deferred.neighborhoods = None
        neighborhood_ids |= queued
    for neighborhood_id in neighborhood_ids:
        _refresh_neighborhood_affordability(neighborhood_id)


# ── population -> housing demand ─────────────────────────────────────

@receiver(post_save, sender=City, dispatch_uid="housing_city_saved")
def city_saved(sender, instance, raw=False, **kwargs):
    """DAG edge: Total_Population -> Housing_Demand"""
    if not raw:
        _refresh_city_housing(instance.pk)


@receiver(city_population_changed, dispatch_uid="housing_city_population_changed")
def city_population_cascaded(sender, city_id, **kwargs):
    """
    The population cascade uses queryset.update(), which never fires post_save(City).

    DAG edge: Total_Population -> Housing_Demand
    """
    _refresh_city_housing(city_id)


@receiver(post_save, sender=PopulationProjection, dispatch_uid="housing_projection_saved")
@receiver(post_delete, sender=PopulationProjection, dispatch_uid="housing_projection_deleted")
def projection_changed(sender, instance, raw=False, **kwargs):
    """
    The stored demand uses the median forecast of each record's year
    (housing/calculations/chain.py::baseline_population); low/high only feed the dashboard's what-if.

    DAG edges: Population_Growth -> Total_Population -> Housing_Demand
    """
    if raw or instance.scenario != DEFAULT_SCENARIO:
        return
    _refresh_city_housing(instance.city_id)


# ── household size -> demand, residents ──────────────────────────────

@receiver(post_save, sender=HouseholdSize, dispatch_uid="housing_household_size_saved")
@receiver(post_delete, sender=HouseholdSize, dispatch_uid="housing_household_size_deleted")
def household_size_changed(sender, instance, raw=False, **kwargs):
    """
    A year without its own record uses the closest one (HouseholdSize.for_year), so
    one record can feed the demand of many years: refresh the whole city.

    DAG edges: Household_Size -> Housing_Demand, Household_Size -> Property
    """
    if not raw:
        _refresh_city_housing(instance.city_id)


@receiver(post_save, sender=Neighborhood, dispatch_uid="housing_neighborhood_saved")
def neighborhood_saved(sender, instance, raw=False, **kwargs):
    """
    A saved neighborhood (e.g. the CBS Wijken en Buurten import of its mean household size) re-derives the residents
    of its dwellings. Failures never block the neighborhood.

    DAG edge: Household_Size -> Property
    """
    if raw:
        return
    try:
        city_id = (Neighborhood.objects.filter(pk=instance.pk)
                   .values_list("district__city_id", flat=True).first())
        if city_id is not None:
            _set_neighborhood_residents(instance.pk, city_id)
    except Exception:   # noqa: BLE001 - never block the neighborhood save that caused it
        logger.exception("Residents refresh after a neighborhood save failed")


# ── rent -> affordability (income / expenses) ────────────────────────

@receiver(post_save, sender=Rentals, dispatch_uid="housing_rental_saved")
@receiver(post_delete, sender=Rentals, dispatch_uid="housing_rental_deleted")
def rental_changed(sender, instance, raw=False, **kwargs):
    """
    A neighborhood's median rent is that of its stored rentals, so a saved or deleted rental re-derives the
    affordability records of its neighborhood. Failures never block the rental. The tenure assignment writes with
    bulk_create (no signals) and refreshes the neighborhoods itself (housing/calculations/tenure.py).

    DAG edge: Rent -> Income_Expenses
    """
    if raw:
        return
    try:
        neighborhood_id = (Property.objects.filter(pk=instance.property_id)
                           .values_list('building__neighborhood_id', flat=True).first())
        if neighborhood_id:
            _refresh_neighborhood_affordability(neighborhood_id)
    except Exception:   # noqa: BLE001 - never block the rental that caused it
        logger.exception("Affordability refresh after a rental change failed")


# ── water and energy bills -> affordability (income / expenses) ──────

_METERED_FIELDS = ("userTariff_EUR_m3", "tariffYear", "functional_meters", "userLocation_id")
_CONSUMPTION_FIELDS = ("consumption_capita_L_d", "year", "city_id")


def _refresh_affordability_where(**filters):
    """Re-derive the affordability records of the neighborhoods that have one matching `filters`."""
    try:
        for neighborhood_id in (HousingAffordability.objects.filter(**filters)
                                .values_list("neighborhood_id", flat=True).distinct()):
            _refresh_neighborhood_affordability(neighborhood_id)
    except Exception:   # noqa: BLE001 - never block the save that caused it
        logger.exception("Affordability refresh after a water or energy change failed")


@receiver(pre_save, sender=MeteredResidential, dispatch_uid="housing_metered_presave")
@receiver(pre_save, sender=ConsumptionCapita, dispatch_uid="housing_consumption_presave")
def water_input_presave(sender, instance, raw=False, **kwargs):
    """The water cascades re-save these rows often: remember the stored bill inputs to skip unchanged ones."""
    if raw or instance.pk is None:
        return
    fields = _METERED_FIELDS if sender is MeteredResidential else _CONSUMPTION_FIELDS
    instance._stored_bill_inputs = sender.objects.filter(pk=instance.pk).values_list(*fields).first()


def _bill_inputs_unchanged(instance, fields, created):
    return not created and getattr(instance, "_stored_bill_inputs", None) == tuple(getattr(instance, f) for f in fields)


@receiver(post_save, sender=MeteredResidential, dispatch_uid="housing_metered_saved")
@receiver(post_delete, sender=MeteredResidential, dispatch_uid="housing_metered_deleted")
def metered_tariff_changed(sender, instance, raw=False, created=False, signal=None, **kwargs):
    """
    The metered tariff of a neighborhood prices its water bill.

    DAG edge: Water_Tariff_Afford -> Income_Expenses
    """
    if raw or (signal is post_save and _bill_inputs_unchanged(instance, _METERED_FIELDS, created)):
        return
    hood = (UsersLocation.objects.filter(pk=instance.userLocation_id)
            .values_list("neighborhood_id", flat=True).first())
    if hood is not None:
        _refresh_affordability_where(neighborhood_id=hood)


@receiver(post_save, sender=ConsumptionCapita, dispatch_uid="housing_consumption_saved")
@receiver(post_delete, sender=ConsumptionCapita, dispatch_uid="housing_consumption_deleted")
def consumption_changed(sender, instance, raw=False, created=False, signal=None, **kwargs):
    """
    The city's litres per person set the volume of every household's water bill.

    DAG edge: Water_Tariff_Afford -> Income_Expenses
    """
    if raw or (signal is post_save and _bill_inputs_unchanged(instance, _CONSUMPTION_FIELDS, created)):
        return
    _refresh_affordability_where(neighborhood__district__city_id=instance.city_id)


@receiver(post_save, sender=EnergyTariff, dispatch_uid="housing_energy_tariff_saved")
@receiver(post_delete, sender=EnergyTariff, dispatch_uid="housing_energy_tariff_deleted")
def energy_tariff_changed(sender, instance, raw=False, **kwargs):
    """
    A tariff year also prices the years without their own tariff, so every record is re-derived.

    DAG edge: Energy_Cost -> Income_Expenses
    """
    if not raw:
        _refresh_affordability_where()


@receiver(post_save, sender=Neighborhood, dispatch_uid="housing_neighborhood_utilities_saved")
def neighborhood_utilities_changed(sender, instance, raw=False, **kwargs):
    """
    The neighborhood's CBS gas and electricity use per dwelling (and its household size, the water volume) set
    its bills; its household make-up also scales the standardised income.

    DAG edges: Energy_Cost -> Income_Expenses, Income_Expenses -> Affordability_Stress
    """
    if not raw:
        _refresh_affordability_where(neighborhood_id=instance.pk)


# ── socio-economic status -> affordability stress ────────────────────

@receiver(post_save, sender=NeighborhoodSocialProfile, dispatch_uid="housing_social_profile_saved")
@receiver(post_delete, sender=NeighborhoodSocialProfile, dispatch_uid="housing_social_profile_deleted")
def social_profile_changed(sender, instance, raw=False, **kwargs):
    """
    The stress level of every year of the neighborhood is scaled by its CBS
    socio-economic status and weighted by its rental share, so a changed (or
    deleted) profile re-derives them.

    DAG edge: Social_Profile -> Affordability_Stress
    """
    if raw:
        return
    _refresh_neighborhood_affordability(instance.neighborhood_id)
    # a record without its own rental share uses the mean of the other profiles, which just changed
    from .calculations import affordability

    for neighborhood_id in (HousingAffordability.objects.filter(rentalShareSource=affordability.SHARE_FROM_OTHERS)
                            .exclude(neighborhood_id=instance.neighborhood_id)
                            .values_list("neighborhood_id", flat=True).distinct()):
        _refresh_neighborhood_affordability(neighborhood_id)


# ── house price and mortgage rate -> the median mortgage ─────────────

@receiver(post_save, sender=WOZValue, dispatch_uid="housing_woz_saved")
@receiver(post_delete, sender=WOZValue, dispatch_uid="housing_woz_deleted")
def woz_changed(sender, instance, raw=False, **kwargs):
    """
    The median house price of an affordability record is the neighborhood's WOZ value, and the mortgage payment
    is an annuity on it: a changed WOZ value re-derives the neighborhood's records.

    DAG edge: Property -> Mortgage
    """
    if not raw:
        _refresh_neighborhood_affordability(instance.neighborhood_id)


def refresh_mortgage_affordability(from_year=None):
    """
    Re-save the affordability records of `from_year` and later (all when None), whose mortgage payment follows the
    DNB rate of the latest year not after their own. The DNB import writes with bulk_create and calls this itself.

    DAG edge: Central_Bank -> Mortgage
    """
    records = HousingAffordability.objects.all()
    if from_year is not None:
        records = records.filter(year__gte=from_year)
    for neighborhood_id in records.values_list("neighborhood_id", flat=True).distinct():
        _refresh_neighborhood_affordability(neighborhood_id)


@receiver(post_save, sender=MortgageRate, dispatch_uid="housing_mortgage_rate_saved")
@receiver(post_delete, sender=MortgageRate, dispatch_uid="housing_mortgage_rate_deleted")
def mortgage_rate_changed(sender, instance, raw=False, **kwargs):
    """
    Only the headline series (chain.MORTGAGE_HEADLINE) is the rate of the median mortgage.

    DAG edge: Central_Bank -> Mortgage
    """
    from .calculations import chain

    if raw or any(getattr(instance, name) != value for name, value in chain.MORTGAGE_HEADLINE.items()):
        return
    refresh_mortgage_affordability(instance.year)


# -- accessibility -> modelled price --------------------------------------

@receiver(accessibility_changed, dispatch_uid="housing_accessibility_changed")
def accessibility_cascaded(sender, mode=None, building_ids=(), **kwargs):
    """
    Accessibility rows of some buildings were upserted (bulk_create, so no post_save): the dwellings
    in those buildings get a new modelled price from the active fit (housing.PriceModel), their
    postcode area's WOZ baseline (property_price.reprice, one bulk_update
    per round of buildings). Under a bulk import builtup sends this once per chunk from its own
    deferred refresh (deferred_accessibility_refresh, which exits after the housing refresh), so no
    deferral of its own is needed; without a fit or a WOZ baseline nothing is written.

    DAG edge: Accessibility -> Property
    """
    if not building_ids:
        return
    from .calculations import property_price

    try:
        property_price.reprice(building_ids=building_ids)
    except Exception:   # noqa: BLE001 - never block the accessibility refresh that caused it
        logger.exception("Modelled price refresh failed")


# ── property -> rent ─────────────────────────────────────────────────

@receiver(post_save, sender=Property, dispatch_uid="housing_property_rent_saved")
@receiver(post_save, sender=ResidentialProperty, dispatch_uid="housing_residential_property_rent_saved")
def property_rent_saved(sender, instance, raw=False, **kwargs):
    """
    The generated rent of a dwelling follows its value and area (Rentals.save()): a saved property re-derives its
    rentals. The bulk repricing (property_price.reprice, bulk_update) calls _refresh_rents itself. Failures never block
    the property.

    DAG edge: Property -> Rent
    """
    if raw:
        return
    try:
        _refresh_rents([instance.pk])
    except Exception:   # noqa: BLE001 - never block the property save that caused it
        logger.exception("Rent refresh after a property save failed")


# ── a dwelling is saved -> its residents ─────────────────────────────

# The proxy sends post_save with itself as sender, so both classes are connected.
@receiver(post_save, sender=Property, dispatch_uid="housing_property_saved")
@receiver(post_save, sender=ResidentialProperty, dispatch_uid="housing_residential_property_saved")
def property_saved(sender, instance, raw=False, **kwargs):
    """
    A new or edited property gets its neighborhood's CBS mean household size (else the city's average) only when it
    is a dwelling.
    Under a bulk import the city is queued instead and refreshed once.

    DAG edge: Household_Size -> Property
    """
    if raw:
        return
    city_id, hood_size = (Property.objects.filter(pk=instance.pk)
                          .values_list('building__neighborhood__district__city_id',
                                       'building__neighborhood__avgHouseholdSize').first() or (None, None))
    if city_id is None:
        return
    if getattr(_deferred, "pending", None) is not None:
        _deferred.pending.add(city_id)
        return
    residents = None
    if DWELLING in (instance.usageFunction or []):
        size = HouseholdSize.latest(city_id)
        residents = chain.dwelling_residents(hood_size, size.average_size if size else None)
    if instance.residents != residents:
        Property.objects.filter(pk=instance.pk).update(residents=residents)
        instance.residents = residents
        bump_layer_version(Property, ResidentialProperty)
        residents_changed.send(sender=Property, city_id=city_id)


# ── New_Units -> Buildings ───────────────────────────────────────────

_LAYOUT_FIELDS = ("status", "generator_params", "geom", "project_name", "year_expected_completion")


@receiver(pre_save, sender=HousingProject, dispatch_uid="housing_project_presave")
def project_presave(sender, instance, raw=False, **kwargs):
    """Remember what the stored project's layout depends on, so post_save rebuilds only when it changed."""
    if raw or instance.pk is None:
        return
    instance._stored_layout = HousingProject.objects.filter(pk=instance.pk).values(*_LAYOUT_FIELDS).first()


def _layout_changed(instance):
    stored = getattr(instance, "_stored_layout", None)
    if stored is None:
        return True
    for name in _LAYOUT_FIELDS:
        old, new = stored[name], getattr(instance, name)
        if name == "geom":
            if (old is None) != (new is None) or (old is not None and not old.equals_exact(new, tolerance=1e-6)):
                return True
        elif old != new:
            return True
    return False


@receiver(post_save, sender=HousingProject, dispatch_uid="housing_project_saved")
def project_saved(sender, instance, created, raw=False, **kwargs):
    """
    DAG edge: New_Units -> Buildings. A completed housing project with a
    generated layout (generator_params) becomes streets, buildings and
    dwellings (builtup/calculations/materialise.py::materialise); a changed
    outline or parameters rebuild them; a project set back to planned, or
    whose layout was cleared, loses them (materialise.remove). The outcome is
    left on the instance (`_layout_result` / `_layout_error`) for the
    generator view; a failure is logged and never blocks the project's save.
    """
    from builtup.calculations import materialise

    if raw or not instance.geom:
        return
    stored = getattr(instance, "_stored_layout", None)
    was_built = bool(stored and stored["status"] == "completed" and stored["generator_params"])
    build = instance.status == "completed" and bool(instance.generator_params)
    if not build and not was_built:
        return
    if build and not created and not _layout_changed(instance):
        return
    try:
        with transaction.atomic():
            if build:
                instance._layout_result = materialise.materialise(
                    instance.pk, instance.geom, instance.generator_params,
                    name=instance.project_name, completion_year=instance.year_expected_completion)
            else:
                materialise.remove(instance.pk)
                instance._layout_result = None
    except Exception as exc:   # noqa: BLE001 - never block the project save
        logger.exception("Generated layout of housing project %s failed", instance.pk)
        instance._layout_error = str(exc)


@receiver(post_delete, sender=HousingProject, dispatch_uid="housing_project_deleted")
def project_deleted(sender, instance, **kwargs):
    """
    DAG edge: New_Units -> Buildings (inverse). Deleting a project deletes its
    generated streets, buildings and dwellings. Skipped while the editor's
    backup restore runs: it removes the journalled rows itself.
    """
    from builtup.calculations import materialise
    from core.editing import is_restoring

    if is_restoring():
        return
    try:
        with transaction.atomic():
            materialise.remove(instance.pk)
    except Exception:   # noqa: BLE001
        logger.exception("Removing the generated layout of housing project %s failed", instance.pk)



@receiver(post_save, sender="weather.ClimateScenarioRun", dispatch_uid="housing_climate_run_saved")
def climate_run_saved(sender, instance, raw=False, **kwargs):
    """
    DAG edges: Total_Population, Household_Size -> Housing_Demand, for the
    population of a stored climate scenario run (its year, variant, growth).
    A snapshot: never bulk-written, so no deferral; HousingSupplyDemand is
    not touched.
    """
    from .models import ScenarioHousingNeed

    if raw or instance.status == "failed":
        return
    _resave([ScenarioHousingNeed.objects.get_or_create(run=instance)[0]])
