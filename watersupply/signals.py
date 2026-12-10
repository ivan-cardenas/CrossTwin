"""
Cross-model updates for the water supply chain (DPSIR / core/DAG.dot).

Dependency chain implemented here (source -> dependent):

    City population (save, or the Neighborhood->District->City cascade)
    PopulationProjection (CBS median forecast = the baseline of each year)
        -> ConsumptionCapita.total_consumption_m3_yr
        -> TotalWaterDemand -> SupplySecurity
        -> MeteredResidential -> OPEX
    ExtractionWater / ImportedWater
        -> TotalWaterProduction (also on its M2M source links)
        -> OPEX, SupplySecurity
    Watershed, AvailableFreshWater (which watershed a well's water belongs to),
    and the population of every city sharing a watershed (it sets each city's
    share of the watershed's extraction) -> SupplySecurity
    WaterTreatment, MeteredResidential, PipeNetwork -> OPEX
    EnergyTariff (Energy) -> pump energy_EUR_m3 of the wells, TotalWaterProduction, OPEX of the years it prices
    Property.residents (housing: residents_changed), Property saved/deleted,
    PipeNetwork, the latest CoverageWaterSupply.buffer_m
        -> UsersLocation (users = residents, population served = residents
           within the pipe buffer) -> CoverageWaterSupply, MeteredResidential
    PipeNetwork -> CoverageWaterSupply (service area)
    NonRevenueWater (real losses) -> LeakageIndex of that year (CARL)
    PipeNetwork, CoverageWaterSupply (connections, pressure per city)
        -> LeakageIndex (UARL; latest year, or the coverage year onwards)
    SoilArea, SoilType, LandCoverVector, GroundwaterDepth (soil x land cover)
    and daily Meteorology (rain, reference ET)
        -> AvailableFreshWater infiltration rate, recharge depth and yield

Conventions (see administrative/signals.py): every receiver has a dispatch_uid,
dependents are refreshed by re-saving them so their own save() logic (and the
next link in the chain) runs, and nothing here writes back to a model that
feeds the chain, so there are no loops. A failure while refreshing a dependent
is logged, never raised, so it cannot block the save that triggered it.

OPEX, ExtractionWater, MeteredResidential and ImportedWater carry no year, so
a change to them refreshes only the *latest* OPEX / SupplySecurity record of
each affected unit (older years are historical snapshots).
"""
import logging
import threading
from contextlib import contextmanager

from django.core.exceptions import ValidationError
from django.db.models.signals import m2m_changed, post_delete, post_save, pre_save
from django.dispatch import receiver
from django.utils import timezone

from administrative.models import City, PopulationProjection
from administrative.calculations.population import DEFAULT_SCENARIO
from administrative.signals import city_population_changed
from builtup.models import Property
from Energy.models import EnergyTariff
from builtup.signals import residents_changed
from physicalEnv.calculations.landcover import landcover_created
from physicalEnv.signals import urban_area_changed
from physicalEnv.models import GroundwaterDepth, LandCoverVector, SoilArea, SoilType
from weather.knmi import daily_water_balance_changed
from weather.models import Meteorology

from .models import (
    AvailableFreshWater, ConsumptionCapita, CoverageWaterSupply, ExtractionWater,
    ImportedWater, LeakageIndex, MeteredResidential, NonRevenueWater, OPEX, PipeNetwork,
    SupplySecurity, TotalWaterDemand, TotalWaterProduction, UsersLocation,
    WaterTreatment, Watershed,
)

logger = logging.getLogger(__name__)


# ── helpers ──────────────────────────────────────────────────────────

def _resave(objects):
    """save() each object so its own derived fields and downstream signals run."""
    for obj in objects:
        try:
            obj.save()
        except ValidationError as exc:
            logger.warning("Could not refresh %s: %s", obj, exc)


def _refresh_latest_opex():
    _resave(OPEX.objects.order_by('-year', '-id')[:1])


def _refresh_extraction_allocation():
    """
    Re-derive each active well's demand-driven extraction (ExtractionWater.
    demand_extraction_Mm3_yr, limited by permit and pump capacity) and, where a
    value changed, refresh what reads it: the production records of the wells'
    sources, the latest OPEX and the supply security. update() (no post_save),
    so it cannot re-enter the well receiver. Queued while deferred_water_refresh()
    is active.

    DAG edge: Total_Water_Demand -> Total_Extraction
    """
    pending = getattr(_deferred, "allocation", None)
    if pending is not None:
        pending.add(True)
        return
    from core.cache import bump_layer_version

    from .calculations.extraction import plan_allocation

    plan = plan_allocation()
    changed_sources = set()
    for well in ExtractionWater.objects.filter(is_active=True):
        new = None if plan is None else plan.get(well.pk)
        old = well.demand_extraction_Mm3_yr
        if (new is None) != (old is None) or (new is not None and abs(new - old) > 1e-12):
            well.demand_extraction_Mm3_yr = new
            well.derive_emissions()   # the pump runs as long as the volume needs
            ExtractionWater.objects.filter(pk=well.pk).update(
                demand_extraction_Mm3_yr=new, pumpEmissionRate_kg_CO2_h=well.pumpEmissionRate_kg_CO2_h,
                pumpEmission_day_kg_CO2=well.pumpEmission_day_kg_CO2,
                pumpEmission_year_kg_CO2=well.pumpEmission_year_kg_CO2)
            changed_sources.add(well.source_id)
    if not changed_sources:
        return
    bump_layer_version(ExtractionWater)
    _resave(TotalWaterProduction.objects.filter(source__in=changed_sources).distinct())
    _refresh_latest_opex()
    _refresh_latest_supply_security()


def _refresh_latest_supply_security(city_ids=None):
    """Re-save the most recent SupplySecurity record of each given city (all if None)."""
    pending = getattr(_deferred, "security", None)
    if pending is not None:
        pending.update(City.objects.values_list('pk', flat=True) if city_ids is None else city_ids)
        return
    if city_ids is None:
        city_ids = City.objects.values_list('pk', flat=True)
    for city_id in city_ids:
        _resave(SupplySecurity.objects.filter(city_id=city_id).order_by('-year', '-id')[:1])


def _cities_in_watersheds(watershed_ids):
    """Cities overlapping the given watersheds: those that may receive their water."""
    city_ids = set()
    for watershed in Watershed.objects.filter(pk__in=watershed_ids).only('geom'):
        city_ids.update(City.objects.filter(geom__intersects=watershed.geom).values_list('pk', flat=True))
    return city_ids


def _watersheds_of_city(city_id):
    return Watershed.objects.filter(
        geom__intersects=City.objects.filter(pk=city_id).values('geom')[:1],
    ).values_list('pk', flat=True)


def _refresh_watershed_neighbours(city_id):
    """
    A city's population sets its share of the extraction of every watershed it
    lies in, so the other cities of those watersheds get a different share too.
    """
    _refresh_latest_supply_security(_cities_in_watersheds(list(_watersheds_of_city(city_id))) - {city_id})


# ── leakage index (ILI) refresh, batched ─────────────────────────────

# Per-thread set of requested LeakageIndex refreshes while batching; None otherwise.
# An entry is a year (refresh that year onwards) or LATEST (only the latest row).
_leakage = threading.local()
LATEST = 'latest'


@contextmanager
def _batched_leakage():
    """Collect LeakageIndex refreshes inside the block and run each once at its end."""
    if getattr(_leakage, "requests", None) is not None:
        yield
        return
    _leakage.requests = set()
    try:
        yield
    finally:
        requests, _leakage.requests = _leakage.requests, None
        _refresh_leakage_now(requests)


def _refresh_leakage(request=LATEST):
    pending = getattr(_leakage, "requests", None)
    if pending is not None:
        pending.add(request)
        return
    _refresh_leakage_now({request})


def _refresh_leakage_now(requests):
    if not requests:
        return
    years = {r for r in requests if r != LATEST}
    rows = LeakageIndex.objects.none()
    if years:
        rows = LeakageIndex.objects.filter(year__gte=min(years))
    pks = set(rows.values_list('pk', flat=True))
    if LATEST in requests:
        latest = LeakageIndex.objects.order_by('-year').values_list('pk', flat=True).first()
        if latest is not None:
            pks.add(latest)
    _resave(LeakageIndex.objects.filter(pk__in=pks).order_by('year'))


# ── population -> consumption -> demand -> supply security ───────────

# Per-thread set of cities whose water refresh is postponed; None when not deferring.
_deferred = threading.local()


@contextmanager
def deferred_water_refresh():
    """
    Postpone the population -> water refresh until the block ends, then run it
    once per affected city. A CBS forecast import saves ~28 years x 3 variants
    per city; without this each median-forecast row would re-run the whole
    water chain of its city. Nested uses defer to the outermost one.
    """
    if getattr(_deferred, "pending", None) is not None:
        yield
        return

    _deferred.pending = set()
    _deferred.security = set()
    _deferred.freshwater = set()
    _deferred.users = set()
    _deferred.coverage = set()
    _deferred.allocation = set()
    _deferred.tariff = set()

    def take():
        queued = (_deferred.pending, _deferred.security, _deferred.freshwater,
                  _deferred.users, _deferred.coverage, _deferred.allocation, _deferred.tariff)
        _deferred.pending = _deferred.security = _deferred.freshwater = None
        _deferred.users = _deferred.coverage = _deferred.allocation = _deferred.tariff = None
        return queued

    # The LeakageIndex refreshes requested by the block and by the flush below
    # (pipes, coverage records) run once when it ends.
    with _batched_leakage():
        try:
            yield
        except BaseException:
            queued = take()
            try:
                _flush_water_refresh(*queued)
            except Exception:
                # e.g. the transaction is already broken; don't mask the original error
                logger.exception("Deferred water refresh failed after an aborted block")
            raise
        else:
            _flush_water_refresh(*take())


def _flush_water_refresh(city_ids, security_city_ids=(), freshwater_ids=(),
                         users_neighborhood_ids=(), coverage_city_ids=(), allocation=(), tariff=()):
    if tariff:   # a tariff import saves one row per year: refresh the prices once
        _refresh_electricity_prices(tariff)
    if users_neighborhood_ids or coverage_city_ids:
        _refresh_users(users_neighborhood_ids, coverage_city_ids)
    security_city_ids = set(security_city_ids)
    if freshwater_ids:
        # Each source's post_save refreshes every city's supply security:
        # collect those requests and run them once with the others below.
        _deferred.security = set()
        try:
            _resave(AvailableFreshWater.objects.filter(pk__in=freshwater_ids))
        finally:
            security_city_ids |= _deferred.security
            _deferred.security = None
    # The demand records re-saved below each ask for an allocation: run it once.
    _deferred.allocation = set()
    try:
        for city_id in city_ids:
            _refresh_city_water(city_id)
        wanted = bool(allocation) or bool(_deferred.allocation)
    finally:
        _deferred.allocation = None
    if wanted:   # new demand records change what the wells are asked for
        _refresh_extraction_allocation()
    # cities whose chain was just re-run already have a fresh SupplySecurity
    _refresh_latest_supply_security(set(security_city_ids) - set(city_ids))


def _refresh_city_water(city_id):
    """
    Re-save the city's ConsumptionCapita records: that recalculates
    total_consumption_m3_yr with the new baseline population and, through the
    ConsumptionCapita receiver below, TotalWaterDemand and MeteredResidential.
    """
    pending = getattr(_deferred, "pending", None)
    if pending is not None:
        pending.add(city_id)
        return
    _resave(ConsumptionCapita.objects.filter(city_id=city_id))


@receiver(post_save, sender=City, dispatch_uid="water_city_saved")
def city_saved(sender, instance, raw=False, **kwargs):
    if not raw:
        _refresh_city_water(instance.pk)
        _refresh_watershed_neighbours(instance.pk)


@receiver(city_population_changed, dispatch_uid="water_city_population_changed")
def city_population_cascaded(sender, city_id, **kwargs):
    """
    The population cascade uses queryset.update(), which never fires post_save(City).
    Neighborhood populations also set each city's share of its watersheds' extraction.

    DAG edge: Total_Population -> Total_Water_Prod (watershed share) -> Supply_Security
    """
    _refresh_city_water(city_id)
    _refresh_watershed_neighbours(city_id)


@receiver(post_save, sender=PopulationProjection, dispatch_uid="water_projection_saved")
@receiver(post_delete, sender=PopulationProjection, dispatch_uid="water_projection_deleted")
def projection_changed(sender, instance, raw=False, **kwargs):
    """
    The stored chain uses the median forecast of each record's year as its
    population (watersupply/calculations/chain.py::baseline_population), so a new or
    corrected forecast is a population change. The low/high variants only feed
    the dashboard's what-if, which is computed per request.

    DAG edges: Population_Growth -> Total_Population -> Total_Water_Demand
    """
    if raw or instance.scenario != DEFAULT_SCENARIO:
        return
    _refresh_city_water(instance.city_id)


@receiver(post_save, sender=ConsumptionCapita, dispatch_uid="water_consumption_saved")
@receiver(post_delete, sender=ConsumptionCapita, dispatch_uid="water_consumption_deleted")
def consumption_saved(sender, instance, raw=False, **kwargs):
    """
    A year without its own record uses the closest earlier one
    (ConsumptionCapita.for_year), so a record can feed the demand of many
    years: refresh every demand record of the city.

    DAG edge: ConsumptionCapita -> Total_Water_Demand
    """
    if raw:
        return
    _resave(TotalWaterDemand.objects.filter(city_id=instance.city_id))
    _resave(MeteredResidential.objects.filter(
        userLocation__neighborhood__district__city_id=instance.city_id))


@receiver(post_save, sender=TotalWaterDemand, dispatch_uid="water_demand_saved")
def demand_saved(sender, instance, raw=False, **kwargs):
    if not raw:
        _refresh_extraction_allocation()   # DAG edge: Total_Water_Demand -> Total_Extraction
        _resave(SupplySecurity.objects.filter(city_id=instance.city_id, year=instance.year))


@receiver(post_delete, sender=TotalWaterDemand, dispatch_uid="water_demand_deleted")
def demand_deleted(sender, instance, **kwargs):
    """DAG edge: Total_Water_Demand -> Total_Extraction"""
    _refresh_extraction_allocation()


# ── extraction / imported water -> production, OPEX, supply security ─

@receiver(post_save, sender=ExtractionWater, dispatch_uid="water_extraction_saved")
@receiver(post_delete, sender=ExtractionWater, dispatch_uid="water_extraction_deleted")
def extraction_changed(sender, instance, raw=False, **kwargs):
    if raw:
        return
    _refresh_extraction_allocation()   # permit, capacity or activity changed: DAG edge Total_Water_Demand -> Total_Extraction
    _resave(TotalWaterProduction.objects.filter(source=instance.source_id).distinct())
    _refresh_latest_opex()
    # The well's water is shared by every city of its watershed, wherever the well lies
    watershed_id = (
        AvailableFreshWater.objects.filter(pk=instance.source_id)
        .values_list('watershed_id', flat=True).first()
        or Watershed.objects.filter(geom__contains=instance.geom).values_list('pk', flat=True).first()
    )
    if watershed_id is not None:
        city_ids = _cities_in_watersheds([watershed_id])
    else:
        city_ids = City.objects.filter(geom__intersects=instance.geom).values_list('pk', flat=True)
    _refresh_latest_supply_security(list(city_ids))


@receiver(post_save, sender=Watershed, dispatch_uid="water_watershed_saved")
@receiver(post_delete, sender=Watershed, dispatch_uid="water_watershed_deleted")
@receiver(post_save, sender=AvailableFreshWater, dispatch_uid="water_freshwater_saved")
@receiver(post_delete, sender=AvailableFreshWater, dispatch_uid="water_freshwater_deleted")
def watershed_changed(sender, instance, raw=False, **kwargs):
    """
    Watersheds (and which watershed a source belongs to) decide which cities
    share a well's water. Rare edits, so every city's latest record is refreshed.

    DAG edge: Available_FW -> Total_Extraction -> Total_Water_Prod -> Supply_Security
    """
    if not raw:
        _refresh_latest_supply_security()


@receiver(post_save, sender=ImportedWater, dispatch_uid="water_imported_saved")
@receiver(post_delete, sender=ImportedWater, dispatch_uid="water_imported_deleted")
def imported_changed(sender, instance, raw=False, **kwargs):
    if raw:
        return
    _refresh_extraction_allocation()   # imports cover part of the demand
    if instance.pk:
        _resave(TotalWaterProduction.objects.filter(source_imported=instance.pk).distinct())
    _refresh_latest_opex()
    _refresh_latest_supply_security()  # imported water supplies every city


@receiver(m2m_changed, sender=TotalWaterProduction.source.through,
          dispatch_uid="water_production_sources_changed")
@receiver(m2m_changed, sender=TotalWaterProduction.source_imported.through,
          dispatch_uid="water_production_imported_changed")
def production_links_changed(sender, instance, action, reverse, pk_set, **kwargs):
    """Sources are attached after the row is created, so recalculate once they are."""
    if action not in ('post_add', 'post_remove', 'post_clear'):
        return
    if reverse:
        _resave(TotalWaterProduction.objects.filter(pk__in=pk_set or []))
    else:
        _resave([instance])


# ── other OPEX inputs ────────────────────────────────────────────────

@receiver(post_save, sender=MeteredResidential, dispatch_uid="water_metered_saved")
@receiver(post_delete, sender=MeteredResidential, dispatch_uid="water_metered_deleted")
def metered_changed(sender, instance, raw=False, **kwargs):
    if not raw:
        _refresh_latest_opex()


@receiver(post_save, sender=WaterTreatment, dispatch_uid="water_treatment_saved")
@receiver(post_delete, sender=WaterTreatment, dispatch_uid="water_treatment_deleted")
def treatment_changed(sender, instance, raw=False, **kwargs):
    if not raw:
        _resave(OPEX.objects.filter(year=instance.year))


def _refresh_electricity_prices(tariff_years):
    """
    Re-derive what the electricity price of the given tariff years prices: each well's energy_EUR_m3 (update(), no
    post_save, so one query per well instead of the whole well cascade) and the production and OPEX records of the
    years the tariffs price (their own year, and every year without a tariff row, which is priced from the
    nearest one). Queued while deferred_water_refresh() is active.

    DAG edges: Energy_Cost -> Energy_Consumption (well energy_EUR_m3),
               Energy_Cost -> Total_Water_Prod,
               Energy_Consumption -> OPEX (the price turns the kWh into EUR)
    """
    pending = getattr(_deferred, "tariff", None)
    if pending is not None:
        pending.update(tariff_years)
        return
    from core.cache import bump_layer_version

    changed = False
    for well in ExtractionWater.objects.filter(pumpEnergyRate_kWh_h__isnull=False):
        before = (well.energy_EUR_m3, well.opex_EUR_m3)
        well.derive_energy_cost()
        if (well.energy_EUR_m3, well.opex_EUR_m3) != before:
            ExtractionWater.objects.filter(pk=well.pk).update(
                energy_EUR_m3=well.energy_EUR_m3, opex_EUR_m3=well.opex_EUR_m3)
            changed = True
    if changed:
        bump_layer_version(ExtractionWater)
    own = set(EnergyTariff.objects.values_list('year', flat=True))
    for model in (TotalWaterProduction, OPEX):
        rows = model.objects.filter(year__in=set(tariff_years)) | model.objects.exclude(year__in=own)
        _resave(rows.distinct())


@receiver(post_save, sender=EnergyTariff, dispatch_uid="water_tariff_saved")
@receiver(post_delete, sender=EnergyTariff, dispatch_uid="water_tariff_deleted")
def tariff_changed(sender, instance, raw=False, **kwargs):
    """
    The consumer electricity tariff of a year prices the pumps and the treatment plants of that year.

    DAG edges: Energy_Cost -> Energy_Consumption, Energy_Cost -> Total_Water_Prod,
               Energy_Consumption -> OPEX
    """
    if raw:
        return
    _refresh_electricity_prices({instance.year})


# ── network -> coverage, OPEX ────────────────────────────────────────

# ── residents, pipes -> number of users -> coverage ──────────────────

# Depth of the _refresh_users() calls running on this thread: while > 0 the
# users and coverage receivers leave the coverage to the refresh, which
# re-saves it once at the end (and so cannot re-enter itself).
_users_batch = threading.local()


def _in_users_refresh():
    return getattr(_users_batch, "depth", 0) > 0


def _refresh_users(neighborhood_ids, coverage_city_ids=()):
    """
    Re-save the UsersLocation of each given neighborhood (creating it where the
    neighborhood holds properties with residents but has no row yet), then the
    CoverageWaterSupply records of their cities and of `coverage_city_ids`.
    Queued while deferred_water_refresh() is active.

    DAG edges: Total_Population -> NumberUsers, Coverage_WS_Area -> NumberUsers,
               NumberUsers -> Coverage_WS
    """
    neighborhood_ids = {n for n in neighborhood_ids if n is not None}
    coverage_city_ids = {c for c in coverage_city_ids if c is not None}
    if not neighborhood_ids and not coverage_city_ids:
        return
    pending = getattr(_deferred, "users", None)
    if pending is not None:
        pending.update(neighborhood_ids)
        _deferred.coverage.update(coverage_city_ids)
        return

    _users_batch.depth = getattr(_users_batch, "depth", 0) + 1
    try:
        with _batched_leakage():
            _refresh_users_now(neighborhood_ids, coverage_city_ids)
    finally:
        _users_batch.depth -= 1


def _refresh_users_now(neighborhood_ids, coverage_city_ids):
    from administrative.models import Neighborhood

    from .calculations.users import neighborhoods_with_residents

    if neighborhood_ids:
        existing = list(UsersLocation.objects.filter(neighborhood_id__in=neighborhood_ids))
        _resave(existing)
        have = {u.neighborhood_id for u in existing}
        for neighborhood_id in sorted(neighborhoods_with_residents(neighborhood_ids) - have):
            _resave([UsersLocation(neighborhood_id=neighborhood_id)])
        coverage_city_ids |= set(
            Neighborhood.objects.filter(pk__in=neighborhood_ids, district__isnull=False)
            .values_list('district__city_id', flat=True))
    _resave(CoverageWaterSupply.objects.filter(city_id__in=coverage_city_ids - {None}))
    _refresh_latest_opex()   # DAG edge: NumberUsers -> Water_Tariff_Afford (once per refresh)


def _city_neighborhoods(city_id):
    from administrative.models import Neighborhood

    return Neighborhood.objects.filter(district__city_id=city_id).values_list('pk', flat=True)


@receiver(residents_changed, dispatch_uid="water_residents_changed")
def residents_updated(sender, city_id, **kwargs):
    """
    housing/signals.py rewrote Property.residents with update() (no post_save).

    DAG edge: Total_Population -> NumberUsers (users = residents of each property)
    """
    _refresh_users(_city_neighborhoods(city_id))


def _neighborhood_of_building(building_id):
    from builtup.models import Building

    return Building.objects.filter(pk=building_id).values_list('neighborhood_id', flat=True).first()


# Not connected to one sender: proxies of Property (housing.ResidentialProperty)
# send signals with themselves as sender, and watersupply must not import housing.
@receiver(pre_save, dispatch_uid="water_property_presave")
def property_presave(sender, instance, raw=False, **kwargs):
    """Remember the stored neighborhood, so a moved property refreshes both."""
    if raw or instance.pk is None or not isinstance(instance, Property):
        return
    instance._water_old_neighborhood = (
        Property.objects.filter(pk=instance.pk)
        .values_list('building__neighborhood_id', flat=True).first())


@receiver(post_save, dispatch_uid="water_property_saved")
@receiver(post_delete, dispatch_uid="water_property_deleted")
def property_changed(sender, instance, raw=False, **kwargs):
    """
    A property (users location) added, moved or removed changes its
    neighborhood's users and, by its distance to the pipes, the population served.

    DAG edges: Total_Population -> NumberUsers, Coverage_WS_Area -> NumberUsers
    """
    if raw or not isinstance(instance, Property):
        return
    _refresh_users({_neighborhood_of_building(instance.building_id),
                    getattr(instance, '_water_old_neighborhood', None)})


def _max_service_buffer_m():
    from django.db.models import Max

    from .calculations.users import DEFAULT_SERVICE_BUFFER_M

    stored = CoverageWaterSupply.objects.aggregate(m=Max('buffer_m'))['m']
    return max(stored or 0, DEFAULT_SERVICE_BUFFER_M)


@receiver(pre_save, sender=PipeNetwork, dispatch_uid="water_pipe_presave")
def pipe_presave(sender, instance, raw=False, **kwargs):
    """Remember the stored line, so the users near a moved pipe's old route are refreshed too."""
    if raw or instance.pk is None:
        return
    instance._water_old_geom = PipeNetwork.objects.filter(pk=instance.pk).values_list('geom', flat=True).first()


@receiver(post_save, sender=PipeNetwork, dispatch_uid="water_pipe_saved")
@receiver(post_delete, sender=PipeNetwork, dispatch_uid="water_pipe_deleted")
def pipe_changed(sender, instance, raw=False, **kwargs):
    """
    DAG edges: Network -> Coverage_WS_Area, Network -> Coverage_WS (cities the
               pipe crosses); Coverage_WS_Area -> NumberUsers (the properties
               within the service buffer of its old and new route)
    """
    from .calculations.users import neighborhoods_near

    if raw:
        return
    geoms = [instance.geom, getattr(instance, '_water_old_geom', None)]
    cities = set()
    for geom in geoms:
        if geom is not None:
            cities.update(City.objects.filter(geom__intersects=geom).values_list('pk', flat=True))
    with _batched_leakage():
        _refresh_users(neighborhoods_near(geoms, _max_service_buffer_m()), cities)
        _refresh_latest_opex()
        _refresh_leakage(LATEST)   # DAG edge: Network -> ILI (mains length; pipes have no year)


@receiver(post_save, sender=CoverageWaterSupply, dispatch_uid="water_coverage_saved")
def coverage_saved(sender, instance, raw=False, **kwargs):
    """
    The users locations take their service buffer from the city's latest
    coverage record: a new latest record or a changed buffer_m re-derives them.
    Skipped while a users refresh is running (it re-saves the coverage itself).

    DAG edge: Coverage_WS_Area -> NumberUsers
    """
    if raw or instance.city_id is None:
        return
    # DAG edge: Network -> ILI (the city's connections and pressure of this year
    # are used by every later LeakageIndex until a newer coverage record exists)
    _refresh_leakage(instance.year)
    if _in_users_refresh():
        return
    latest = (CoverageWaterSupply.objects.filter(city_id=instance.city_id)
              .order_by('-year', '-id').values_list('pk', flat=True).first())
    if latest != instance.pk:
        return
    stale = (UsersLocation.objects
             .filter(neighborhood__district__city_id=instance.city_id, buffer_m__isnull=False)
             .exclude(buffer_m=instance.buffer_m))
    if stale.exists():
        _refresh_users(_city_neighborhoods(instance.city_id))


@receiver(urban_area_changed, dispatch_uid="water_urban_area_changed")
def urban_area_updated(sender, city_id, **kwargs):
    """
    physicalEnv rewrote the city's neighborhood urban_area from its land cover
    (update(), no post_save): re-save the city's coverage records so their
    urban area outside the service area follows. Deferred with the users.

    DAG edge: CityArea -> Network (partial: flagged, not extended)
    """
    _refresh_users((), {city_id})


@receiver(post_save, sender=UsersLocation, dispatch_uid="water_users_saved")
@receiver(post_delete, sender=UsersLocation, dispatch_uid="water_users_deleted")
def users_changed(sender, instance, raw=False, **kwargs):
    """
    DAG edges: NumberUsers -> Coverage_WS (the city's coverage records)
               NumberUsers -> Metered_Res_Water (populationServed of the meters)
    """
    if raw:
        return
    if 'created' in kwargs:   # post_save: the meters of this location
        _resave(MeteredResidential.objects.filter(userLocation=instance))
    if _in_users_refresh():
        return
    _resave(CoverageWaterSupply.objects.filter(
        city__isnull=False, city__district__neighborhood=instance.neighborhood_id
    ).distinct())


@receiver(post_save, sender=UsersLocation, dispatch_uid="water_users_cost_saved")
@receiver(post_delete, sender=UsersLocation, dispatch_uid="water_users_cost_deleted")
def users_cost_changed(sender, instance, raw=False, **kwargs):
    """
    The total number of users is the divisor of the supply cost per user: re-save
    the latest OPEX record. Inside a users refresh the refresh does it once at its end.

    DAG edge: NumberUsers -> Water_Tariff_Afford
    """
    if raw or _in_users_refresh():
        return
    _refresh_latest_opex()


# ── non-revenue water -> ILI of the year ─────────────────────────────

@receiver(post_save, sender=NonRevenueWater, dispatch_uid="water_nrw_saved")
@receiver(post_delete, sender=NonRevenueWater, dispatch_uid="water_nrw_deleted")
def nrw_changed(sender, instance, raw=False, **kwargs):
    """
    A real loss changes the year's CARL: re-save the year's LeakageIndex
    (created on the first loss record of a year). Apparent losses do not
    enter the ILI.

    DAG edge: Real_Losses -> ILI
    """
    if raw or instance.type != NonRevenueWater.LossesTypes.Real:
        return
    row = LeakageIndex.objects.filter(year=instance.year).first() or LeakageIndex(year=instance.year)
    _resave([row])


# ── soil, land cover, groundwater, meteorology -> available fresh water ─

def _skip_raw(raw):
    """
    Fixtures and backup loads skip the refresh, except the map editor's
    Restore: it rewrites land cover with raw saves (the urban-fabric ring of
    a building) inside deferred_cascades(), so the sources over it are
    re-derived once at the end.
    """
    if not raw:
        return False
    from core.editing import is_restoring
    return not is_restoring()


def refresh_freshwater(extent=None, pks=None):
    """
    Re-save the AvailableFreshWater sources overlapping `extent` (a geometry
    in the storage CRS) or with the given pks, so save() re-derives their
    infiltration rate, recharge depth and yield. Queued while
    deferred_water_refresh() is active. Also called by the importer's bulk
    finalizers (importer/batching.py), since bulk_create fires no post_save.
    """
    if pks is None:
        if extent is None:
            return
        pks = AvailableFreshWater.objects.filter(geom__intersects=extent).values_list('pk', flat=True)
    pks = set(pks)
    if not pks:
        return
    pending = getattr(_deferred, "freshwater", None)
    if pending is not None:
        pending.update(pks)
        return
    _flush_water_refresh((), (), pks)


def bbox_polygon(box, srid=None):
    """Polygon of an (xmin, ymin, xmax, ymax) extent in the storage CRS (None for None)."""
    from django.conf import settings
    from django.contrib.gis.geos import Polygon

    if not box:
        return None
    polygon = Polygon.from_bbox(box)
    polygon.srid = srid or settings.COORDINATE_SYSTEM
    return polygon


def _raster_extent(raster):
    if raster is None:
        return None
    try:
        return bbox_polygon(raster.extent, raster.srid)
    except Exception:  # an unreadable raster: nothing to locate
        return None


@receiver(post_save, sender=SoilArea, dispatch_uid="water_soilarea_saved")
@receiver(post_delete, sender=SoilArea, dispatch_uid="water_soilarea_deleted")
@receiver(post_save, sender=LandCoverVector, dispatch_uid="water_landcover_saved")
@receiver(post_delete, sender=LandCoverVector, dispatch_uid="water_landcover_deleted")
def soil_or_landcover_changed(sender, instance, raw=False, **kwargs):
    """
    DAG edges: LandCover -> Infiltration -> Available_FW
               Soil_Type -> Infiltration -> Available_FW
    """
    if not _skip_raw(raw):
        refresh_freshwater(instance.geom)


@receiver(post_save, sender=SoilType, dispatch_uid="water_soiltype_saved")
def soil_type_changed(sender, instance, created=False, raw=False, **kwargs):
    """A renamed soil type can change its hydrologic group. DAG edge: Soil_Type -> Infiltration"""
    from django.contrib.gis.db.models import Extent

    if created or _skip_raw(raw):
        return  # a new type has no areas yet
    box = SoilArea.objects.filter(soil_type=instance).aggregate(e=Extent('geom'))['e']
    refresh_freshwater(bbox_polygon(box))


@receiver(post_save, sender=GroundwaterDepth, dispatch_uid="water_groundwater_saved")
@receiver(post_delete, sender=GroundwaterDepth, dispatch_uid="water_groundwater_deleted")
def groundwater_changed(sender, instance, raw=False, **kwargs):
    """
    Shallow groundwater turns undrained soil into group D.
    DAG edge: Soil_Type -> Infiltration (groundwater rule)
    """
    if not _skip_raw(raw):
        refresh_freshwater(_raster_extent(instance.depth_raster))


@receiver(landcover_created, sender=LandCoverVector, dispatch_uid="water_landcover_created")
def landcover_rows_created(sender, pks, **kwargs):
    """Land cover inserted with raw SQL by the map editor (physicalEnv/calculations/landcover.py). DAG edge: LandCover -> Infiltration"""
    from django.contrib.gis.db.models import Extent

    box = LandCoverVector.objects.filter(pk__in=pks).aggregate(e=Extent('geom'))['e']
    refresh_freshwater(bbox_polygon(box))


def _sources_near_stations(station_ids):
    """
    Sources that may take their meteorology from one of these stations: those
    with one of them among the stations weather.calculations.water_balance would try.
    """
    from django.contrib.gis.db.models.functions import Distance

    from weather.models import WeatherStation
    from weather.calculations.water_balance import MAX_STATIONS

    station_ids = set(station_ids)
    daily = Meteorology.objects.filter(reference_et_mm__isnull=False).values('station_id')
    candidates = WeatherStation.objects.filter(pk__in=daily)
    pks = []
    for source in AvailableFreshWater.objects.only('pk', 'geom'):
        if source.geom is None:
            continue
        nearest = (candidates.annotate(d=Distance('geom', source.geom.point_on_surface))
                   .order_by('d').values_list('pk', flat=True)[:MAX_STATIONS])
        # a deleted station's rows are gone: it is no longer a candidate, so
        # refresh sources whose nearest candidates it could have displaced
        if station_ids & set(nearest) or len(nearest) < MAX_STATIONS:
            pks.append(source.pk)
    return pks


@receiver(daily_water_balance_changed, dispatch_uid="water_daily_balance_imported")
def daily_balance_imported(sender, station_ids, **kwargs):
    """Bulk KNMI daily import (weather/knmi.py::store_daily). DAG edge: Meteorology -> Available_FW"""
    refresh_freshwater(pks=_sources_near_stations(station_ids))


@receiver(post_save, sender=Meteorology, dispatch_uid="water_meteorology_saved")
@receiver(post_delete, sender=Meteorology, dispatch_uid="water_meteorology_deleted")
def meteorology_changed(sender, instance, raw=False, **kwargs):
    """
    A daily water-balance row (reference ET set) saved or deleted one at a time.
    DAG edge: Meteorology -> Available_FW
    """
    if raw or instance.reference_et_mm is None:
        return
    refresh_freshwater(pks=_sources_near_stations([instance.station_id]))


# ── Stored climate scenario runs (weather.ClimateScenarioRun) ─────────
#
# A run is created by a staff POST, never bulk-written or imported, so these
# receivers need no deferral. The results are a snapshot: later soil, land
# cover, KNMI or CBS changes do not touch them (the run shows them as stale;
# "Recalculate" re-saves the run). Observed rows are never written here.

def _sources_of_run(run):
    """AvailableFreshWater sources intersecting the run's unit (all of them without a unit geometry)."""
    unit = run.unit()
    geom = getattr(unit, "geom", None)
    sources = AvailableFreshWater.objects.all()
    return sources.filter(geom__intersects=geom) if geom is not None else sources.none()


@receiver(post_save, sender="weather.ClimateScenarioRun", dispatch_uid="water_climate_run_freshwater")
def climate_run_freshwater(sender, instance, raw=False, **kwargs):
    """
    DAG edge: Climate_Change -> Meteorology -> Available_FW
    One ScenarioFreshWater per source of the unit, re-saved so its save()
    recomputes the recharge with the scenario's rain and ET.
    """
    from .models import ScenarioFreshWater

    if raw or instance.status == "failed":
        return
    _resave(ScenarioFreshWater.objects.get_or_create(run=instance, source=source)[0]
            for source in _sources_of_run(instance))


@receiver(post_save, sender="weather.ClimateScenarioRun", dispatch_uid="water_climate_run_security")
def climate_run_security(sender, instance, raw=False, **kwargs):
    """
    DAG edges: Total_Population -> Total_Water_Demand -> Supply_Security
    (the run's population year, variant and growth). Connected after
    climate_run_freshwater, so it sums the fresh scenario recharge.
    """
    from .models import ScenarioWaterSecurity

    if raw or instance.status == "failed":
        return
    _resave([ScenarioWaterSecurity.objects.get_or_create(run=instance)[0]])


@receiver(post_save, sender="watersupply.ScenarioFreshWater", dispatch_uid="water_scenario_freshwater_saved")
def scenario_freshwater_saved(sender, instance, raw=False, **kwargs):
    """
    DAG edge: Available_FW -> (scenario recharge beside the extraction)
    A source recomputed alone (e.g. from the admin) updates its run's
    security; while a run is being created the security row does not exist
    yet and is made once by climate_run_security.
    """
    from .models import ScenarioWaterSecurity

    if raw:
        return
    _resave(ScenarioWaterSecurity.objects.filter(run_id=instance.run_id))
