"""
Batch-import helpers shared by the file-upload and external-data importers.

- SpatialParentIndex: resolves a feature's spatial parent (e.g. the City a
  land-cover polygon lies in) with prepared GEOS geometries and a bbox
  pre-check, instead of a linear scan of full point-in-polygon tests.
- deferred_cascades(): postpones the population and urban-area signal
  cascades until the end of an import, so they run once per affected parent
  instead of once per saved row.
- BulkWriter: writes rows with bulk_create (INSERT ... ON CONFLICT for
  upserts) for the models listed in BULK_IMPORT_MODELS.

See docs/PERFORMANCE.md §2 and §3.
"""
import logging
from contextlib import ExitStack, contextmanager

from django.db import models, transaction

from administrative.signals import deferred_population_cascade
from core.cache import bump_layer_version
from physicalEnv.signals import deferred_building_heights, deferred_urban_area, schedule_urban_area_recompute
from watersupply.signals import deferred_water_refresh, refresh_freshwater
from housing.signals import deferred_housing_refresh
from builtup.signals import (
    deferred_accessibility_refresh, deferred_canyon_refresh, schedule_accessibility, schedule_streets,
    streets_in_extent,
)
from builtup.calculations.urbanisation import deferred_urbanisation_refresh

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Spatial parent lookup
# ---------------------------------------------------------------------------

class SpatialParentIndex:
    """
    Point-in-polygon lookup against a fixed set of parent rows.

    Each parent's geometry is prepared once (GEOS builds its internal index
    on first use), and a parent is only tested when the probe point falls
    inside its bounding box. The probe is the feature's point_on_surface,
    which, unlike its centroid, always lies on the feature itself, so a
    concave or ring-shaped feature is attributed to the parent it actually
    covers.
    """

    def __init__(self, parents):
        self._entries = []
        for parent in parents:
            geom = parent.geom
            if geom is None or geom.empty:
                continue
            self._entries.append((parent, geom.prepared, geom.extent))

    def __bool__(self):
        return bool(self._entries)

    def __len__(self):
        return len(self._entries)

    @classmethod
    def for_model(cls, ParentModel, extra_fields=()):
        """Load only what the lookup needs: pk, geom and any attributes read off the parent."""
        fields = ["pk", "geom", *(f for f in extra_fields if f)]
        return cls(ParentModel.objects.only(*fields))

    def find(self, geom):
        """The parent containing `geom`'s representative point, or None."""
        if geom is None or geom.empty:
            return None
        point = geom if geom.geom_type == "Point" else geom.point_on_surface
        x, y = point.x, point.y
        candidates = [
            (parent, prepared) for parent, prepared, (xmin, ymin, xmax, ymax) in self._entries
            if xmin <= x <= xmax and ymin <= y <= ymax
        ]
        for parent, prepared in candidates:
            if prepared.contains(point):
                return parent
        # A point exactly on a shared boundary is in neither interior; take
        # the first parent that touches it, as the old centroid lookup did.
        for parent, prepared in candidates:
            if prepared.intersects(point):
                return parent
        return None


# ---------------------------------------------------------------------------
# Deferred signal cascades
# ---------------------------------------------------------------------------

@contextmanager
def deferred_cascades():
    """
    Run the administrative population cascade, the land-cover urban-area
    recompute, the population -> water refresh and the population -> housing
    demand / residents refresh once per affected parent when the block ends,
    instead of once per row saved inside it. Enter this inside the import's
    transaction so the recompute commits (or rolls back) with the rows.
    """
    with ExitStack() as stack:
        # Exit order is the reverse: urban area first (it re-enters the
        # population cascade directly), then the deferred population cascade
        # (which announces city_population_changed), and the water and housing
        # refreshes last, so they collect the cities of both and run once per city.
        # Water exits after housing: the water users are the residents housing
        # writes onto the dwellings (residents_changed).
        # The canyon refresh depends on no other cascade: its place is free.
        # The Degree of Urbanisation refresh reads the neighborhoods' own
        # population and land cover; entered first, it exits last, after every
        # other cascade has settled.
        # The accessibility refresh reads the facilities, parks, network and building
        # footprints as the import left them; entered before everything, it runs last.
        stack.enter_context(deferred_accessibility_refresh())
        stack.enter_context(deferred_urbanisation_refresh())
        stack.enter_context(deferred_canyon_refresh())
        stack.enter_context(deferred_water_refresh())
        stack.enter_context(deferred_housing_refresh())
        stack.enter_context(deferred_population_cascade())
        stack.enter_context(deferred_urban_area())
        # Buildings saved without a height are measured from the DSM once, when
        # the block ends; entered last, it exits first, before the canyon refresh
        # that reads the heights.
        stack.enter_context(deferred_building_heights())
        yield


# ---------------------------------------------------------------------------
# Bulk writes
# ---------------------------------------------------------------------------

def _refresh_freshwater_over(rows):
    """Replays watersupply's soil/land-cover receivers: one extent for the whole batch."""
    from django.contrib.gis.geos import GeometryCollection

    geoms = [row.geom for row in rows if getattr(row, "geom", None) is not None]
    if geoms:
        refresh_freshwater(GeometryCollection(*geoms, srid=geoms[0].srid).envelope)


def _refresh_canyons_over(rows):
    """Replays builtup's street_saved (Streets -> Canyon_Aspect) for bulk-written streets."""
    schedule_streets([row.pk for row in rows if row.pk is not None])
    # rows whose pk the INSERT did not hand back: find them again by extent
    extents = [row.geom.extent for row in rows if row.pk is None and getattr(row, "geom", None) is not None]
    if extents:
        schedule_streets(streets_in_extent(extents))


def _refresh_accessibility_over(rows):
    """Replays builtup's facility_access_saved (Facilities -> Accessibility) for bulk-written facilities."""
    from builtup.calculations.accessibility import facility_category

    schedule_accessibility([
        row.geom for row in rows
        if getattr(row, "geom", None) is not None and facility_category(row.type, row.subtype)
    ])


def _finalize_landcover(rows):
    from physicalEnv.calculations.albedo import measure_missing, set_default_materials
    from physicalEnv.calculations.landcover import refresh_percentages

    for city_id in {row.city_id for row in rows if row.city_id}:
        refresh_percentages(city_id)      # replays the percentage pre_save
        set_default_materials(city_id)    # replays the material part of the albedo pre_save
        measure_missing(city_id)          # RS_Imagery -> LandCover for an albedo raster imported earlier
        schedule_urban_area_recompute(city_id)
    _refresh_freshwater_over(rows)       # replays watersupply/signals.py
    _mark_heat_input("land cover")       # replays urban_heat/signals.py


def _fill_urban_soil(rows):
    """Stores the built-up land the soil map leaves blank as "Urban land" soil areas (physicalEnv/calculations/urban_soil.py)."""
    from django.contrib.gis.geos import GeometryCollection

    from physicalEnv.calculations.urban_soil import fill_urban_soil_gaps

    geoms = [row.geom for row in rows if getattr(row, "geom", None) is not None]
    if not geoms:
        return
    try:
        fill_urban_soil_gaps(GeometryCollection(*geoms, srid=geoms[0].srid).envelope, refresh=False)
    except Exception:
        # never fail a soil import over the urban fill; the soil map itself is stored
        logger.exception("Urban land soil areas failed; built-up land keeps no soil")


def _finalize_soil(rows):
    _fill_urban_soil(rows)
    _refresh_freshwater_over(rows)       # replays watersupply/signals.py
    _mark_heat_input("soil")             # replays urban_heat/signals.py


def _mark_heat_input(name):
    from urban_heat.signals import mark_heat_input_changed
    mark_heat_input_changed(name)


def _fill_tree_heights(rows):
    """Measures the height of bulk-written trees that have none from the DSM (it scales the 3D tree model)."""
    from django.db.models import Q

    from nature.models import Tree
    from physicalEnv.calculations.tree_heights import fill_from_dsm

    pks = [row.pk for row in rows if row.pk is not None]
    keys = [row.sourceID for row in rows if row.pk is None and row.sourceID]
    try:
        fill_from_dsm(Tree.objects.filter(Q(pk__in=pks) | Q(sourceID__in=keys)))
    except Exception:
        # never fail an import over a visualisation parameter
        logger.exception("Tree heights from the DSM failed; the imported trees keep the default height")


# Models the importer may write with bulk_create. bulk_create skips save()
# and post_save/post_delete, so a model belongs here only when it has no
# save() override (checked again at runtime) and when every post_save
# receiver it has is replayed by its finalizer below or is the layer-cache
# invalidation (BulkWriter bumps that itself). Adding a receiver to one of
# these models means adding it to the finalizer, or removing the model.
BULK_IMPORT_MODELS = {
    "physicalEnv.LandCoverVector": _finalize_landcover,   # replays physicalEnv/signals.py
    "builtup.Street": _refresh_canyons_over,              # replays builtup/signals.py
    "builtup.Facility": _refresh_accessibility_over,      # replays builtup/signals.py
    "physicalEnv.SoilArea": _finalize_soil,               # replays watersupply/ and urban_heat/signals.py
    "nature.ProtectedArea": None,
    "nature.WaterWaysLN": None,
    "nature.WaterWaysPG": None,
    "nature.WaterBodies": None,
    "nature.Forests": None,
    "nature.Tree": _fill_tree_heights,                    # height_m from the DSM (physicalEnv/calculations/tree_heights.py)
}


class BulkWriter:
    """
    Collects rows and writes them `batch_size` at a time.

    With a unique field, rows are upserted with INSERT ... ON CONFLICT DO
    UPDATE and counted as created/updated from one lookup of the existing
    keys per batch. Rows with different sets of mapped fields are written in
    separate statements, so a row that lacks a source property never
    overwrites the stored value with the field default (the same behaviour
    as update_or_create's `defaults`). If a batch fails as a whole, it is
    retried row by row so a single bad feature only costs itself.
    """

    def __init__(self, Model, unique_field=None, batch_size=500):
        self.Model = Model
        self.unique_field = unique_field
        self.batch_size = batch_size
        self.finalizer = BULK_IMPORT_MODELS.get(Model._meta.label)
        self.created = 0
        self.updated = 0
        self.errors = []
        self._pending = []
        self._written = []

    @classmethod
    def for_model(cls, Model, unique_field=None, **kwargs):
        """A writer when `Model` can safely be bulk-written, otherwise None (use the row path)."""
        if Model._meta.label not in BULK_IMPORT_MODELS:
            return None
        if Model.save is not models.Model.save:
            logger.warning("%s overrides save(); importing it row by row", Model._meta.label)
            return None
        if unique_field and not Model._meta.get_field(unique_field).unique:
            # ON CONFLICT needs a unique index on the column
            return None
        return cls(Model, unique_field, **kwargs)

    def add(self, field_values):
        self._pending.append(field_values)
        if len(self._pending) >= self.batch_size:
            self.flush()

    def flush(self):
        rows, self._pending = self._pending, []
        if not rows:
            return
        try:
            with transaction.atomic():
                self._write(rows)
        except Exception as exc:
            logger.warning("Bulk write of %d %s rows failed (%s); retrying row by row",
                           len(rows), self.Model._meta.label, exc)
            for field_values in rows:
                try:
                    with transaction.atomic():
                        self._write([field_values])
                except Exception as row_exc:
                    self.errors.append(str(row_exc))

    def finish(self):
        """Write what is left, replay the skipped signals and invalidate the layer cache."""
        self.flush()
        if self._written:
            if self.finalizer:
                self.finalizer(self._written)
            bump_layer_version(self.Model)
        return self.created, self.updated, self.errors

    def _write(self, rows):
        unique = self.unique_field
        groups = {}
        for field_values in rows:
            keyed = bool(unique) and field_values.get(unique) is not None
            groups.setdefault((keyed, frozenset(field_values)), []).append(field_values)

        for (keyed, fields), group in groups.items():
            if not keyed:
                objs = [self.Model(**fv) for fv in group]
                self.Model.objects.bulk_create(objs)
                self.created += len(objs)
                self._written.extend(objs)
                continue

            # One statement can't upsert the same key twice; the last row wins.
            # Keys are normalised to the field's Python type (a WFS code can
            # arrive as an int for a CharField pk) so they compare with the DB's.
            to_python = self.Model._meta.get_field(unique).to_python
            by_key = {to_python(fv[unique]): fv for fv in group}
            existing = set(
                self.Model.objects.filter(**{f"{unique}__in": list(by_key)})
                .values_list(unique, flat=True)
            )
            objs = [self.Model(**fv) for fv in by_key.values()]
            update_fields = [f for f in fields if f != unique]
            if update_fields:
                self.Model.objects.bulk_create(
                    objs, update_conflicts=True,
                    unique_fields=[unique], update_fields=update_fields,
                )
            else:
                self.Model.objects.bulk_create(objs, ignore_conflicts=True)
            self.updated += sum(1 for key in by_key if key in existing)
            self.created += sum(1 for key in by_key if key not in existing)
            self._written.extend(objs)
