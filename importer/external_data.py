"""
External Data Catalog & Import Logic
=====================================
Defines available datasets from PDOK, Sentinel-2, Google Earth Engine, the
KNMI Data Platform and OpenStreetMap (Overpass) that can be fetched and imported into CrossTwin models.

Each catalog entry specifies:
  - source:       'pdok' | 'sentinel2' | 'gee' | 'knmi' | 'osm'
  - key:          unique identifier
  - name:         human-readable display name
  - description:  short description for the UI
  - target_model: Django model path (app_label.ModelName)
  - url/endpoint: where to fetch the data
  - format:       'wfs' | 'wcs' | 'wms' | 'raster' | 'atom' | 'ogc_api' | 'overpass' | 'overpass_network'
  - field_mapping: dict mapping WFS properties → model fields
  - unique_field:  field to use for update_or_create lookup
"""

import json
import logging
import math
import os
import re
import time
from contextlib import nullcontext
from pathlib import Path
from typing import Optional, Dict, Any, Tuple, List
from datetime import date, datetime, timedelta, timezone as dt_timezone
from urllib.parse import urlencode, quote

import requests
from pyproj import Transformer
from django.apps import apps
from django.db import transaction, IntegrityError
from django.contrib.gis.geos import GEOSGeometry, Point, Polygon, MultiPolygon
from django.conf import settings
from django.utils import timezone

from .batching import BulkWriter, SpatialParentIndex, deferred_cascades
from .external_catalog import FIELD_MAPPINGS, CATALOG_BY_KEY
from .utils import to_storage_srid
from .console import say

coordinate_system = settings.COORDINATE_SYSTEM

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Import Handlers
# ---------------------------------------------------------------------------

class ImportResult:
    """Result object for import operations."""
    def __init__(self, status: str, message: str, records_created: int = 0, records_updated: int = 0, file_path: str = None, needs_credentials: bool = False):
        self.status = status  # 'success', 'error', 'skipped', 'pending'
        self.message = message
        self.records_created = records_created
        self.records_updated = records_updated
        self.file_path = file_path
        # True when this failure specifically means "the caller's (or default)
        # credentials didn't authenticate" — the frontend uses this to know
        # when to surface a credentials input rather than just showing an error.
        self.needs_credentials = needs_credentials

    def to_dict(self):
        return {
            "status": self.status,
            "message": self.message,
            "records_created": self.records_created,
            "records_updated": self.records_updated,
            "file_path": self.file_path,
            "needs_credentials": self.needs_credentials,
        }


def ensure_multipolygon(geom: GEOSGeometry) -> MultiPolygon:
    """Convert Polygon to MultiPolygon if needed."""
    if geom.geom_type == 'Polygon':
        return MultiPolygon(geom, srid=geom.srid)  # constructor drops the SRID otherwise
    elif geom.geom_type == 'MultiPolygon':
        return geom
    else:
        raise ValueError(f"Expected Polygon or MultiPolygon, got {geom.geom_type}")


def get_model_class(model_path: str):
    """
    Get Django model class from 'app_label.ModelName' string.
    """
    try:
        return apps.get_model(model_path)
    except LookupError:
        raise ValueError(f"Model not found: {model_path}")


# INSPIRE Planned Land Use namespaces used by Kadaster's "Gepland Landgebruik"
# Atom download -- the only GML feature schema PDOKImporter._import_atom_gml_features
# currently understands. A different Atom dataset with its own feature type
# would need its own tag/namespace handling added there.
_PLU_NS = {
    "plu": "{http://inspire.ec.europa.eu/schemas/plu/4.0}",
    "base": "{http://inspire.ec.europa.eu/schemas/base/3.3}",
    "gml": "{http://www.opengis.net/gml/3.2}",
    "xlink": "{http://www.w3.org/1999/xlink}",
    "xsi": "{http://www.w3.org/2001/XMLSchema-instance}",
}


def _hilucs_lookup(value):
    from physicalEnv.hilucs import hilucs_lookup
    return hilucs_lookup(value)


# __fk_lookup__ "parser" names -> function(source value) returning
# (lookup value, get_or_create defaults), or None when the value is unusable.
_FK_LOOKUP_PARSERS = {
    "hilucs_href": _hilucs_lookup,   # HILUCS URI -> physicalEnv.HILUCSLandUse.code
}


def _resolve_fk_lookups(props: Dict, mapping: Dict, cache: Dict, errors: List[str]) -> Optional[Dict]:
    """
    Resolve the mapping's __fk_lookup__ entries for one feature: a plain
    (non-spatial) FK found by get_or_create-ing a parent row keyed on a
    source property value -- e.g. a land-cover classification string onto
    physicalEnv.LandCoverClasses.class_name, creating the category the first
    time it's seen. Unlike __spatial_fk__, the parent rows don't need to
    exist already, since the target is a small classification lookup table.

    An entry with "parser" (a key of _FK_LOOKUP_PARSERS) first turns the
    source value into the lookup value and the defaults for a new row; e.g.
    "hilucs_href" reads the code '6.3.2' out of a HILUCS URI.

    An entry with "lookup" ({model field: source property}) instead of
    source_property/lookup_field keys the parent on several properties, e.g.
    a soil type on its code and name. Its "defaults_from" ({model field:
    source property}) fills further fields from the feature, also on a row
    that already exists but lacks or differs in them (soil types imported
    before the field was added).

    Returns {model field: parent row}, or None when a required lookup has no
    usable value and the feature should be skipped. `cache` is shared across
    the batch: {model field: {source value(s): parent row}}.
    """
    values = {}
    for fk_conf in mapping.get("__fk_lookup__", []):
        if "lookup" in fk_conf:
            src_val = tuple(props.get(src) for src in fk_conf["lookup"].values())
            defaults = {
                **fk_conf.get("defaults", {}),
                **{f: props.get(src) for f, src in fk_conf.get("defaults_from", {}).items()},
            }
            parsed = (dict(zip(fk_conf["lookup"], src_val)), defaults) if None not in src_val else None
            source = "', '".join(fk_conf["lookup"].values())
        else:
            src_val = props.get(fk_conf["source_property"])
            parsed = None
            if src_val is not None:
                parser = fk_conf.get("parser")
                parsed = (
                    _FK_LOOKUP_PARSERS[parser](src_val) if parser
                    else (src_val, fk_conf.get("defaults", {}))
                )
                if parsed is not None:
                    parsed = ({fk_conf["lookup_field"]: parsed[0]}, parsed[1])
            source = fk_conf["source_property"]
        if parsed is None:
            if fk_conf.get("required", True):
                errors.append(f"Missing '{source}' for FK lookup '{fk_conf['field']}' — skipped.")
                return None
            continue
        field_cache = cache.setdefault(fk_conf["field"], {})
        if src_val not in field_cache:
            lookup, defaults = parsed
            LookupModel = get_model_class(fk_conf["model"])
            row, created = LookupModel.objects.get_or_create(**lookup, defaults=defaults)
            stale = {f: v for f, v in defaults.items()
                     if f in fk_conf.get("defaults_from", {}) and getattr(row, f) != v}
            if stale and not created:
                for f, v in stale.items():
                    setattr(row, f, v)
                row.save()
            field_cache[src_val] = row
        values[fk_conf["field"]] = field_cache[src_val]
    return values


def _gml_multipolygon(elem, gml: str) -> Optional[MultiPolygon]:
    """
    WGS84 MultiPolygon of every gml:Polygon below `elem` (None if there are
    none, or no `elem`), interior rings kept as holes. GML posLists in
    EPSG:4258 are lat lon pairs, swapped here.
    """
    if elem is None:
        return None

    def ring(pos_list):
        coords = [float(c) for c in pos_list.text.split()] if pos_list is not None and pos_list.text else []
        return [(coords[i + 1], coords[i]) for i in range(0, len(coords) - 1, 2)]

    polygons = []
    for polygon in elem.iter(f"{gml}Polygon"):
        exterior = ring(polygon.find(f"{gml}exterior//{gml}posList"))
        if len(exterior) < 4:
            continue
        holes = [r for r in (ring(p) for p in polygon.findall(f"{gml}interior//{gml}posList")) if len(r) >= 4]
        polygons.append(Polygon(exterior, *holes, srid=4326))
    return MultiPolygon(*polygons, srid=4326) if polygons else None


def _import_atom_gml_features(href: str, bbox_polygon: Polygon, Model, mapping: Dict) -> Tuple[int, List[str]]:
    """
    Stream an INSPIRE Planned Land Use GML file over HTTP and import the
    plu:ZoningElement features that intersect bbox_polygon into Model, using
    the FIELD_MAPPINGS pattern fetch_wfs uses.

    Each zoning element becomes one row. Its own properties are its HILUCS
    land use (hilucslanduseHref, the plu:hilucsLandUse xlink:href) and its
    localId; the plan it belongs to (plu:plan -> plu:SpatialPlan gml:id)
    supplies title, plan_type and valid_from. PDOK's file lists every
    SpatialPlan before the zoning elements, so plans inside the bbox are
    cached as they stream past.

    This dataset ships as a single national file with no per-tile split (tens
    of GB), so there is no cheap way to fetch "just the bbox" -- GML has no
    random access, so any client (ogr2ogr included) has to scan the remote
    file sequentially regardless. iterparse does that same sequential scan
    and drops every wfs:member once read, so memory stays bounded to one
    feature (plus the cached plans of the bbox).
    """
    from xml.etree import ElementTree as ET

    plu, base, gml, xlink, xsi = (_PLU_NS[k] for k in ("plu", "base", "gml", "xlink", "xsi"))
    wfs_member = "{http://www.opengis.net/wfs/2.0}member"

    geom_field = mapping.get("__geometry__", "geom")
    spatial_fk_conf = mapping.get("__spatial_fk__")
    parent_index = None
    if spatial_fk_conf:
        ParentModel = get_model_class(spatial_fk_conf["model"])
        parent_index = SpatialParentIndex.for_model(ParentModel)
        if not parent_index and spatial_fk_conf.get("required", True):
            return 0, [
                f"No {spatial_fk_conf['model']} records found — cannot resolve "
                f"'{spatial_fk_conf['field']}' FK. Import the parent records first."
            ]

    def text_of(el):
        if el is None or el.get(f"{xsi}nil") == "true" or not el.text:
            return None
        return el.text.strip()

    def href_of(el):
        return el.get(f"{xlink}href") if el is not None else None

    plans = {}             # SpatialPlan gml:id -> {"title", "plan_type", "valid_from"}, bbox only
    fk_lookup_cache = {}
    created = 0
    errors = []

    with requests.get(href, stream=True, timeout=600) as r:
        r.raise_for_status()
        r.raw.decode_content = True
        root = None
        for event, elem in ET.iterparse(r.raw, events=("start", "end")):
            if root is None:
                root = elem
            if event != "end":
                continue
            if elem.tag == wfs_member:
                root.clear()   # drop the member just read (and any skipped feature types)
                continue
            if elem.tag not in (f"{plu}SpatialPlan", f"{plu}ZoningElement"):
                continue
            local_id = text_of(elem.find(f".//{base}localId"))
            try:
                if elem.tag == f"{plu}SpatialPlan":
                    extent = _gml_multipolygon(elem.find(f"{plu}extent"), gml)
                    if extent is not None and bbox_polygon.intersects(extent):
                        plan_type = href_of(elem.find(f"{plu}planTypeName"))
                        plans[elem.get(f"{gml}id")] = {
                            "title": text_of(elem.find(f"{plu}officialTitle")) or local_id,
                            "plan_type": plan_type.rsplit("/", 1)[-1] if plan_type else None,
                            "valid_from": text_of(elem.find(f"{plu}validFrom")),
                        }
                    continue

                geom = _gml_multipolygon(elem.find(f"{plu}geometry"), gml)
                if geom is None or not bbox_polygon.intersects(geom):
                    continue

                plan_ref = (href_of(elem.find(f"{plu}plan")) or "").lstrip("#")
                props = {
                    **plans.get(plan_ref, {}),
                    "local_id": local_id,
                    "hilucslanduseHref": href_of(elem.find(f"{plu}hilucsLandUse")),
                }

                geom.transform(coordinate_system)
                field_values = {geom_field: geom, "area": geom.area}
                for src_key, model_field in mapping.items():
                    if src_key.startswith("__"):
                        continue
                    if props.get(src_key) is not None:
                        field_values[model_field] = props[src_key]
                field_values.update(mapping.get("__static__", {}))

                fk_values = _resolve_fk_lookups(props, mapping, fk_lookup_cache, errors)
                if fk_values is None:
                    continue
                field_values.update(fk_values)

                if spatial_fk_conf:
                    parent = parent_index.find(geom) if parent_index else None
                    if parent:
                        field_values[spatial_fk_conf["field"]] = parent
                    elif spatial_fk_conf.get("required", True):
                        errors.append(
                            f"No parent {spatial_fk_conf['model']} found for '{local_id or '?'}' — skipped."
                        )
                        continue

                with transaction.atomic():
                    Model.objects.create(**field_values)
                created += 1

            except Exception as e:
                errors.append(f"Feature import failed: {e}")

    return created, errors


def _legend_url_from_capabilities(base_url: str, layer: str) -> Optional[str]:
    """
    Look up a layer's <LegendURL><OnlineResource xlink:href="..."/> from the
    WMS GetCapabilities document — the standards-correct way to discover a
    legend, since a server can (and PDOK's LGN service does) publish a
    static legend image per layer without supporting the dynamic
    GetLegendGraphic request at all.
    """
    from xml.etree import ElementTree as ET

    try:
        resp = requests.get(
            base_url,
            params={"service": "WMS", "version": "1.3.0", "request": "GetCapabilities"},
            timeout=15,
        )
        resp.raise_for_status()
        root = ET.fromstring(resp.content)
    except Exception as e:
        logger.warning(f"Could not fetch/parse GetCapabilities for legend lookup ({base_url}): {e}")
        say("WARNING", f"Could not fetch/parse GetCapabilities for legend lookup ({base_url}): {e}")
        return None

    def local(tag: str) -> str:
        return tag.rsplit('}', 1)[-1]

    for layer_el in root.iter():
        if local(layer_el.tag) != "Layer":
            continue
        name_el = next((c for c in layer_el if local(c.tag) == "Name"), None)
        if name_el is None or name_el.text != layer:
            continue
        for legend_el in layer_el.iter():
            if local(legend_el.tag) != "LegendURL":
                continue
            for res_el in legend_el:
                if local(res_el.tag) != "OnlineResource":
                    continue
                href = next((v for k, v in res_el.attrib.items() if local(k) == "href"), None)
                if href:
                    return href
    return None


def default_wms_legend_url(base_url: str, layer: str) -> Optional[str]:
    """
    Resolve a legend image URL for a WMS layer, used as a fallback when a
    catalog entry doesn't specify its own `legend_url`. Tries the server's
    own advertised <LegendURL> from GetCapabilities first (correct and free
    of guesswork), then falls back to constructing a GetLegendGraphic
    request for servers that support the operation but don't advertise a
    static legend.

    A server that supports neither returns a WMS ServiceExceptionReport
    (XML) with a 200 status rather than a clean error, which would
    otherwise get stored and rendered as a broken image in the map legend —
    so the GetLegendGraphic fallback is actually fetched and only returned
    if the response is really an image.
    """
    legend_url = _legend_url_from_capabilities(base_url, layer)
    if legend_url:
        return legend_url

    # SLD_VERSION isn't part of the WMS spec's required params, but PDOK's
    # MapServer-backed services (e.g. AHN) reject GetLegendGraphic with
    # MissingParameterValue without it.
    url = f"{base_url}?{urlencode({'service': 'WMS', 'version': '1.3.0', 'request': 'GetLegendGraphic', 'format': 'image/png', 'layer': layer, 'SLD_VERSION': '1.1.0'})}"
    try:
        resp = requests.get(url, timeout=10)
        if resp.ok and resp.headers.get("content-type", "").startswith("image/"):
            return url
    except requests.RequestException as e:
        logger.warning(f"GetLegendGraphic check failed for layer={layer}: {e}")
        say("WARNING", f"GetLegendGraphic check failed for layer={layer}: {e}")
    return None


def register_wms_layer(dataset: Dict) -> ImportResult:
    """
    Create or update the target WMS model's row for a catalog entry. The map
    only shows a WMS layer if such a row exists (mainMap/views.py::
    available_layers lists WMS_REGISTRY models via .objects.all()).

    The row is named after `wms_name` if the entry gives one (it is the
    tile proxy's URL segment, so renaming an existing row breaks saved
    links), otherwise after the catalog key. `wms_options` sets extra model
    fields such as weather.WMSLayer's has_time_dimension or api_key_setting;
    options the target model lacks are ignored. An entry that sets
    `legend_url` (even to "") skips the legend lookup, which is needed for
    servers that answer GetCapabilities only with an API key.
    """
    layer = dataset.get("layer", "unknown")
    url = dataset["url"]

    try:
        Model = get_model_class(dataset["target_model"])
    except ValueError as e:
        return ImportResult("error", str(e))

    if "legend_url" in dataset:
        legend_url = dataset["legend_url"] or ""
    else:
        legend_url = default_wms_legend_url(url, layer)
    defaults = {
        "display_name": dataset.get("name", layer),
        "url": url,
        "layers_param": layer,
        "legend_url": legend_url,
        "is_active": True,
    }
    field_names = {f.name for f in Model._meta.get_fields()}
    defaults.update({k: v for k, v in dataset.get("wms_options", {}).items() if k in field_names})

    obj, created = Model.objects.update_or_create(
        name=dataset.get("wms_name", dataset["key"]),
        defaults=defaults,
    )
    say("wms", f"{'Registered' if created else 'Updated'} WMS layer '{obj.name}' ({layer}) on {url}; "
               f"legend: {'yes' if legend_url else 'none'}. The map shows it after a reload")

    return ImportResult(
        "success",
        f"WMS layer {'registered' if created else 'updated'}: {layer}.",
        1,
        0,
    )


def load_raster_into_target_model(
    filepath: str,
    dataset: Dict,
    bbox: Optional[list] = None,
    date_to: Optional[str] = None,
    acquisition_date: Optional[datetime] = None,
) -> Tuple[bool, str]:
    """
    Load a downloaded raster file into its catalog entry's target_model.

    The WCS/openEO fetchers previously stopped once the .tif landed on disk,
    which meant no model row (and therefore no post_save signal) was ever
    created — core/signals.py's auto_export_cog only fires on save(), so the
    raster never became a COG and TiTiler had nothing to serve. This mirrors
    importer/views.py::_raster_import (the file-upload path, which already
    works) so external imports go through the same save() -> signal -> COG
    pipeline, generalized to resolve Province/year metadata from bbox/date
    when the target model requires them (e.g. physicalEnv.LandCoverRaster).
    """
    from django.contrib.gis.gdal import GDALRaster
    from core.rasterOperations import get_raster_field_name, export_geotiff_to_cog
    import rasterio
    from rasterio.warp import calculate_default_transform, reproject, Resampling
    import tempfile
    import shutil

    model_path = dataset["target_model"]
    try:
        Model = get_model_class(model_path)
        field_name = get_raster_field_name(Model)
    except (ValueError, LookupError) as e:
        return False, f"Downloaded, but cannot load into {model_path}: {e}"

    # Models flagged SKIP_RASTER_DB_STORAGE (physicalEnv.DigitalElevationModel/
    # DigitalSurfaceModel) never get their raster written into Postgres at
    # all — nothing queries it with server-side PostGIS raster SQL, so a
    # RasterField blob there is a large, purely redundant write. It's also
    # the actual failure mode for city-scale imports: a multi-hundred-MB
    # mosaic sent as a single query parameter can crash the Postgres backend
    # outright ("server closed the connection unexpectedly") rather than
    # erroring cleanly. Skip straight to a COG built from the source file.
    skip_db_storage = getattr(Model, "SKIP_RASTER_DB_STORAGE", False)

    model_srid = Model._meta.get_field(field_name).srid

    temp_reprojected = None
    writable_file = None
    gdal_raster = None
    try:
        model_field_names = {f.name for f in Model._meta.get_fields()}
        field_values = {}
        lookup_keys = []

        if not skip_db_storage:
            with rasterio.open(filepath) as src:
                src_epsg = src.crs.to_epsg() if src.crs else None
                say("raster", f"Loading {os.path.basename(filepath)} into {model_path}: "
                              f"{src.width} x {src.height} px, {src.count} band(s), EPSG:{src_epsg or '?'}")

            raster_to_load = filepath
            if src_epsg and src_epsg != model_srid:
                # Class labels must not be blended into classes that don't exist.
                resampling = Resampling.nearest if dataset.get("categorical") else Resampling.bilinear
                say("raster", f"Reprojecting EPSG:{src_epsg} -> EPSG:{model_srid} ({resampling.name}) ...")
                fd, temp_reprojected = tempfile.mkstemp(suffix=".tif")
                os.close(fd)
                with rasterio.open(filepath) as src:
                    dst_crs = f"EPSG:{model_srid}"
                    transform, width, height = calculate_default_transform(
                        src.crs, dst_crs, src.width, src.height, *src.bounds
                    )
                    kwargs = src.meta.copy()
                    kwargs.update({"crs": dst_crs, "transform": transform, "width": width, "height": height})
                    with rasterio.open(temp_reprojected, "w", **kwargs) as dst:
                        for i in range(1, src.count + 1):
                            reproject(
                                source=rasterio.band(src, i),
                                destination=rasterio.band(dst, i),
                                src_transform=src.transform,
                                src_crs=src.crs,
                                dst_transform=transform,
                                dst_crs=dst_crs,
                                resampling=resampling,
                            )
                raster_to_load = temp_reprojected

            # GDALRaster in write mode needs its own file handle, separate from
            # whatever we just read with rasterio above.
            fd, writable_file = tempfile.mkstemp(suffix=".tif")
            os.close(fd)
            shutil.copy2(raster_to_load, writable_file)
            gdal_raster = GDALRaster(writable_file, write=True)
            field_values[field_name] = gdal_raster

        if "city" in model_field_names and bbox:
            from administrative.models import City

            centroid = Point((bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2, srid=4326)
            centroid.transform(coordinate_system)
            city = City.objects.filter(geom__intersects=centroid).first()
            if city:
                field_values["city"] = city
                lookup_keys.append("city")
                say("raster", f"The area's centre lies in {city}: the raster is stored for that city")

        if "year" in model_field_names:
            year_str = (date_to or "")[:4]
            field_values["year"] = int(year_str) if year_str.isdigit() else datetime.now().year
            lookup_keys.append("year")

        # Carry the catalog entry's satellite/process metadata onto the model
        # row so LandCoverRaster/SatelliteImagery/DigitalElevationModel/
        # DigitalSurfaceModel records reflect what actually produced them,
        # instead of only holding a bare raster + cog_path.
        # Satellite/land-cover models call it `date`, the urban_heat rasters `date_time`.
        date_field = next((f for f in ("date", "date_time") if f in model_field_names), None)
        if date_field and acquisition_date:
            # `acquisition_date` is a real timestamp looked up from the
            # actual satellite catalog (Copernicus Data Space's OData API
            # for Sentinel-2 — see Sentinel2Importer._lookup_acquisition_date
            # — or the source ImageCollection's own system:time_start for
            # GEE, inline in GEEImporter.export_raster), not the requested
            # search window or the import time. openEO/GEE composites carry
            # no acquisition timestamp in the downloaded file itself
            # (confirmed empty GDAL tags on a real openEO TrueColor
            # download), so previously this fell back to date_to or
            # datetime.now() — both are guesses, not real satellite data, so
            # the field is left unset when no real date could be found
            # rather than stamping it with an invented one.
            field_values[date_field] = acquisition_date
        if "source" in model_field_names:
            source_labels = {"pdok": "PDOK", "sentinel2": "Sentinel-2 / Copernicus", "gee": "Google Earth Engine", "knmi": "KNMI Data Platform", "bodemdata": "BIS Nederland (WUR)"}
            field_values["source"] = source_labels.get(dataset.get("source"), dataset.get("source"))
        if "measurement_method" in model_field_names and dataset.get("measurement_method"):
            field_values["measurement_method"] = dataset["measurement_method"]
        if "satellite_type" in model_field_names and dataset.get("satellite_type"):
            field_values["satellite_type"] = dataset["satellite_type"]
        if "index" in model_field_names:
            # index_override lets a catalog entry point at a specific
            # mainMap/styles/rasterStyles.py INDEX_STYLES key when its GEE band name
            # (e.g. HRSL's "b1") is too generic/meaningless to match one on
            # its own -- see gee_population_density.
            index_value = (
                dataset.get("index_override")
                or dataset.get("openeo_process")
                or dataset.get("layer")
                or dataset.get("band")
                or dataset.get("name")
            )
            if index_value:
                field_values["index"] = index_value
        if "resolution" in model_field_names and dataset.get("resolution_m") is not None:
            field_values["resolution"] = dataset["resolution_m"]
        # Models holding several statistics of one source (physicalEnv.
        # GroundwaterDepth: GHG, GLG, GVG) keep one row per statistic, not
        # one per city and year that the next statistic would overwrite.
        if "statistic" in model_field_names and dataset.get("statistic"):
            field_values["statistic"] = dataset["statistic"]
            lookup_keys.append("statistic")

        if lookup_keys:
            lookup = {k: field_values[k] for k in lookup_keys}
            defaults = {k: v for k, v in field_values.items() if k not in lookup_keys}
            obj, created = Model.objects.update_or_create(**lookup, defaults=defaults)
        else:
            obj = Model.objects.create(**field_values)
            created = True

        say("raster", f"{'Created' if created else 'Updated'} {model_path} id={obj.id}"
                      f"{f' (matched on {lookup_keys})' if lookup_keys else ''}")
        if skip_db_storage:
            # The post_save signal (core/signals.py::auto_export_cog) is a
            # no-op for these models — cog_path is produced directly from
            # the source file here instead of read back out of Postgres.
            say("raster", "Building the map image (COG) straight from the downloaded file ...")
            export_geotiff_to_cog(filepath, obj)

        message = f"Loaded into {model_path} ({'created' if created else 'updated'} id={obj.id})."
        if model_path == "physicalEnv.DigitalSurfaceModel":
            message += _heights_after_dsm(obj)
        return True, message

    except Exception as e:
        logger.exception(f"Failed to load raster '{filepath}' into {model_path}")
        say("ERROR", f"Failed to load raster '{filepath}' into {model_path} (traceback above)")
        return False, f"Downloaded, but failed to load into {model_path}: {e}"

    finally:
        if gdal_raster is not None:
            del gdal_raster
        for tmp in (temp_reprojected, writable_file):
            if tmp and os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except Exception as e:
                    logger.warning(f"Could not delete temp file {tmp}: {e}")
                    say("WARNING", f"Could not delete temp file {tmp}: {e}")


class GEEAuthManager:
    """Manages Google Earth Engine authentication."""

    _initialized = False
    _project_id = None

    @classmethod
    def initialize(cls, project_id: str) -> Tuple[bool, str]:
        """
        Initialize GEE for the given Cloud project.

        `ee.Authenticate()` is a one-time-per-machine interactive step: it
        opens a browser for Google sign-in and caches the resulting OAuth
        token under the OS user profile, so subsequent calls here return
        without prompting again.
        """
        try:
            import ee

            if not project_id:
                return False, "GEE_PROJECT_ID is not set on the server. Add it to .env."

            ee.Authenticate()
            ee.Initialize(project=project_id)

            # Test connection
            ee.Number(1).getInfo()

            cls._initialized = True
            cls._project_id = project_id

            return True, f"Successfully authenticated against GEE project {project_id}"

        except ImportError:
            return False, "Google Earth Engine library not installed. Run: pip install earthengine-api"
        except Exception as e:
            cls._initialized = False
            return False, f"GEE authentication failed: {str(e)}"

    @classmethod
    def is_initialized(cls) -> bool:
        return cls._initialized

    @classmethod
    def get_project_id(cls) -> Optional[str]:
        return cls._project_id

    @classmethod
    def reset(cls):
        cls._initialized = False
        cls._project_id = None


class _ImportBlocked(Exception):
    """
    Raised by _import_geojson_features when the whole import can't proceed at
    all (e.g. a required __spatial_fk__ parent model has zero rows) -- as
    opposed to a per-feature error, which is just collected and skipped.
    """
    pass


def _scalar(value):
    """True for values that can be compared against __nodata__ / looked up in __value_maps__."""
    return isinstance(value, (int, float, str)) and not isinstance(value, bool)


def _prepare_features(features: List[Dict], mapping: Dict) -> List[Dict]:
    """
    Normalise raw feature properties before mapping (each step only when the
    mapping asks for it):
      @id               synthesized property = the GeoJSON feature id (a stable
                        upsert key for layers without an id attribute)
      __nodata__        values that mean "no data" (RIVM's -99997) become None
      __value_maps__    {prop: {source value: stored value}}
      __value_scales__  {prop: factor}, e.g. a fraction stored as a percent
      __split__         {"property", "sep", "zfill"}: one feature per listed
                        value, e.g. a building block's comma-separated BAG ids
    """
    nodata = set(mapping.get("__nodata__", []))
    value_maps = mapping.get("__value_maps__", {})
    scales = mapping.get("__value_scales__", {})
    split = mapping.get("__split__")

    prepared = []
    for feat in features:
        props = dict(feat.get("properties") or {})
        if feat.get("id") is not None:
            props.setdefault("@id", feat["id"])
        if nodata:
            for key, value in props.items():
                if _scalar(value) and value in nodata:
                    props[key] = None
        for key, table in value_maps.items():
            if _scalar(props.get(key)) and props[key] in table:
                props[key] = table[props[key]]
        for key, factor in scales.items():
            if isinstance(props.get(key), (int, float)) and not isinstance(props[key], bool):
                props[key] = props[key] * factor

        if split and props.get(split["property"]) is not None:
            values = [v.strip() for v in str(props[split["property"]]).split(split.get("sep", ",")) if v.strip()]
            for value in values:
                if split.get("zfill"):
                    value = value.zfill(split["zfill"])
                prepared.append({**feat, "properties": {**props, split["property"]: value}})
        else:
            prepared.append({**feat, "properties": props})
    return prepared


def _keep_existing(features: List[Dict], mapping: Dict, notes: List[str]) -> List[Dict]:
    """
    __require_existing__ {"property", "model", "field" (default pk)}: drop the
    features whose key is not stored in `model`. Keeps FK targets valid
    (constraints are deferred, so a dangling FK would only fail at COMMIT)
    and makes __enrich__ imports update-only. One query per 10 000 keys.
    """
    conf = mapping.get("__require_existing__")
    if not conf:
        return features
    Target = get_model_class(conf["model"])
    field = Target._meta.get_field(conf["field"]) if conf.get("field") else Target._meta.pk
    prop = conf["property"]

    def normalise(value):
        try:
            return field.to_python(value)
        except Exception:
            return None

    wanted = {normalise(f["properties"].get(prop)) for f in features} - {None}
    wanted = list(wanted)
    known = set()
    for start in range(0, len(wanted), 10_000):
        chunk = wanted[start:start + 10_000]
        known.update(Target.objects.filter(**{f"{field.name}__in": chunk}).values_list(field.name, flat=True))

    kept = [f for f in features if normalise(f["properties"].get(prop)) in known]
    skipped = len(features) - len(kept)
    if skipped:
        notes.append(f"skipped {skipped} feature(s) whose {prop} is not in {conf['model']}")
    return kept


def _enrich_rows(features: List[Dict], Model, mapping: Dict, unique_prop: str, unique_field: str,
                 errors: List[str]) -> int:
    """
    __enrich__: write the mapped attributes onto existing rows of Model,
    matched by __unique__ -> __unique_field__. Never creates a row and never
    writes the geometry: the source polygon (e.g. a KEA building block) must
    not replace the stored one. Rows are written with update(), which fires
    no signals, so the map cache of every registry model on this table (the
    Energy proxy of Building too) is bumped here. Returns the update count.
    """
    from core.cache import bump_layer_version
    from core.utils import VECTOR_REGISTRY

    has_last_updated = any(f.name == "last_updated" for f in Model._meta.concrete_fields)
    updated = 0
    with transaction.atomic():
        for feat in features:
            props = feat["properties"]
            values = {model_field: props[prop] for prop, model_field in mapping.items()
                      if not prop.startswith("__") and model_field != unique_field
                      and props.get(prop) is not None}
            values.update(mapping.get("__static__", {}))
            if not values:
                continue
            if has_last_updated:
                values["last_updated"] = timezone.now()
            try:
                with transaction.atomic():
                    updated += Model.objects.filter(**{unique_field: props[unique_prop]}).update(**values)
            except Exception as e:
                errors.append(f"{props.get(unique_prop)}: {e}")
                if len(errors) > 10:
                    break
    if updated:
        table = Model._meta.db_table
        bump_layer_version(*[m for m in VECTOR_REGISTRY.values() if m._meta.db_table == table] or [Model])
    return updated


def _import_geojson_features(features: List[Dict], dataset: Dict, Model, mapping: Dict,
                             notes: Optional[List[str]] = None) -> Tuple[int, int, List[str]]:
    """
    Shared per-feature import engine for any source that hands back GeoJSON
    Feature dicts (WFS's outputFormat=application/json and OGC API Features'
    default JSON both do) -- used by PDOKImporter.fetch_wfs and
    PDOKImporter.fetch_ogc_features so the FIELD_MAPPINGS machinery
    (__geometry__, __unique__, __static__, __fk_lookup__, __spatial_fk__,
    __percentage_of_parent__, __year_from_date__, __name_template__) only
    has one implementation to keep in sync across protocols.

    Also: @id, __nodata__, __value_maps__, __value_scales__, __split__
    (_prepare_features), __require_existing__ (_keep_existing) and
    __enrich__ (_enrich_rows). Lines for the result message (e.g. skipped
    features) are appended to `notes` when given.

    Returns (created_count, updated_count, errors).
    """
    notes = notes if notes is not None else []
    geom_field = mapping.get("__geometry__", "geom")
    unique_wfs_prop = mapping.get("__unique__")
    unique_model_field = mapping.get("__unique_field__")
    features = _prepare_features(features, mapping)

    # PDOK/GeoServer WFS layers (bag:pand in particular) can return the same
    # feature — same identificatie — more than once in a single GetFeature
    # response (e.g. a pand that straddles an internal tile boundary). Since
    # __unique_field__ is often the model's actual primary key (see
    # pdok_buildings), two rows for the same identificatie both attempting an
    # INSERT with the same pk trips "duplicate key value violates unique
    # constraint", even against an empty table. Deduplicate up front, keeping
    # the first occurrence, so each unique id is only ever create()'d once.
    if unique_wfs_prop:
        seen_keys = set()
        deduped = []
        duplicate_count = 0
        for feat in features:
            key = feat.get("properties", {}).get(unique_wfs_prop)
            if key is not None and key in seen_keys:
                duplicate_count += 1
                continue
            if key is not None:
                seen_keys.add(key)
            deduped.append(feat)
        if duplicate_count:
            logger.warning(
                f"[{dataset['key']}] dropped {duplicate_count} duplicate feature(s) "
                f"sharing an existing '{unique_wfs_prop}' value before import."
            )
            say("WARNING", f"Dropped {duplicate_count} duplicate feature(s) sharing a '{unique_wfs_prop}' value")
        features = deduped

    errors = []
    features = _keep_existing(features, mapping, notes)
    target = Model._meta.label
    if mapping.get("__enrich__"):
        if not (unique_wfs_prop and unique_model_field):
            raise _ImportBlocked(f"[{dataset['key']}] __enrich__ needs __unique__ and __unique_field__")
        say("write", f"Enriching existing {target} rows from {len(features)} feature(s) (update only) ...")
        updated = _enrich_rows(features, Model, mapping, unique_wfs_prop, unique_model_field, errors)
        say("write", f"{target}: {updated} row(s) enriched, {len(errors)} error(s)")
        return 0, updated, errors

    fk_lookup_cache = {}  # {model_field: {source_value: model_instance}}, shared across all features in this batch

    # Pre-load parent geometries for spatial FK resolution (once per batch),
    # prepared and loaded with only the columns the lookup reads.
    spatial_fk_conf = mapping.get("__spatial_fk__")
    pct_conf = mapping.get("__percentage_of_parent__")
    parent_index = None
    if spatial_fk_conf:
        ParentModel = get_model_class(spatial_fk_conf["model"])
        extra = (
            [pct_conf["parent_area_attr"]]
            if pct_conf and pct_conf["parent_field"] == spatial_fk_conf["field"] else []
        )
        parent_index = SpatialParentIndex.for_model(ParentModel, extra)
        say("write", f"Each feature gets its parent {spatial_fk_conf['model']} from its location")
        if not parent_index and spatial_fk_conf.get("required", True):
            raise _ImportBlocked(
                f"No {spatial_fk_conf['model']} records found — cannot resolve '{spatial_fk_conf['field']}' FK. "
                f"Import the parent records first."
            )

    # Models without save() logic of their own are written in batches with
    # bulk_create; everything else keeps the per-row path below.
    writer = BulkWriter.for_model(
        Model, unique_model_field if unique_wfs_prop and unique_model_field else None
    )
    how = "in batches (bulk_create)" if writer is not None else "row by row (save() + signals)"
    key = f", matched on {unique_model_field}" if unique_wfs_prop and unique_model_field else ""
    say("write", f"Writing {len(features)} feature(s) into {target} {how}{key} ...")
    started = time.perf_counter()

    with deferred_cascades():
        created_count, updated_count = _import_feature_rows(
            features, dataset, Model, mapping, geom_field, unique_wfs_prop, unique_model_field,
            spatial_fk_conf, pct_conf, parent_index, fk_lookup_cache, writer, errors,
        )
        if writer is not None:
            bulk_created, bulk_updated, bulk_errors = writer.finish()
            created_count += bulk_created
            updated_count += bulk_updated
            errors.extend(bulk_errors)
        if target == "builtup.Building" and unique_wfs_prop:
            # inside the deferral: the canyon refresh at its end reads the new heights
            _fill_building_heights(features, unique_wfs_prop, notes)
        # Leaving deferred_cascades() runs the postponed population/land-cover/water refresh
        say("write", f"{target}: {created_count} created, {updated_count} updated, {len(errors)} error(s) "
                     f"in {time.perf_counter() - started:.1f} s; refreshing dependent values ...")

    return created_count, updated_count, errors


def _heights_after_dsm(dsm):
    """
    After a DSM import: measure the stored buildings under it that have no
    height yet (imported before the DSM). Returns a sentence for the result
    message ("" when there was nothing to fill).
    """
    from physicalEnv.calculations.building_heights import fill_under_dsm

    say("raster", "Measuring heights of stored buildings without one under this DSM ...")
    try:
        with deferred_cascades():   # one canyon refresh for all of them
            filled = fill_under_dsm(dsm)
    except Exception:
        # never fail the DSM import over a derived attribute
        logger.exception("Building heights after the DSM import failed")
        return " Measuring building heights from it failed (see the server log)."
    say("raster", f"Building heights: {filled} building(s) measured from the new DSM")
    return f" {filled} building height(s) measured from it." if filled else ""


def _fill_building_heights(features, unique_wfs_prop, notes):
    """
    Measure height_m of the imported buildings that have none from the DSM
    (physicalEnv/calculations/building_heights.py). BAG has no heights; without a DSM the
    buildings keep none and a note asks to import the DSM first.
    """
    from builtup.models import Building
    from core.cache import bump_layer_version
    from physicalEnv.calculations.building_heights import fill_from_dsm
    from physicalEnv.models import DigitalSurfaceModel
    from physicalEnv.signals import forget_deferred_building_heights

    ids = []
    for feat in features:
        try:
            ids.append(int(feat.get("properties", {}).get(unique_wfs_prop)))
        except (TypeError, ValueError):
            continue
    if not ids:
        return
    # measured here, with a note for the result; the deferral need not measure them again
    forget_deferred_building_heights(ids)
    if not DigitalSurfaceModel.objects.exists():
        notes.append("no Digital Surface Model stored, so buildings were imported without heights. "
                     "importing the DSM (AHN4) will measure them")
        say("WARNING", "Building heights: no DSM stored, buildings keep no height")
        return
    say("write", f"Measuring heights of up to {len(ids)} building(s) from the DSM ...")
    try:
        filled = fill_from_dsm(Building.objects.filter(pk__in=ids))
    except Exception:
        # never fail an import over a derived attribute
        logger.exception("Building heights from the DSM failed; the imported buildings keep no height")
        notes.append("measuring building heights from the DSM failed (see the server log)")
        return
    if filled:
        bump_layer_version(Building)
    say("write", f"Building heights: {filled} building(s) measured from the DSM")
    notes.append(f"{filled} building height(s) measured from the DSM")


def _import_feature_rows(features, dataset, Model, mapping, geom_field, unique_wfs_prop, unique_model_field,
                         spatial_fk_conf, pct_conf, parent_index, fk_lookup_cache, writer, errors):
    """
    The per-feature half of _import_geojson_features: build each feature's
    field values and either hand them to the bulk `writer` or save them row
    by row. Returns the (created, updated) counts of the row path; the
    writer keeps its own.
    """
    created_count = 0
    updated_count = 0

    for feat in features:
        try:
            # The row path isolates each feature in its own transaction; the
            # bulk path writes nothing here, so it skips that per-row BEGIN/COMMIT.
            with (nullcontext() if writer is not None else transaction.atomic()):
                props = feat.get("properties", {})
                geom_json = feat.get("geometry")

                if not geom_json:
                    continue

                # Parse geometry
                geom = GEOSGeometry(json.dumps(geom_json))

                # GeoJSON parsing always sets srid=4326 by convention, but
                # PDOK returns coordinates in the requested srsName CRS
                # (EPSG:28992 by default). Declare the true source CRS, then
                # reproject to the storage CRS (settings.COORDINATE_SYSTEM) so
                # every stored geometry, its centroid and its area agree
                # whatever srsName the catalog entry requests.
                source_srs = dataset.get("params", {}).get("srsName", "EPSG:28992")
                source_epsg = int(source_srs.split(":")[-1])
                geom = to_storage_srid(geom, source_epsg)

                # Convert to the Multi* type the model expects. The Multi*
                # constructors drop the SRID, so pass it explicitly.
                model_geom_field = Model._meta.get_field(geom_field)
                if hasattr(model_geom_field, 'geom_type'):
                    if model_geom_field.geom_type == 'MULTIPOLYGON' and geom.geom_type == 'Polygon':
                        geom = MultiPolygon(geom, srid=geom.srid)
                    elif model_geom_field.geom_type == 'MULTILINESTRING' and geom.geom_type == 'LineString':
                        from django.contrib.gis.geos import MultiLineString
                        geom = MultiLineString(geom, srid=geom.srid)
                    elif model_geom_field.geom_type == 'MULTIPOINT' and geom.geom_type == 'Point':
                        from django.contrib.gis.geos import MultiPoint
                        geom = MultiPoint(geom, srid=geom.srid)

                # Build field values from mapping
                field_values = {geom_field: geom}

                for wfs_prop, model_field in mapping.items():
                    if wfs_prop.startswith("__"):
                        continue  # Skip special keys
                    if wfs_prop in props and props[wfs_prop] is not None:
                        field_values[model_field] = props[wfs_prop]

                # A bare year (CBS wijkenbuurten's "jaar": 2025) mapped onto a
                # DateField would otherwise reach Django as an int and blow up
                # in date.fromisoformat() -- store it as 1 January of that year.
                for model_field, value in list(field_values.items()):
                    if (
                        isinstance(value, int)
                        and not isinstance(value, bool)
                        and 1000 <= value <= 9999
                        and Model._meta.get_field(model_field).get_internal_type() == "DateField"
                    ):
                        field_values[model_field] = date(value, 1, 1)

                # __year_from_date__: some source properties are a full ISO
                # timestamp (e.g. "2015-12-31T23:00:00Z") where the model
                # field is a plain year IntegerField -- pull just the year
                # rather than failing the int() coercion on the full string.
                year_from_date_prop = mapping.get("__year_from_date__")
                if year_from_date_prop and props.get(year_from_date_prop):
                    try:
                        field_values["year"] = int(str(props[year_from_date_prop])[:4])
                    except (TypeError, ValueError):
                        pass

                # __name_template__: some sources have no usable name/title
                # property at all (e.g. BGT's begroeidterreindeel/
                # functioneelgebied) -- build one from a str.format()
                # template against the raw properties instead.
                name_template = mapping.get("__name_template__")
                if name_template:
                    try:
                        field_values["name"] = name_template.format(**props)
                    except (KeyError, IndexError):
                        pass

                # __static__ fields aren't sourced from source properties at
                # all (e.g. every feature in the natura2000 dataset is by
                # definition a Natura 2000 area) -- always applied last so
                # they win over anything a source property might otherwise map.
                field_values.update(mapping.get("__static__", {}))

                # __fk_lookup__: classification FKs, see _resolve_fk_lookups
                fk_values = _resolve_fk_lookups(props, mapping, fk_lookup_cache, errors)
                if fk_values is None:
                    continue
                field_values.update(fk_values)

                # Resolve spatial FK: the parent whose geometry contains a point of this feature
                if spatial_fk_conf and parent_index:
                    parent = parent_index.find(geom)
                    if parent:
                        field_values[spatial_fk_conf["field"]] = parent
                    elif spatial_fk_conf.get("required", True):
                        errors.append(
                            f"No parent {spatial_fk_conf['model']} found for feature "
                            f"'{props.get(unique_wfs_prop, '?')}' — skipped."
                        )
                        continue

                # __percentage_of_parent__: express this feature's geometry
                # area as a percentage of an already-resolved parent's own
                # area field (e.g. LandCoverVector.percentage = this
                # polygon's share of its City's area_km2). Requires the
                # parent FK to already be in field_values, so this runs
                # after spatial FK resolution above.
                if pct_conf and pct_conf["parent_field"] in field_values:
                    parent_obj = field_values[pct_conf["parent_field"]]
                    parent_area_km2 = getattr(parent_obj, pct_conf["parent_area_attr"], None)
                    if parent_area_km2:
                        # geom is in EPSG:28992 (meters) by this point -> area is m^2
                        field_values["percentage"] = round(
                            (geom.area / (parent_area_km2 * 1_000_000)) * 100, 6
                        )

                if writer is not None:
                    if unique_wfs_prop and unique_model_field and unique_wfs_prop in props:
                        # The lookup value, as update_or_create would have set it
                        field_values[unique_model_field] = props[unique_wfs_prop]
                    writer.add(field_values)

                # Use update_or_create if unique field is defined
                elif unique_wfs_prop and unique_model_field and unique_wfs_prop in props:
                    lookup = {unique_model_field: props[unique_wfs_prop]}
                    defaults = {k: v for k, v in field_values.items() if k != unique_model_field}

                    try:
                        with transaction.atomic():
                            obj, was_created = Model.objects.update_or_create(
                                **lookup,
                                defaults=defaults
                            )
                    except IntegrityError:
                        existing = Model.objects.filter(**lookup).first()
                        if existing is None:
                            raise
                        for field_name, value in defaults.items():
                            setattr(existing, field_name, value)
                        existing.save()
                        obj = existing
                        was_created = False

                    if was_created:
                        created_count += 1
                    else:
                        updated_count += 1
                else:
                    # Just create new records
                    Model.objects.create(**field_values)
                    created_count += 1

        except Exception as e:
            errors.append(str(e))
            if len(errors) > 10:
                break  # Stop after too many errors

    return created_count, updated_count


class PDOKImporter:
    """Import handler for PDOK datasets - imports directly to Django models."""

    @staticmethod
    def fetch_wfs(dataset: Dict, bbox: Optional[list] = None, max_features: int = 1000000) -> ImportResult:
        """
        Fetch vector data from PDOK WFS service and import directly to Django model.
        
        Args:
            dataset: Catalog entry dict
            bbox: [xmin, ymin, xmax, ymax] in EPSG:28992
            max_features: Maximum features to fetch
        """
        try:
            url = dataset["url"]
            layer = dataset["layer"]
            dataset_key = dataset["key"]
            model_path = dataset["target_model"]
            
            # Get field mapping for this dataset
            mapping = FIELD_MAPPINGS.get(dataset_key)
            if not mapping:
                return ImportResult("error", f"No field mapping defined for {dataset_key}")
            
            # Get model class
            try:
                Model = get_model_class(model_path)
            except ValueError as e:
                return ImportResult("error", str(e))
            
            # Build WFS request parameters
            params = {
                "service": "WFS",
                "version": "2.0.0",
                "request": "GetFeature",
                "typeName": layer,
                "outputFormat": "application/json",
                "srsName": dataset["params"].get("srsName", "EPSG:28992"),
            }

            # Add bbox filter if provided (bbox arrives in WGS84 from frontend)
            if bbox:
                target_srs = dataset["params"].get("srsName", "EPSG:28992")
                target_epsg = int(target_srs.split(":")[-1])
                if target_epsg != 4326:
                    tx = Transformer.from_crs("EPSG:4326", f"EPSG:{target_epsg}", always_xy=True)
                    x1, y1 = tx.transform(bbox[0], bbox[1])
                    x2, y2 = tx.transform(bbox[2], bbox[3])
                    bbox = [x1, y1, x2, y2]
                params["bbox"] = f"{bbox[0]},{bbox[1]},{bbox[2]},{bbox[3]},urn:ogc:def:crs:EPSG::{target_epsg}"

            # Add CQL filter if specified
            if "cql_filter" in dataset.get("params", {}):
                params["cql_filter"] = dataset["params"]["cql_filter"]

            # PDOK's GeoServer instances silently cap a single GetFeature response
            # at 1000 features regardless of the requested count, so anything past
            # that would otherwise be dropped with no error. Page through the full
            # result set with startIndex, stopping once a page comes back short
            # (the reliable "last page" signal — numberMatched/numberReturned
            # aren't consistently present across PDOK layers).
            page_size = min(max_features, 1000)
            all_features = []
            start_index = 0
            max_pages = 100  # safety cap against a server that ignores startIndex
            logger.info(f"Fetching WFS: {url} layer={layer}")
            say("wfs", f"Fetching WFS: {url} layer={layer}")
            for page in range(max_pages):
                params["count"] = page_size
                params["startIndex"] = start_index
                response = requests.get(url, params=params, timeout=120)
                response.raise_for_status()
                geojson = response.json()
                features = geojson.get("features", [])
                all_features.extend(features)

                if len(features) < page_size or len(all_features) >= max_features:
                    break
                start_index += len(features)
            else:
                logger.warning(f"[{dataset_key}] hit the {max_pages}-page safety cap while paginating")
                say("WARNING", f"[{dataset_key}] hit the {max_pages}-page safety cap while paginating")

            all_features = all_features[:max_features]
            logger.info(f"Fetched {len(all_features)} feature(s) from {layer} across {page + 1} page(s)")
            say("wfs", f"Fetched {len(all_features)} feature(s) from {layer} across {page + 1} page(s)")
            features = all_features

            if not features:
                return ImportResult("success", "No features found in the specified area.", 0)

            notes = []
            try:
                created_count, updated_count, errors = _import_geojson_features(features, dataset, Model, mapping, notes)
            except _ImportBlocked as e:
                return ImportResult("error", str(e))

            # Build result message
            msg_parts = []
            if created_count:
                msg_parts.append(f"created {created_count}")
            if updated_count:
                msg_parts.append(f"updated {updated_count}")
            msg_parts.extend(notes)

            msg = f"Imported {len(features)} features from {layer}: " + ", ".join(msg_parts) + "."

            if errors:
                msg += f" ({len(errors)} errors)"
                logger.warning(f"Import errors for {dataset_key}: {errors[:5]}")
                say("WARNING", f"Import errors for {dataset_key}: {errors[:5]}")

            return ImportResult("success", msg, created_count, updated_count)

        except requests.RequestException as e:
            return ImportResult("error", f"WFS request failed: {e}")
        except Exception as e:
            logger.exception(f"WFS import error for {dataset['key']}")
            say("ERROR", f"WFS import error for {dataset['key']} (traceback above)")
            return ImportResult("error", f"Import failed: {e}")

    # PDOK's mapserver-backed WCS endpoints cap a single GetCoverage response at
    # MAXSIZE=4000 pixels per dimension. AHN's 0.5m DEM/DSM coverages hit this on
    # anything bigger than a ~2km square, so a bbox that would exceed it gets
    # split into a grid of sub-requests and mosaicked back together below. Kept
    # a bit under 4000 as a safety margin for rounding.
    MAX_WCS_TILE_PIXELS = 3800

    # A mosaic bigger than this (total pixels across all tiles) reliably
    # crashes the local Postgres connection when GDALRaster sends it as a
    # single query parameter — observed: 16 tiles / ~230M px / ~285MB failed
    # with "server closed the connection unexpectedly"; 2 tiles / ~6.6M px /
    # ~15MB succeeded. Reject up front, before fetching anything, rather than
    # downloading the whole mosaic only to have the database connection die
    # on load.
    MAX_WCS_TOTAL_PIXELS = 16_000_000

    @staticmethod
    def _wcs_grid_edges(min_v: float, max_v: float, resolution_m: float) -> List[float]:
        """
        Split [min_v, max_v] into evenly-sized segments, each no larger than
        MAX_WCS_TILE_PIXELS at the given resolution, returning the tile
        boundary coordinates (n+1 edges for n tiles).
        """
        span = max_v - min_v
        pixel_count = span / resolution_m
        tile_count = max(1, math.ceil(pixel_count / PDOKImporter.MAX_WCS_TILE_PIXELS))
        step = span / tile_count
        return [min_v + i * step for i in range(tile_count + 1)]

    @staticmethod
    def fetch_ogc_features(dataset: Dict, bbox: list, max_features: int = 1000000) -> ImportResult:
        """
        Fetch vector data from an OGC API Features service (PDOK's newer
        REST/JSON protocol, e.g. BGT -- api.pdok.nl/lv/bgt/ogc/v1) and import
        directly to a Django model via the same field-mapping engine fetch_wfs
        uses. Unlike WFS 2.0.0 GetFeature, pagination here follows a "next"
        link rather than startIndex, and CRS/bbox are separate query params
        rather than one combined srsName-suffixed bbox string.

        Args:
            dataset: Catalog entry dict. dataset['url'] is the OGC API base
                (e.g. ".../ogc/v1", no trailing slash); dataset['collection']
                is the collection id (e.g. "begroeidterreindeel").
            bbox: [xmin, ymin, xmax, ymax] in WGS84
        """
        try:
            base_url = dataset["url"]
            collection = dataset["collection"]
            dataset_key = dataset["key"]
            model_path = dataset["target_model"]

            mapping = FIELD_MAPPINGS.get(dataset_key)
            if not mapping:
                return ImportResult("error", f"No field mapping defined for {dataset_key}")

            try:
                Model = get_model_class(model_path)
            except ValueError as e:
                return ImportResult("error", str(e))

            target_srs = dataset.get("params", {}).get("srsName", "EPSG:28992")
            target_epsg = target_srs.split(":")[-1]

            items_url = f"{base_url}/collections/{collection}/items"
            params = {
                "f": "json",
                "limit": min(max_features, 1000),
                "crs": f"http://www.opengis.net/def/crs/EPSG/0/{target_epsg}",
            }
            if bbox:
                params["bbox"] = f"{bbox[0]},{bbox[1]},{bbox[2]},{bbox[3]}"
                params["bbox-crs"] = "http://www.opengis.net/def/crs/OGC/1.3/CRS84"

            # OGC API Features pages via a "next" relation link in the response
            # body rather than an offset param the client computes itself.
            all_features = []
            next_url = items_url
            next_params = params
            max_pages = 100  # safety cap against a server that never stops linking "next"
            logger.info(f"Fetching OGC API Features: {items_url} collection={collection}")
            say("ogc", f"Fetching OGC API Features: {items_url} collection={collection}")
            for page in range(max_pages):
                response = requests.get(next_url, params=next_params, timeout=120)
                response.raise_for_status()
                body = response.json()
                features = body.get("features", [])
                all_features.extend(features)

                if len(all_features) >= max_features:
                    break
                next_link = next(
                    (l["href"] for l in body.get("links", []) if l.get("rel") == "next"),
                    None,
                )
                if not next_link:
                    break
                next_url = next_link
                next_params = None  # the "next" link already carries its own query string
            else:
                logger.warning(f"[{dataset_key}] hit the {max_pages}-page safety cap while paginating")
                say("WARNING", f"[{dataset_key}] hit the {max_pages}-page safety cap while paginating")

            features = all_features[:max_features]
            logger.info(f"Fetched {len(features)} feature(s) from {collection}")
            say("ogc", f"Fetched {len(features)} feature(s) from {collection}")

            # __client_filter__: OGC API Features collections here have no
            # server-side attribute filter reliably usable across PDOK's
            # implementations, so narrow the feature list to the ones that
            # actually match the target concept (e.g. begroeidterreindeel's
            # fysiek_voorkomen in the forest-type values) before importing.
            filt = mapping.get("__client_filter__")
            if filt:
                prop = filt["property"]
                if "in" in filt:
                    allowed = set(filt["in"])
                    features = [f for f in features if f.get("properties", {}).get(prop) in allowed]
                elif "startswith" in filt:
                    prefix = filt["startswith"]
                    features = [
                        f for f in features
                        if (f.get("properties", {}).get(prop) or "").startswith(prefix)
                    ]

            if not features:
                return ImportResult("success", "No features found in the specified area.", 0)

            try:
                created_count, updated_count, errors = _import_geojson_features(features, dataset, Model, mapping)
            except _ImportBlocked as e:
                return ImportResult("error", str(e))

            msg_parts = []
            if created_count:
                msg_parts.append(f"created {created_count}")
            if updated_count:
                msg_parts.append(f"updated {updated_count}")

            msg = f"Imported {len(features)} features from {collection}: " + ", ".join(msg_parts) + "."

            if errors:
                msg += f" ({len(errors)} errors)"
                logger.warning(f"Import errors for {dataset_key}: {errors[:5]}")
                say("WARNING", f"Import errors for {dataset_key}: {errors[:5]}")

            return ImportResult("success", msg, created_count, updated_count)

        except requests.RequestException as e:
            return ImportResult("error", f"OGC API Features request failed: {e}")
        except Exception as e:
            logger.exception(f"OGC API Features import error for {dataset['key']}")
            say("ERROR", f"OGC API Features import error for {dataset['key']} (traceback above)")
            return ImportResult("error", f"Import failed: {e}")

    @staticmethod
    def fetch_wcs(dataset: Dict, bbox: list, resolution: float = 5.0) -> ImportResult:
        """
        Fetch raster data from PDOK WCS service, tiling the request when the
        area would exceed the service's per-request pixel cap and mosaicking
        the tiles back into a single GeoTIFF.
        """
        try:
            url = dataset.get("wcs_url", dataset["url"])
            layer = dataset["layer"]

            # bbox arrives in WGS84 from the frontend (union of selected
            # city/district/neighborhood extents, or a drawn rectangle — see
            # importer/views_external.py::get_admin_areas_geojson).
            # The subset below has no CRS declaration, so WCS 2.0.1 interprets
            # it in the coverage's native CRS; for a CRS like AHN's RD New
            # (EPSG:28992), passing raw lon/lat numbers lands nowhere near the
            # actual coverage extent and PDOK returns an ExtentError. Reproject
            # to the coverage's CRS first, the same way fetch_wfs already does.
            request_bbox = bbox
            target_srs = dataset.get("params", {}).get("srsName", "EPSG:28992")
            target_epsg = int(target_srs.split(":")[-1])
            if target_epsg != 4326:
                tx = Transformer.from_crs("EPSG:4326", f"EPSG:{target_epsg}", always_xy=True)
                x1, y1 = tx.transform(bbox[0], bbox[1])
                x2, y2 = tx.transform(bbox[2], bbox[3])
                request_bbox = [x1, y1, x2, y2]

            resolution_m = dataset.get("resolution_m") or resolution
            x_edges = PDOKImporter._wcs_grid_edges(request_bbox[0], request_bbox[2], resolution_m)
            y_edges = PDOKImporter._wcs_grid_edges(request_bbox[1], request_bbox[3], resolution_m)

            total_width_px = (request_bbox[2] - request_bbox[0]) / resolution_m
            total_height_px = (request_bbox[3] - request_bbox[1]) / resolution_m
            total_pixels = total_width_px * total_height_px
            if total_pixels > PDOKImporter.MAX_WCS_TOTAL_PIXELS:
                max_side_km = (PDOKImporter.MAX_WCS_TOTAL_PIXELS ** 0.5) * resolution_m / 1000
                return ImportResult(
                    "error",
                    f"Selected area is too large for {layer} at {resolution_m}m resolution "
                    f"({len(x_edges) - 1}x{len(y_edges) - 1} tiles, ~{total_pixels / 1e6:.0f}M pixels). "
                    f"Please draw a smaller area — roughly {max_side_km:.1f}km x {max_side_km:.1f}km or less.",
                )

            temp_dir = Path(settings.MEDIA_ROOT) / "imports" / "pdok" / "rasters"
            temp_dir.mkdir(parents=True, exist_ok=True)
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            # Subset axis names are the coverage's own axisLabels: PDOK's AHN
            # takes "x"/"y", BIS Nederland's GeoServer only "X"/"Y" (404 otherwise).
            x_axis, y_axis = dataset.get("wcs_axis_labels", ("x", "y"))

            tile_paths = []
            total_bytes = 0
            n_tiles = (len(x_edges) - 1) * (len(y_edges) - 1)
            say("wcs", f"{layer} from {url}: {total_width_px:.0f} x {total_height_px:.0f} px at {resolution_m} m"
                       f" -> {n_tiles} tile(s) (the server caps one response at ~4000 px)")
            for i in range(len(x_edges) - 1):
                for j in range(len(y_edges) - 1):
                    tile_bbox = [x_edges[i], y_edges[j], x_edges[i + 1], y_edges[j + 1]]
                    params = {
                        "service": "WCS",
                        "version": "2.0.1",
                        "request": "GetCoverage",
                        "CoverageId": layer,
                        "format": "image/tiff",
                        "subset": [
                            f"{x_axis}({tile_bbox[0]},{tile_bbox[2]})",
                            f"{y_axis}({tile_bbox[1]},{tile_bbox[3]})",
                        ],
                    }
                    logger.info(f"Fetching WCS tile ({i},{j}) of {len(x_edges)-1}x{len(y_edges)-1}: {url} coverage={layer}")
                    response = requests.get(url, params=params, timeout=300)
                    response.raise_for_status()
                    say("wcs", f"  tile {len(tile_paths) + 1}/{n_tiles} ({i},{j}): {len(response.content) / 1e6:.1f} MB")

                    tile_path = temp_dir / f"{dataset['key']}_{timestamp}_tile{i}_{j}.tif"
                    with open(tile_path, 'wb') as f:
                        f.write(response.content)
                    tile_paths.append(tile_path)
                    total_bytes += len(response.content)

            filepath = temp_dir / f"{dataset['key']}_{timestamp}.tif"
            if len(tile_paths) == 1:
                tile_paths[0].replace(filepath)   # replace, not rename: rename fails on Windows if the file exists
            else:
                import rasterio
                from rasterio.merge import merge as rio_merge

                say("wcs", f"Stitching {len(tile_paths)} tiles into one raster ...")
                sources = [rasterio.open(p) for p in tile_paths]
                try:
                    mosaic, out_transform = rio_merge(sources)
                    out_meta = sources[0].meta.copy()
                    out_meta.update({
                        "height": mosaic.shape[1],
                        "width": mosaic.shape[2],
                        "transform": out_transform,
                    })
                    with rasterio.open(filepath, "w", **out_meta) as dst:
                        dst.write(mosaic)
                finally:
                    for src in sources:
                        src.close()
                    for p in tile_paths:
                        p.unlink(missing_ok=True)

            load_ok, load_msg = load_raster_into_target_model(str(filepath), dataset, bbox)

            tile_note = f", mosaicked from {len(tile_paths)} tiles" if len(tile_paths) > 1 else ""
            return ImportResult(
                "success" if load_ok else "error",
                f"Downloaded raster from {layer}{tile_note} ({total_bytes / 1024:.1f} KB). {load_msg}",
                1,
                0,
                str(filepath)
            )

        except requests.RequestException as e:
            return ImportResult("error", f"WCS request failed: {e}")
        except Exception as e:
            logger.exception(f"WCS import error for {dataset['key']}")
            say("ERROR", f"WCS import error for {dataset['key']} (traceback above)")
            return ImportResult("error", f"Import failed: {e}")

    @staticmethod
    def fetch_atom(dataset: Dict, bbox: list, max_tiles: int = 4) -> ImportResult:
        from xml.etree import ElementTree as ET

        ns = {
            'atom': 'http://www.w3.org/2005/Atom',
            'georss': 'http://www.georss.org/georss',
        }

        def fetch_feed(url):
            resp = requests.get(url, timeout=60)
            resp.raise_for_status()
            return ET.fromstring(resp.content)

        atom_url = dataset["url"]
        logger.info(f"Fetching ATOM feed: {atom_url}")
        say("atom", f"Fetching ATOM feed: {atom_url}")

        try:
            root = fetch_feed(atom_url)
            entries = root.findall('.//atom:entry', ns)
            if not entries:
                return ImportResult("error", "No entries found in ATOM feed.")

            # PDOK's top-level index.xml entries can point either straight at
            # data (type=gml/json/...) or at a second, dataset-level Atom feed
            # (type="application/atom+xml") that itself lists the real
            # download links -- follow one level down when we hit the latter,
            # otherwise the "xml" in "application/atom+xml" would previously
            # get misidentified as vector data and handed to ogr2ogr.
            data_entries = []
            for entry in entries:
                link_el = entry.find('atom:link[@rel="alternate"]', ns)
                if link_el is None:
                    continue
                if link_el.get('type') == 'application/atom+xml':
                    data_entries.extend(fetch_feed(link_el.get('href')).findall('.//atom:entry', ns))
                else:
                    data_entries.append(entry)

            if not data_entries:
                return ImportResult("error", "No downloadable entries found in ATOM feed.")

            bbox_polygon = Polygon.from_bbox(bbox)
            matching = []

            for entry in data_entries:
                link_el = entry.find('atom:link[@rel="alternate"]', ns)
                if link_el is None or link_el.get('type') == 'application/atom+xml':
                    continue

                href = link_el.get('href')
                content_type = link_el.get('type', '')

                # Spatial filter (polygon or box)
                georss_poly = entry.find('georss:polygon', ns)
                georss_box = entry.find('georss:box', ns)

                tile_polygon = None
                if georss_poly is not None:
                    coords = [float(c) for c in georss_poly.text.split()]
                    # georss:polygon is lat lon pairs → swap to lon lat
                    points = [(coords[i+1], coords[i]) for i in range(0, len(coords), 2)]
                    tile_polygon = Polygon(points)
                elif georss_box is not None:
                    c = [float(x) for x in georss_box.text.split()]
                    tile_polygon = Polygon.from_bbox([c[1], c[0], c[3], c[2]])

                # Entries without spatial metadata can't be checked against
                # the bbox — skip them rather than downloading blind.
                if tile_polygon is None:
                    logger.warning(f"ATOM entry has no georss extent, skipping: {href}")
                    say("WARNING", f"ATOM entry has no georss extent, skipping: {href}")
                    continue

                if bbox_polygon.intersects(tile_polygon):
                    matching.append({'href': href, 'type': content_type})

            say("atom", f"{len(data_entries)} downloadable entr(y/ies) in the feed, {len(matching)} overlap the area"
                        f"{f'; only the first {max_tiles} are used' if len(matching) > max_tiles else ''}")
            if not matching:
                return ImportResult("success", "No entries intersect the bounding box.", 0)

            model_path = dataset["target_model"]
            try:
                Model = get_model_class(model_path)
            except ValueError as e:
                return ImportResult("error", str(e))

            loaded = 0
            errors = []
            for item in matching[:max_tiles]:
                href = item['href']
                content_type = item['type']

                if 'gml' in content_type:
                    mapping = FIELD_MAPPINGS.get(dataset["key"])
                    if not mapping:
                        return ImportResult("error", f"No field mapping defined for {dataset['key']}")
                    say("atom", f"Streaming GML {href} (can be many GB; only features in the area are kept) ...")
                    n, errs = _import_atom_gml_features(href, bbox_polygon, Model, mapping)
                    say("atom", f"  {n} feature(s) imported, {len(errs)} error(s)")
                    loaded += n
                    errors.extend(errs)
                elif content_type.startswith('image/') or content_type in ('application/octet-stream',):
                    # Raster tile — stream to disk safely
                    temp_dir = Path(settings.MEDIA_ROOT) / "imports" / "pdok" / "rasters"
                    temp_dir.mkdir(parents=True, exist_ok=True)
                    tile_path = temp_dir / href.split('/')[-1]

                    say("atom", f"Downloading raster tile {href} ...")
                    with requests.get(href, stream=True, timeout=300) as r:
                        r.raise_for_status()
                        with open(tile_path, 'wb') as f:
                            for chunk in r.iter_content(chunk_size=1024 * 1024):
                                f.write(chunk)
                    say("atom", f"  saved {tile_path} ({tile_path.stat().st_size / 1e6:.1f} MB)")
                    loaded += 1
                else:
                    say("WARNING", f"Unsupported ATOM content type '{content_type}', skipped: {href}")
                    errors.append(f"Unsupported ATOM content type '{content_type}' for {href} — skipped.")

            message = f"Imported {loaded} feature(s)/tile(s) within the bounding box."
            if errors:
                message += f" {len(errors)} error(s), e.g.: {errors[0]}"

            return ImportResult(
                "success" if loaded else "error",
                message,
                loaded,
                0,
            )

        except requests.RequestException as e:
            return ImportResult("error", f"ATOM request failed: {e}")
        except ET.ParseError as e:
            return ImportResult("error", f"Failed to parse ATOM feed: {e}")
        except Exception as e:
            logger.exception(f"ATOM import error for {dataset['key']}")
            say("ERROR", f"ATOM import error for {dataset['key']} (traceback above)")
            return ImportResult("error", f"Import failed: {e}")

    @staticmethod
    def register_wms(dataset: Dict) -> ImportResult:
        """
        Register a WMS layer by creating/updating its row in the target WMS
        model. This used to just return a fake "success" message without
        writing anything — the map only shows a WMS layer if a row exists
        for it (mainMap/views.py::available_layers queries WMS_REGISTRY
        models via .objects.all()), so no WMS dataset selected in the
        importer ever actually appeared on the map.
        """
        return register_wms_layer(dataset)

class CBSImporter:
    """Import handler for CBS StatLine OData datasets."""
    
    BASE_URL_API  = "https://opendata.cbs.nl/ODataApi/OData/{table_id}"
    BASE_URL_FEED = "https://opendata.cbs.nl/ODataFeed/OData/{table_id}"
    
    @staticmethod
    def fetch(
    dataset: Dict,
    date_from: Optional[str] = None,   # ISO date or year, e.g. "2020-01-01" or "2020"
    date_to: Optional[str] = None,     # ISO date or year, e.g. "2023-12-31" or "2023"
    bbox: Optional[list] = None,       # [xmin, ymin, xmax, ymax] in WGS84
    ) -> ImportResult:
        """
        Fetch tabular data from CBS OData API and import to Django model.

        Args:
            dataset:   Catalog entry dict
            date_from: Start date/year, e.g. "2020-01-01" or "2020"
            date_to:   End date/year, e.g. "2023-12-31" or "2023"
            bbox:      WGS84 bounding box; used to restrict results to municipalities
                       (RegioS) whose City geometry intersects it. CBS data is tabular,
                       so this filters by administrative region rather than clipping geometry.
        """
        try:
            table_id    = dataset["table_id"]
            model_path  = dataset["target_model"]
            dataset_key = dataset["key"]

            mapping = FIELD_MAPPINGS.get(dataset_key)
            if not mapping:
                return ImportResult("error", f"No field mapping defined for {dataset_key}")

            try:
                Model = get_model_class(model_path)
            except ValueError as e:
                return ImportResult("error", str(e))

            use_feed = dataset.get("params", {}).get("use_feed", False)
            base = CBSImporter.BASE_URL_FEED if use_feed else CBSImporter.BASE_URL_API
            url  = f"{base.format(table_id=table_id)}/TypedDataSet"

            # Build $filter — merge dataset-level filter with date range
            filter_parts = []

            dataset_filter = dataset.get("params", {}).get("filter")
            if dataset_filter:
                filter_parts.append(dataset_filter)

            # CBS annual period codes look like "2023JJ00"
            # Use startswith on the year prefix for a safe range filter.
            # date_from/date_to arrive as full ISO dates (e.g. "2026-08-01") from the
            # date-range picker, so only the leading 4-digit year is relevant to CBS.
            # Datasets that don't declare requires_date_range (e.g. the population
            # forecast, which must always import its whole 2023-2050 horizon for the
            # curve to be accurate) ignore date_from/date_to entirely, so a range left
            # over from a temporal dataset batched in the same import can't truncate
            # them.
            if dataset.get("requires_date_range"):
                year_from = date_from[:4] if date_from else None
                year_to = date_to[:4] if date_to else None
            else:
                year_from = year_to = None

            if year_from and year_to:
                year_filters = " or ".join(
                    f"startswith(Perioden,'{y}')"
                    for y in range(int(year_from), int(year_to) + 1)
                )
                filter_parts.append(f"({year_filters})")
            elif year_from:
                filter_parts.append(f"startswith(Perioden,'{year_from}')")
            elif year_to:
                filter_parts.append(f"startswith(Perioden,'{year_to}')")

            # Restrict to municipalities intersecting the selected bbox, if provided.
            # CBS RegioS codes are "GM" + the gemeente number, and City.pk is that
            # same gemeente number (see the RegioS -> City FK resolution below).
            if bbox:
                from administrative.models import City

                bbox_geom = Polygon.from_bbox(bbox)
                bbox_geom.srid = 4326
                bbox_geom.transform(coordinate_system)
                # Reprojecting a WGS84 rectangle's corners into EPSG:28992 doesn't yield an
                # exact axis-aligned box, so a city extent that is nominally "within" the
                # original bbox can end up a hair outside it. A small buffer (meters, since
                # we're in a projected CRS) absorbs that reprojection noise.
                bbox_geom = bbox_geom.buffer(1)
                say("cbs", "Keeping only cities within bbox "
                           f"{', '.join(f'{v:.0f}' for v in bbox_geom.extent)} (EPSG:{coordinate_system})")

                city_pks = list(
                    City.objects.filter(geom__intersects=bbox_geom).values_list("pk", flat=True)
                )
                if not city_pks:
                    return ImportResult("success", "No cities found within the selected area.", 0)

                # The region column is called RegioS in most tables but differs in
                # others (e.g. RegioIndeling2021 in 85173NED): params.region_field.
                region_field = dataset.get("params", {}).get("region_field", "RegioS")
                region_filters = " or ".join(f"startswith({region_field},'GM{pk:04d}')" for pk in city_pks)
                filter_parts.append(f"({region_filters})")

            # CBS's older OData v2 endpoint (ODataApi) refuses (500) an unpaginated
            # request against a large source table -- "please redefine your query so
            # that it returns less than 10 000 records" -- even when the filtered
            # result is tiny, because it estimates cost before applying the filter.
            # An explicit $top avoids that. That same endpoint, however, rejects
            # $skip outright ("only available on the ODataFeed endpoint"), so it can
            # never page past 10 000 rows -- only a dataset that opts into the newer
            # ODataFeed (params.use_feed, which does support $skip) can.
            CBS_PAGE_SIZE = 10000

            params = {"$format": "json", "$top": CBS_PAGE_SIZE}
            if filter_parts:
                params["$filter"] = " and ".join(filter_parts)

            select_fields = dataset.get("params", {}).get("select")
            if select_fields:
                params["$select"] = ",".join(select_fields)

            logger.info(f"Fetching CBS OData: table={table_id} filter={params.get('$filter', 'none')}")
            say("cbs", f"Fetching CBS OData: table={table_id} filter={params.get('$filter', 'none')}")

            all_rows = []
            skip = 0

            while True:
                page_params = {**params, "$skip": skip} if use_feed else params
                response = requests.get(url, params=page_params, timeout=120)
                response.raise_for_status()
                rows = response.json().get("value", [])
                all_rows.extend(rows)
                say("cbs", f"  received {len(rows)} row(s) (total {len(all_rows)})")
                if len(rows) < CBS_PAGE_SIZE:
                    break
                if not use_feed:
                    logger.warning(
                        f"CBS {table_id}: hit the {CBS_PAGE_SIZE}-row cap on the ODataApi "
                        "endpoint, which doesn't support paging -- results may be truncated. "
                        "Set params.use_feed=True on this catalog entry to page through more."
                    )
                    say("WARNING", f"CBS {table_id}: hit the {CBS_PAGE_SIZE}-row cap, results may be truncated")
                    break
                skip += CBS_PAGE_SIZE

            if not all_rows:
                return ImportResult("success", "No rows returned from CBS.", 0)
            
            # Import rows
            unique_cbs_field   = mapping.get("__unique__")
            unique_model_field = mapping.get("__unique_field__")
            unique_composite   = mapping.get("__unique_fields__")  # e.g. ["city", "year"]

            # Transform config: extract year from Perioden, resolve City FK from RegioS
            year_source = mapping.get("__year_source__")
            year_field  = mapping.get("__year_field__")
            city_source = mapping.get("__city_source__")
            city_field  = mapping.get("__city_field__")

            # Optional value transforms, keyed by CBS column:
            #   __value_scales__: multiply the value (e.g. a "x 1 000" measure)
            #   __value_maps__:   translate a coded dimension; rows whose code is not
            #                     listed are skipped (e.g. keep only known forecast variants)
            value_scales = mapping.get("__value_scales__", {})
            value_maps   = mapping.get("__value_maps__", {})

            # Pre-fetch city lookup cache if needed
            city_cache = {}
            if city_source and city_field:
                from django.apps import apps as django_apps
                City = django_apps.get_model("administrative", "City")
                city_cache = {c.pk: c for c in City.objects.all()}

            created_count = updated_count = 0
            errors = []

            say("write", f"Writing {len(all_rows)} CBS row(s) into {model_path}; dependent values "
                         f"(population totals, water chain) refresh once at the end ...")
            # deferred_cascades: a forecast import saves ~84 rows per city, and
            # each median-forecast row would otherwise re-run the city's water chain.
            with transaction.atomic(), deferred_cascades():
                for row in all_rows:
                    try:
                        field_values = {}
                        skip_row = False

                        for cbs_col, model_field in mapping.items():
                            if cbs_col.startswith("__"):
                                continue
                            value = row.get(cbs_col)
                            if value is not None:
                                # Strip trailing spaces common in CBS region codes
                                if isinstance(value, str):
                                    value = value.strip()
                                if cbs_col in value_maps:
                                    value = value_maps[cbs_col].get(value)
                                    if value is None:
                                        skip_row = True
                                        break
                                if cbs_col in value_scales:
                                    value = round(value * value_scales[cbs_col])
                                field_values[model_field] = value
                        if skip_row:
                            continue

                        # Extract year from Perioden (e.g. "2023KW04" → 2023)
                        if year_source and year_field:
                            period = str(row.get(year_source, "")).strip()
                            if len(period) >= 4:
                                field_values[year_field] = int(period[:4])
                            else:
                                continue  # skip rows without a valid period

                        # Resolve City FK from RegioS (e.g. "GM0363  " → City pk=363)
                        if city_source and city_field:
                            region = str(row.get(city_source, "")).strip()
                            gm_code = region.replace("GM", "")
                            try:
                                city_pk = int(gm_code)
                            except ValueError:
                                errors.append(f"Invalid GM code: {region}")
                                continue
                            city_obj = city_cache.get(city_pk)
                            if not city_obj:
                                continue  # city not imported yet, skip
                            field_values[city_field] = city_obj

                        if not field_values:
                            continue

                        # Determine dedup strategy
                        if unique_composite:
                            # Composite unique: e.g. lookup by (city, year)
                            lookup = {f: field_values[f] for f in unique_composite if f in field_values}
                            defaults = {k: v for k, v in field_values.items() if k not in unique_composite}
                            obj, was_created = Model.objects.update_or_create(
                                **lookup, defaults=defaults
                            )
                            created_count += was_created
                            updated_count += not was_created
                        elif unique_cbs_field and unique_model_field:
                            raw_key = row.get(unique_cbs_field, "")
                            lookup  = {unique_model_field: raw_key.strip() if isinstance(raw_key, str) else raw_key}
                            defaults = {k: v for k, v in field_values.items() if k != unique_model_field}
                            obj, was_created = Model.objects.update_or_create(
                                **lookup, defaults=defaults
                            )
                            created_count += was_created
                            updated_count += not was_created
                        else:
                            Model.objects.create(**field_values)
                            created_count += 1

                    except Exception as e:
                        errors.append(str(e))
                        if len(errors) > 10:
                            break
            
            msg = f"Imported {len(all_rows)} rows from CBS {table_id}: created {created_count}, updated {updated_count}."
            if errors:
                msg += f" ({len(errors)} errors)"
                logger.warning(f"CBS import errors for {dataset_key}: {errors[:5]}")
                say("WARNING", f"CBS import errors for {dataset_key}: {errors[:5]}")
            
            return ImportResult("success", msg, created_count, updated_count)
        
        except requests.RequestException as e:
            return ImportResult("error", f"CBS OData request failed: {e}")
        except Exception as e:
            logger.exception(f"CBS import error for {dataset['key']}")
            say("ERROR", f"CBS import error for {dataset['key']} (traceback above)")
            return ImportResult("error", f"Import failed: {e}")
    
    @staticmethod
    def get_metadata(table_id: str) -> Dict:
        """
        Fetch column definitions and units for a CBS table.
        Useful for building field mappings.
        """
        url = f"https://opendata.cbs.nl/ODataApi/OData/{table_id}/DataProperties"
        response = requests.get(url, params={"$format": "json"}, timeout=30)
        response.raise_for_status()
        return response.json().get("value", [])

class Sentinel2Importer:
    """Import handler for Sentinel-2 datasets."""

    # Band sets for each spectral index/composite, fetched from the
    # SENTINEL2_L2A collection and combined in fetch_openeo(). These replace
    # the old Sentinel Hub Process API evalscripts (Sentinel Hub's on-demand
    # processing is now a paid tier) with equivalent openEO band math run on
    # the Copernicus Data Space Ecosystem's free openEO backend — see
    # https://documentation.dataspace.copernicus.eu/APIs/openEO/Python_Client/Python.html
    OPENEO_BANDS = {
        "NDVI": ["B04", "B08"],
        "NDWI": ["B03", "B08"],
        "MOISTURE_INDEX": ["B8A", "B11"],
        "TRUE_COLOR": ["B04", "B03", "B02"],
        # Shortwave broadband albedo: physicalEnv/calculations/albedo.py::ALBEDO_COEFFICIENTS
        "ALBEDO": ["B02", "B03", "B04", "B08", "B11", "B12"],
         ## -------- CONSIDER ADDING MORE INDICES HERE --------
                    ## -------- CONSIDER ADDING FUNCTIONS OF EXTERNAL PROCESSING LIBRARIES (e.g., scikit-image, landcover ML, RF, etc) --------
    }

    @staticmethod
    def _lookup_acquisition_date(bbox: list, date_from: str, date_to: str, max_cloud_cover: float = 10) -> Optional[datetime]:
        """
        Look up the real acquisition timestamp of the most recent Sentinel-2
        L2A scene matching the requested area/date range/cloud filter, via
        Copernicus Data Space's public OData catalog (no auth needed for
        search). The openEO composite downloaded in fetch_openeo() carries
        no acquisition timestamp of its own — confirmed empty GDAL tags on a
        real download — so without this, imports were dated by the search
        window or the import time instead of when the satellite actually
        captured the data.
        """
        try:
            poly = (
                f"POLYGON(({bbox[0]} {bbox[1]},{bbox[2]} {bbox[1]},"
                f"{bbox[2]} {bbox[3]},{bbox[0]} {bbox[3]},{bbox[0]} {bbox[1]}))"
            )
            filter_str = (
                "Collection/Name eq 'SENTINEL-2' "
                f"and OData.CSC.Intersects(area=geography'SRID=4326;{poly}') "
                f"and ContentDate/Start gt {date_from}T00:00:00.000Z "
                f"and ContentDate/Start lt {date_to}T23:59:59.999Z "
                "and contains(Name,'MSIL2A') "
                "and Attributes/OData.CSC.DoubleAttribute/any("
                f"att:att/Name eq 'cloudCover' and att/OData.CSC.DoubleAttribute/Value lt {max_cloud_cover})"
            )
            resp = requests.get(
                "https://catalogue.dataspace.copernicus.eu/odata/v1/Products",
                params={"$filter": filter_str, "$orderby": "ContentDate/Start desc", "$top": 1},
                timeout=20,
            )
            resp.raise_for_status()
            products = resp.json().get("value", [])
            if not products:
                return None
            start = products[0]["ContentDate"]["Start"]  # e.g. "2026-09-06T10:46:21.025000Z"
            return datetime.strptime(start[:19], "%Y-%m-%dT%H:%M:%S")
        except Exception as e:
            logger.warning(f"Could not look up Sentinel-2 acquisition date for bbox={bbox}: {e}")
            say("WARNING", f"Could not look up Sentinel-2 acquisition date for bbox={bbox}: {e}")
            return None

    @staticmethod
    def fetch_wcs(dataset: Dict, bbox: list) -> ImportResult:
        """Fetch raster from Sentinel-2 WCS (e.g., WorldCover)."""
        try:
            url = dataset.get("wcs_url", dataset["url"])
            layer = dataset["layer"]
            
            params = {
                "service": "WCS",
                "version": "2.0.1",
                "request": "GetCoverage",
                "CoverageId": layer,
                "format": "image/tiff",
                "subset": [
                    f"Lat({bbox[1]},{bbox[3]})",
                    f"Long({bbox[0]},{bbox[2]})",
                ],
            }
            
            logger.info(f"Fetching Sentinel-2 WCS: {url}")
            say("s2", f"Fetching Sentinel-2 WCS: {url}")
            response = requests.get(url, params=params, timeout=300)
            response.raise_for_status()
            
            temp_dir = Path(settings.MEDIA_ROOT) / "imports" / "sentinel2"
            temp_dir.mkdir(parents=True, exist_ok=True)
            
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            filename = f"{dataset['key']}_{timestamp}.tif"
            filepath = temp_dir / filename
            
            with open(filepath, 'wb') as f:
                f.write(response.content)
            say("s2", f"  saved {filepath} ({len(response.content) / 1e6:.1f} MB)")

            loaded, load_msg = load_raster_into_target_model(str(filepath), dataset, bbox)

            return ImportResult(
                "success",
                f"Downloaded {layer} ({len(response.content) / 1024:.1f} KB). {load_msg}",
                1,
                0,
                str(filepath)
            )

        except Exception as e:
            logger.exception(f"Sentinel-2 WCS error for {dataset['key']}")
            say("ERROR", f"Sentinel-2 WCS error for {dataset['key']} (traceback above)")
            return ImportResult("error", f"WCS request failed: {e}")

    @staticmethod
    def fetch_openeo(
        dataset: Dict,
        bbox: list,
        date_from: str = None,
        date_to: str = None,
        client_id: str = None,
        client_secret: str = None,
    ) -> ImportResult:
        """
        Fetch processed Sentinel-2 imagery via the Copernicus Data Space
        Ecosystem's openEO backend. Replaces the (now paid) Sentinel Hub
        Process API — auth is a CDSE OIDC client_id/client_secret pair
        (client-credentials grant), not a single bearer token; see
        https://documentation.dataspace.copernicus.eu/APIs/openEO/authentication/client_credentials.html
        """
        try:
            import openeo
        except ImportError:
            return ImportResult("error", "openeo package not installed. Run: pip install openeo")

        # Fall back to the default CDSE service credentials from .env
        # (SENTINEL_CLIENT_ID/SENTINEL_CLIENT_SECRET) when the caller didn't
        # supply its own — most requests shouldn't need to ask the user for
        # anything. Only if those defaults fail to authenticate do we tell the
        # caller to prompt for personal credentials instead.
        used_default_credentials = False
        if not client_id or not client_secret:
            client_id = client_id or settings.SENTINEL_CLIENT_ID
            client_secret = client_secret or settings.SENTINEL_CLIENT_SECRET
            used_default_credentials = True

        if not client_id or not client_secret:
            return ImportResult(
                "error",
                "openEO requires a Copernicus Data Space client_id and client_secret.",
                needs_credentials=True,
            )

        index_key = dataset.get("openeo_process", "TRUE_COLOR")
        bands = Sentinel2Importer.OPENEO_BANDS.get(index_key)
        if not bands:
            return ImportResult("error", f"Unknown openEO process: {index_key}")

        # Default date range: last 30 days
        if not date_from:
            date_from = (datetime.now() - timedelta(days=30)).strftime("%Y-%m-%d")
        if not date_to:
            date_to = datetime.now().strftime("%Y-%m-%d")

        try:
            connection = openeo.connect(dataset.get("url", "https://openeo.dataspace.copernicus.eu"))
            connection.authenticate_oidc_client_credentials(client_id=client_id, client_secret=client_secret)
        except Exception as e:
            logger.warning(f"openEO authentication failed for {dataset['key']} (default_creds={used_default_credentials}): {e}")
            say("WARNING", f"openEO authentication failed for {dataset['key']} (default_creds={used_default_credentials}): {e}")
            if used_default_credentials:
                return ImportResult(
                    "error",
                    "The default Copernicus Data Space credentials failed to authenticate. "
                    "Please enter your own openEO client ID and client secret.",
                    needs_credentials=True,
                )
            return ImportResult("error", f"openEO authentication failed: {e}", needs_credentials=True)

        try:
            datacube = connection.load_collection(
                "SENTINEL2_L2A",
                spatial_extent={"west": bbox[0], "south": bbox[1], "east": bbox[2], "north": bbox[3]},
                temporal_extent=[date_from, date_to],
                bands=bands,
                max_cloud_cover=85,
            )

            if index_key == "NDVI":
                red, nir = datacube.band("B04"), datacube.band("B08")
                result_cube = (nir - red) / (nir + red)
            elif index_key == "NDWI":
                green, nir = datacube.band("B03"), datacube.band("B08")
                result_cube = (green - nir) / (green + nir)
            elif index_key == "MOISTURE_INDEX":
                nir_narrow, swir = datacube.band("B8A"), datacube.band("B11")
                result_cube = (nir_narrow - swir) / (nir_narrow + swir)
            elif index_key == "ALBEDO":
                # Narrow-to-broadband conversion over L2A surface reflectance
                # (DN / 10000), Bonafoni & Sekertekin 2020; the weights live in
                # physicalEnv/calculations/albedo.py so the stored value and this agree.
                from physicalEnv.calculations.albedo import ALBEDO_COEFFICIENTS
                result_cube = None
                for band_name, weight in ALBEDO_COEFFICIENTS.items():
                    term = datacube.band(band_name) * (weight / 10000.0)
                    result_cube = term if result_cube is None else result_cube + term
            ## -------- CONSIDER ADDING MORE INDICES HERE --------
            ## -------- CONSIDER ADDING FUNCTIONS OF EXTERNAL PROCESSING LIBRARIES (e.g., scikit-image, landcover ML, RF, etc) --------
            else:  # TRUE_COLOR
                result_cube = datacube * 2.5

            # Composite the time series down to a single raster — mirrors the
            # old Process API's leastCC mosaicking closely enough for a preview layer.
            result_cube = result_cube.reduce_dimension(dimension="t", reducer="mean")

            temp_dir = Path(settings.MEDIA_ROOT) / "imports" / "sentinel2"
            temp_dir.mkdir(parents=True, exist_ok=True)

            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            filename = f"{dataset['key']}_{timestamp}.tif"
            filepath = temp_dir / filename

            logger.info(f"Fetching Sentinel-2 via openEO: {index_key}")
            say("s2", f"Computing {index_key} on the Copernicus openEO backend (mean of the period); "
                      f"this single request can take minutes ...")

            # The synchronous /result download is a single long-lived request
            # while CDSE computes the whole thing server-side, and its gateway
            # will sometimes reset the connection mid-response with no HTTP
            # error at all (requests.exceptions.ConnectionError /
            # RemoteDisconnected) — this is a known flaky-gateway behavior, not
            # a sign the request itself is wrong, so retry a few times before
            # giving up.
            max_attempts = 3
            last_error = None
            for attempt in range(1, max_attempts + 1):
                try:
                    result_cube.download(str(filepath))
                    last_error = None
                    break
                except Exception as e:
                    last_error = e
                    if attempt < max_attempts:
                        logger.warning(
                            f"[{dataset['key']}] openEO download attempt {attempt}/{max_attempts} "
                            f"failed ({e}); retrying..."
                        )
                        say("WARNING", f"openEO download attempt {attempt}/{max_attempts} failed ({e}); "
                                       f"retrying in {5 * attempt} s ...")
                        time.sleep(5 * attempt)
            if last_error:
                raise last_error
            say("s2", f"  saved {filepath} ({filepath.stat().st_size / 1e6:.1f} MB)")

            acquisition_date = Sentinel2Importer._lookup_acquisition_date(bbox, date_from, date_to)
            loaded, load_msg = load_raster_into_target_model(
                str(filepath), dataset, bbox, date_to, acquisition_date=acquisition_date
            )

            return ImportResult(
                "success",
                f"Downloaded {index_key} for {date_from} to {date_to} via openEO. {load_msg}",
                1,
                0,
                str(filepath)
            )

        except Exception as e:
            logger.exception(f"Sentinel-2 openEO error for {dataset['key']}")
            say("ERROR", f"Sentinel-2 openEO error for {dataset['key']} (traceback above)")
            return ImportResult(
                "error",
                f"openEO request failed after retries: {e}. The CDSE backend may be under load — try again, "
                f"or narrow the bounding box / date range.",
            )

    @staticmethod
    def register_wms(dataset: Dict) -> ImportResult:
        """
        Register a Sentinel-2 WMS layer by creating/updating its row in the
        target WMS model — see PDOKImporter.register_wms for why this needs
        to actually write to the DB rather than just report success.
        """
        return register_wms_layer(dataset)


class GEEImporter:
    """Import handler for Google Earth Engine datasets.

    Optional catalog keys on a GEE entry:
    - ``reducer``: how an ImageCollection is composited, one of REDUCERS
      (default ``mean``; ``mode`` for class labels such as Dynamic World).
    - ``expression`` + ``expression_bands``: derive ``band`` per image with
      ``ee.Image.expression``, e.g. wind speed from its u/v components.
    - ``scale_factor`` / ``offset``: applied after compositing (value * scale + offset).
    - ``resolution_m``: download scale in metres (default 30).
    """

    REDUCERS = ("mean", "median", "mode", "min", "max", "sum")
    NODATA = -9999.0

    @staticmethod
    def _band_preparer(dataset: Dict):
        """Function Image -> Image selecting (or deriving) the entry's band."""
        import ee

        band = dataset.get("band")
        expression = dataset.get("expression")
        if expression:
            variables = dataset.get("expression_bands") or {}

            def prepare(img):
                img = ee.Image(img)
                return img.expression(
                    expression, {name: img.select(src) for name, src in variables.items()}
                ).rename(band or "value")
            return prepare

        if band:
            return lambda img: ee.Image(img).select(band)
        return lambda img: ee.Image(img)

    @staticmethod
    def export_raster(
        dataset: Dict,
        bbox: list,
        date_from: str = None,
        date_to: str = None
    ) -> ImportResult:
        """
        Export raster from GEE to local GeoTIFF.
        """
        try:
            import ee
            
            if not GEEAuthManager.is_initialized():
                return ImportResult("error", "GEE not authenticated. Please provide credentials.")
            
            asset_id = dataset.get("asset_id")
            band = dataset.get("band")
            # Download at the product's own resolution: a fixed 30 m upsampled
            # 1-11 km products and coarsened 10 m Dynamic World.
            scale = dataset.get("resolution_m") or 30
            reducer_name = dataset.get("reducer", "mean")
            if reducer_name not in GEEImporter.REDUCERS:
                return ImportResult("error", f"Unknown GEE reducer '{reducer_name}' for {dataset['key']}.")

            if not asset_id:
                return ImportResult("error", "No asset_id specified for GEE dataset.")

            prepare = GEEImporter._band_preparer(dataset)

            # Define region
            region = ee.Geometry.Rectangle(bbox)
            
            # Load image or image collection. Ask the catalog which one it is:
            # ee.ImageCollection(asset_id) is lazy and never raises for an
            # Image asset (JRC, Hansen), so a try/except fallback never ran
            # and the failure only surfaced at getDownloadURL.
            acquisition_date = None
            asset_type = ee.data.getAsset(asset_id).get("type")
            if asset_type == "IMAGE":
                image = prepare(ee.Image(asset_id))
            elif asset_type == "IMAGE_COLLECTION":
                collection = ee.ImageCollection(asset_id)

                # Apply date filter if needed. Only for datasets that actually
                # declare a date range requirement: a static, non-temporal
                # collection (e.g. HRSL) has no meaningful system:time_start
                # to filter on, and the frontend sends a default date_from/
                # date_to regardless of dataset type, so filtering on it here
                # would silently empty the collection for those datasets.
                if date_from and date_to and dataset.get("requires_date_range"):
                    collection = collection.filterDate(date_from, date_to)

                # Filter by region
                collection = collection.filterBounds(region)

                # Real acquisition timestamp of the most recent scene that
                # actually contributes to the composite below, rather than
                # the requested search window or the import time — GEE
                # already carries this on every image (system:time_start),
                # so no extra catalog lookup is needed, just one lightweight
                # getInfo() call for the scalar value.
                try:
                    latest = collection.sort('system:time_start', False).first()
                    millis = latest.get('system:time_start').getInfo()
                    if millis:
                        acquisition_date = datetime.utcfromtimestamp(millis / 1000)
                except Exception as e:
                    logger.warning(f"Could not look up GEE acquisition date for {asset_id}: {e}")
                    say("WARNING", f"Could not look up GEE acquisition date for {asset_id}: {e}")

                # Select the band on each feature *before* compositing: the
                # collection itself carries no bands (only its member Images
                # do), so selecting after a mean()/mosaic() over zero or
                # band-mismatched features silently yields a 0-band Image
                # that fails downstream. Selecting per-image also fails fast
                # here if a feature is missing the band, instead of later.
                # A derived band (e.g. wind speed from its u/v components) is
                # computed per image too, so the composite is the mean of the
                # hourly speeds rather than the speed of the mean vector.
                collection = collection.map(prepare)

                # Composite: mean by default, mode for class labels
                image = getattr(collection, reducer_name)()

            else:
                return ImportResult("error", f"GEE asset {asset_id} is a {asset_type}, not an image or image collection.")

            # Raw values -> physical units (e.g. MODIS LST DN * 0.02 - 273.15 = °C)
            scale_factor = dataset.get("scale_factor")
            offset = dataset.get("offset")
            if scale_factor is not None:
                image = image.multiply(scale_factor)
            if offset is not None:
                image = image.add(offset)

            # Give masked pixels (clouds, sea, no data, outside a product's
            # coverage) an explicit nodata value. Without it GEE writes them
            # as 0, which reads as a valid measurement (0 mm rain, Dynamic
            # World class 0 = water). Float so -9999 fits every band.
            # No clip(): getDownloadURL's region already crops, and clip()
            # masks every coarse cell (ERA5 0.1°) whose centre lies outside
            # the bbox, which for a city-sized bbox can be all of them.
            image = image.toFloat().unmask(GEEImporter.NODATA, False)

            # Get download URL
            url = image.getDownloadURL({
                'scale': scale,
                'region': region,
                'format': 'GEO_TIFF',
                'crs': 'EPSG:4326'
            })

            logger.info(f"Downloading GEE raster from: {url[:100]}...")
            say("gee", f"Earth Engine prepared {asset_id}{f' band {band}' if band else ''} "
                       f"({reducer_name}) at {scale:g} m; downloading ...")
            response = requests.get(url, timeout=300)
            response.raise_for_status()
            say("gee", f"  received {len(response.content) / 1e6:.1f} MB")
            
            # Save to file
            temp_dir = Path(settings.MEDIA_ROOT) / "imports" / "gee"
            temp_dir.mkdir(parents=True, exist_ok=True)
            
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            filename = f"{dataset['key']}_{timestamp}.tif"
            filepath = temp_dir / filename
            
            with open(filepath, 'wb') as f:
                f.write(response.content)

            # GEE does not tag the GeoTIFF's nodata value; set it so the
            # reprojection, PostGIS and the COG/TiTiler all skip those cells.
            import rasterio
            with rasterio.open(filepath, "r+") as dst:
                dst.nodata = GEEImporter.NODATA

            loaded, load_msg = load_raster_into_target_model(
                str(filepath), dataset, bbox, date_to, acquisition_date=acquisition_date
            )

            return ImportResult(
                "success",
                f"Downloaded {band or asset_id} ({len(response.content) / 1024:.1f} KB). {load_msg}",
                1,
                0,
                str(filepath)
            )

        except ImportError:
            return ImportResult("error", "earthengine-api not installed.")
        except Exception as e:
            logger.exception(f"GEE export error for {dataset['key']}")
            say("ERROR", f"GEE export error for {dataset['key']} (traceback above)")
            return ImportResult("error", f"GEE export failed: {e}")


# KNMI file names carry the valid time as YYYYMMDD[HH[MM]] (optionally separated by - _ T).
_KNMI_TIMESTAMP_RE = re.compile(
    r"(20\d{2})[-_]?(0[1-9]|1[0-2])[-_]?(0[1-9]|[12]\d|3[01])"
    r"(?:[T_-]?([01]\d|2[0-3])(?:[:_-]?([0-5]\d))?)?"
)

# Explicit nodata value for the GeoTIFF we write, so PostGIS and TiTiler treat missing cells the same way.
_KNMI_NODATA = -9999.0


class KNMIImporter:
    """
    KNMI Data Platform (Open Data API v1).

    Flow: list the newest file of a dataset -> ask for a short-lived download
    URL -> download -> turn the (NetCDF/HDF5) grid into a GeoTIFF in the storage
    CRS -> hand it to load_raster_into_target_model, which stores it and lets
    the post_save signal export the COG.

    The API key comes from settings.KNMI_API_KEY (server side) and is sent
    as the raw Authorization header value, without a "Bearer" prefix. It is
    never logged or included in a message returned to the browser.
    """

    LIST_TIMEOUT = 30
    DOWNLOAD_TIMEOUT = 180

    @staticmethod
    def fetch_daily(dataset: Dict, bbox: list, date_from: str, date_to: str) -> ImportResult:
        """
        Daily precipitation (RH), Makkink reference ET (EV24), mean wind (FG),
        temperature (TG), radiation (Q), humidity (UG) and the derived vapour
        pressure of the KNMI stations near the bbox, from daggegevens.knmi.nl
        (no API key), stored
        as weather.Meteorology rows (weather/knmi.py). Feeds the yearly recharge
        of watersupply.AvailableFreshWater, refreshed when the block ends.
        """
        from datetime import date as _date

        from weather.knmi import KNMIError, fetch_daily, store_daily
        from .batching import deferred_cascades

        try:
            start = _date.fromisoformat(date_from)
            end = _date.fromisoformat(date_to)
        except (TypeError, ValueError):
            return ImportResult("error", "Give a start and end date (YYYY-MM-DD).")
        if end < start:
            return ImportResult("error", "The end date is before the start date.")
        say("fetch", f"{dataset['key']}: KNMI daily {start} .. {end}")
        try:
            text = fetch_daily(start, end)
            with transaction.atomic(), deferred_cascades():
                stations, rows = store_daily(text, bbox)
        except KNMIError as e:
            return ImportResult("error", str(e))
        return ImportResult(
            "success",
            f"{rows} daily records from {stations} KNMI station(s) stored; "
            "fresh-water sources nearby were recalculated.",
            records_created=rows,
        )

    @staticmethod
    def parse_valid_time(filename: str) -> Optional[datetime]:
        """UTC datetime encoded in a KNMI file name, or None if it has none."""
        match = _KNMI_TIMESTAMP_RE.search(filename or "")
        if not match:
            return None
        year, month, day, hour, minute = match.groups()
        return datetime(
            int(year), int(month), int(day), int(hour or 0), int(minute or 0),
            tzinfo=dt_timezone.utc,
        )

    @staticmethod
    def _parse_iso(value: Optional[str]) -> Optional[datetime]:
        if not value:
            return None
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=dt_timezone.utc)

    @staticmethod
    def to_geotiff(src_path: str, dst_path: str) -> str:
        """
        Convert a downloaded KNMI grid to a single-band float32 GeoTIFF in
        settings.COORDINATE_SYSTEM. Returns a note about what was picked
        ('' when there was nothing to choose).

        The reprojection is done here rather than left to
        load_raster_into_target_model: KNMI grids are often in a projection
        without an EPSG code, and that loader only reprojects when it can read
        one. Packed values (scale/offset) and Kelvin are converted to degrees
        Celsius; the source's own nodata cells stay nodata.
        """
        import numpy as np
        import rasterio
        from rasterio.warp import calculate_default_transform, reproject, Resampling

        notes = []
        source = src_path
        with rasterio.open(src_path) as container:
            # A NetCDF/HDF5 file with several variables opens as a container
            # of subdatasets instead of as a raster: pick the WBGT variable.
            if container.count == 0 and container.subdatasets:
                source = next(
                    (s for s in container.subdatasets if "wbgt" in s.lower()),
                    container.subdatasets[0],
                )
                notes.append(f"variable {source.rsplit(':', 1)[-1]}")

        with rasterio.open(source) as src:
            if src.crs is None:
                raise ValueError("the KNMI file has no coordinate reference system, so it cannot be placed on the map")
            if src.count > 1:
                notes.append(f"first of {src.count} time steps")

            values = src.read(1).astype("float64")
            invalid = np.isnan(values)
            if src.nodata is not None and not np.isnan(src.nodata):
                invalid |= values == src.nodata
            scale = (src.scales[0] if src.scales else None) or 1.0
            offset = (src.offsets[0] if src.offsets else None) or 0.0
            values = values * scale + offset
            unit = (src.units[0] if src.units else None) or ""
            if unit.lower() in ("k", "kelvin"):
                values -= 273.15
            values = np.where(invalid, _KNMI_NODATA, values).astype("float32")

            dst_crs = f"EPSG:{coordinate_system}"
            transform, width, height = calculate_default_transform(
                src.crs, dst_crs, src.width, src.height, *src.bounds
            )
            warped = np.full((height, width), _KNMI_NODATA, dtype="float32")
            reproject(
                source=values,
                destination=warped,
                src_transform=src.transform,
                src_crs=src.crs,
                src_nodata=_KNMI_NODATA,
                dst_transform=transform,
                dst_crs=dst_crs,
                dst_nodata=_KNMI_NODATA,
                resampling=Resampling.bilinear,
            )

        with rasterio.open(
            dst_path, "w", driver="GTiff", dtype="float32", count=1,
            width=width, height=height, crs=dst_crs, transform=transform,
            nodata=_KNMI_NODATA, compress="deflate",
        ) as dst:
            dst.write(warped, 1)
        return ", ".join(notes)

    @staticmethod
    def fetch_latest(dataset: Dict) -> ImportResult:
        """Import the newest file of the dataset described by a catalog entry."""
        api_key = getattr(settings, "KNMI_API_KEY", None)
        if not api_key:
            return ImportResult(
                "error",
                "KNMI_API_KEY is not set on the server. Add it to .env (a key from the "
                "KNMI Data Platform) and restart Django.",
            )
        headers = {"Authorization": api_key}
        files_url = (
            f"{dataset['api_base']}/datasets/{dataset['dataset_name']}"
            f"/versions/{dataset['dataset_version']}/files"
        )

        try:
            say("knmi", f"Asking KNMI for the newest file of {dataset['dataset_name']} v{dataset['dataset_version']} ...")
            listing = requests.get(
                files_url,
                headers=headers,
                params={"maxKeys": 1, "orderBy": "created", "sorting": "desc"},
                timeout=KNMIImporter.LIST_TIMEOUT,
            )
            if listing.status_code in (401, 403):
                return ImportResult(
                    "error",
                    f"KNMI rejected the API key (HTTP {listing.status_code}). Check KNMI_API_KEY in .env.",
                )
            listing.raise_for_status()
            files = listing.json().get("files") or []
            if not files:
                return ImportResult("error", "KNMI lists no files for this dataset.")

            latest = files[0]
            filename = Path(latest["filename"]).name
            valid_time = (
                KNMIImporter.parse_valid_time(filename)
                or KNMIImporter._parse_iso(latest.get("created"))
            )

            say("knmi", f"Newest file: {filename} (valid {valid_time.isoformat() if valid_time else 'unknown'})")
            Model = get_model_class(dataset["target_model"])
            if valid_time and Model.objects.filter(date_time=valid_time).exists():
                say("knmi", "  already imported, nothing to download")
                return ImportResult(
                    "success",
                    f"Latest KNMI file ({filename}) is already imported; nothing to do.",
                )

            # Same headers, different endpoint: this returns a pre-signed URL.
            link = requests.get(
                f"{files_url}/{quote(filename)}/url",
                headers=headers,
                timeout=KNMIImporter.LIST_TIMEOUT,
            )
            link.raise_for_status()
            download_url = link.json()["temporaryDownloadUrl"]

            target_dir = Path(settings.MEDIA_ROOT) / "imports" / "knmi"
            target_dir.mkdir(parents=True, exist_ok=True)
            raw_path = target_dir / filename
            # The pre-signed URL carries its own authorisation; sending the API key there is unnecessary.
            with requests.get(download_url, stream=True, timeout=KNMIImporter.DOWNLOAD_TIMEOUT) as download:
                download.raise_for_status()
                with open(raw_path, "wb") as fh:
                    for chunk in download.iter_content(chunk_size=1024 * 1024):
                        fh.write(chunk)
            say("knmi", f"  downloaded {raw_path.stat().st_size / 1e6:.1f} MB; converting to a GeoTIFF "
                        f"in EPSG:{coordinate_system} ...")

            tif_path = raw_path.with_suffix(".tif")
            note = KNMIImporter.to_geotiff(str(raw_path), str(tif_path))

            ok, message = load_raster_into_target_model(
                str(tif_path), dataset, acquisition_date=valid_time
            )
            if not ok:
                return ImportResult("error", message, file_path=str(tif_path))
            if note:
                message += f" (used {note})"
            return ImportResult("success", f"{filename}: {message}", records_created=1, file_path=str(tif_path))

        except requests.RequestException as e:
            return ImportResult("error", f"KNMI request failed: {e}")
        except Exception as e:
            logger.exception(f"KNMI import error for {dataset['key']}")
            say("ERROR", f"KNMI import error for {dataset['key']} (traceback above)")
            return ImportResult("error", f"KNMI import failed: {e}")


class OSMImporter:
    """
    Import handler for OpenStreetMap through the Overpass API.

    The Overpass JSON is converted to GeoJSON features (to_geojson_features)
    and imported by _import_geojson_features, like WFS and OGC API data.
    Each catalog entry names its Overpass statements ("osm_query"); the bbox
    and the output mode are added here, from the target model: point models
    get `out center` (ways and relations collapsed to a point by Overpass),
    the others `out geom` (full member geometries, rings assembled below).
    """

    USER_AGENT = "CrossTwin digital twin importer"
    TIMEOUT_S = 5000

    _NUMBER = re.compile(r"-?\d+(?:[.,]\d+)?")

    @staticmethod
    def build_query(dataset: Dict, bbox: list, as_points: bool) -> str:
        """Overpass QL for `dataset` inside bbox [west, south, east, north] (WGS84)."""
        west, south, east, north = bbox
        statements = "\n".join(f"  {s};" for s in dataset["osm_query"])
        output = "out center tags;" if as_points else "out geom;"
        return (
            f"[out:json][timeout:{OSMImporter.TIMEOUT_S}]"
            f"[bbox:{south},{west},{north},{east}];\n"
            f"(\n{statements}\n);\n{output}"
        )

    @staticmethod
    def parse_number(value) -> Optional[float]:
        """Leading number of an OSM tag value: '12 m' -> 12.0, '7,5' -> 7.5, '40 ft' -> 12.192."""
        if value is None:
            return None
        text = str(value)
        match = OSMImporter._NUMBER.search(text)
        if not match:
            return None
        number = float(match.group().replace(",", "."))
        if "ft" in text or "'" in text:
            number *= 0.3048
        return number

    @staticmethod
    def _ring_or_line(coords: List[list]) -> Optional[Dict]:
        if len(coords) >= 4 and coords[0] == coords[-1]:
            return {"type": "Polygon", "coordinates": [coords]}
        if len(coords) >= 2:
            return {"type": "LineString", "coordinates": coords}
        return None

    @staticmethod
    def _relation_polygon(element: Dict) -> Optional[Dict]:
        """
        (Multi)polygon of a multipolygon relation from its member ways.
        A ring may be split over several ways, so the member lines are noded
        and polygonized rather than read one way per ring; inner rings are
        then cut out of the outer area.
        """
        from shapely.geometry import LineString, mapping
        from shapely.ops import polygonize, unary_union

        lines = {"outer": [], "inner": []}
        for member in element.get("members", []):
            coords = [(p["lon"], p["lat"]) for p in member.get("geometry") or [] if p]
            if member.get("type") != "way" or len(coords) < 2:
                continue
            lines["inner" if member.get("role") == "inner" else "outer"].append(LineString(coords))
        if not lines["outer"]:
            return None
        outer = unary_union(list(polygonize(unary_union(lines["outer"]))))
        if lines["inner"]:
            outer = outer.difference(unary_union(list(polygonize(unary_union(lines["inner"])))))
        if outer.is_empty or outer.geom_type not in ("Polygon", "MultiPolygon"):
            return None
        return mapping(outer)

    @staticmethod
    def element_geometry(element: Dict) -> Optional[Dict]:
        """GeoJSON geometry of one Overpass element (out center or out geom)."""
        if element["type"] == "node":
            return {"type": "Point", "coordinates": [element["lon"], element["lat"]]}
        if "center" in element:
            center = element["center"]
            return {"type": "Point", "coordinates": [center["lon"], center["lat"]]}
        if element["type"] == "way":
            return OSMImporter._ring_or_line([[p["lon"], p["lat"]] for p in element.get("geometry", [])])
        if element["type"] == "relation" and element.get("tags", {}).get("type") in ("multipolygon", "boundary"):
            return OSMImporter._relation_polygon(element)
        return None

    @staticmethod
    def to_geojson_features(elements: List[Dict], dataset: Dict, polygons_only: bool = False) -> List[Dict]:
        """
        Overpass elements -> GeoJSON features whose properties are the OSM
        tags plus the synthesized osm_id / osm_name / osm_class / osm_subtype
        (see the OpenStreetMap block of FIELD_MAPPINGS). Elements without a
        usable geometry, or without a class when the entry defines
        "osm_classes", are dropped.
        """
        classes = dataset.get("osm_classes")
        subtype_tags = dataset.get("osm_subtype_tags", [])
        label = dataset.get("feature_label", "Feature")
        features = []
        for element in elements:
            geometry = OSMImporter.element_geometry(element)
            if geometry is None:
                continue
            if polygons_only and geometry["type"] not in ("Polygon", "MultiPolygon"):
                continue
            tags = element.get("tags", {})
            osm_id = f"osm:{element['type']}/{element['id']}"
            props = dict(tags)
            props["osm_id"] = osm_id
            props["osm_name"] = (tags.get("name") or f"{label} {osm_id}")[:100]
            if classes:
                props["osm_class"] = next(
                    (classes[tag][tags[tag]] for tag in classes if tags.get(tag) in classes[tag]), None)
                if props["osm_class"] is None:
                    continue
            props["osm_subtype"] = next((tags[t] for t in subtype_tags if tags.get(t)), None)
            features.append({"type": "Feature", "properties": props, "geometry": geometry})
        return features

    @staticmethod
    def _coerce_numbers(features: List[Dict], Model, mapping: Dict) -> None:
        """OSM tags are strings ('12 m'); give numeric model fields a number, or drop the tag."""
        numeric = {
            prop for prop, field in mapping.items()
            if not prop.startswith("__")
            and Model._meta.get_field(field).get_internal_type()
            in ("FloatField", "IntegerField", "BigIntegerField", "PositiveIntegerField", "DecimalField")
        }
        for feat in features:
            props = feat["properties"]
            for prop in numeric & props.keys():
                props[prop] = OSMImporter.parse_number(props[prop])

    # Statuses that mean "this instance can't serve now", not "bad query":
    # the next instance is tried.
    TRANSIENT_STATUS = (429, 502, 503, 504)
    # Pauses (s) between rounds over all instances when none answered: 5 + 15 + 30 s at most.
    RETRY_WAITS_S = (5, 15, 30)

    @staticmethod
    def instances(dataset: Dict) -> List[str]:
        """OVERPASS_URL (else the catalog URL), then OVERPASS_MIRRORS, without duplicates."""
        urls = [getattr(settings, "OVERPASS_URL", None) or dataset["url"]]
        urls += list(getattr(settings, "OVERPASS_MIRRORS", []) or [])
        return list(dict.fromkeys(urls))

    @staticmethod
    def _post(query: str, dataset: Dict):
        """
        POST the query to each Overpass instance in turn until one answers.
        Returns the response, or an ImportResult error when every instance
        failed with a transient status or could not be reached.
        """
        failures = []
        too_big = False
        # The public servers answer 502/503/429 when all their workers are busy and ask clients
        # to back off and retry: every round that no instance answers is followed by a longer pause.
        for pause in (0, *OSMImporter.RETRY_WAITS_S):
            if pause:
                say("osm", f"Every Overpass instance is busy, waiting {pause} s before trying again")
                time.sleep(pause)
            failures = []
            for url in OSMImporter.instances(dataset):
                logger.info(f"Fetching Overpass: {url} dataset={dataset['key']}")
                say("osm", f"Fetching Overpass: {url} dataset={dataset['key']}")
                try:
                    response = requests.post(
                        url, data={"data": query},
                        headers={"User-Agent": OSMImporter.USER_AGENT},
                        timeout=OSMImporter.TIMEOUT_S + 30,
                    )
                except (requests.ConnectionError, requests.Timeout) as e:
                    failures.append(f"{url}: {type(e).__name__}")
                    too_big = too_big or isinstance(e, requests.Timeout)
                    say("osm", f"Overpass {url} unreachable ({type(e).__name__}), trying the next instance")
                    continue
                if response.status_code in OSMImporter.TRANSIENT_STATUS:
                    failures.append(f"{url}: HTTP {response.status_code}")
                    too_big = too_big or response.status_code == 504
                    say("osm", f"Overpass {url} answered HTTP {response.status_code}, trying the next instance")
                    continue
                response.raise_for_status()
                return response
        result = ImportResult(
            "error",
            "No Overpass server could answer (" + "; ".join(failures) + "). "
            "They may be busy or rate limiting: try again later or a smaller area, "
            "or set OVERPASS_URL / OVERPASS_MIRRORS in .env.",
        )
        # A gateway timeout means the query was too heavy for the area: smaller tiles can help.
        # "At capacity" (502/503/429) is the server's load, which more requests only worsen.
        result.try_smaller_area = too_big
        return result

    # When no instance can answer for an area (gateway timeouts, or Overpass's own
    # "runtime error"), the area is cut into four tiles and each is tried on its own,
    # down to SPLIT_DEPTH levels (4 ** SPLIT_DEPTH tiles at most) and never below
    # MIN_TILE_DEG degrees. The first tile that still fails ends the import with its
    # error, so a hopeless area costs one request chain, not all the tiles.
    SPLIT_DEPTH = 2
    MIN_TILE_DEG = 0.01

    @staticmethod
    def _run(dataset: Dict, bbox: list, as_points: bool):
        """(elements, None), or (None, ImportResult error) when the area could not be fetched whole."""
        response = OSMImporter._post(OSMImporter.build_query(dataset, bbox, as_points), dataset)
        if isinstance(response, ImportResult):
            return None, response
        body = response.json()
        # Overpass reports a timeout or memory limit with HTTP 200 and a
        # "remark", returning whatever it had collected so far.
        remark = body.get("remark") or ""
        if "runtime error" in remark:
            return None, ImportResult("error", f"Overpass query failed ({remark.strip()}). Try a smaller area.")
        return body.get("elements", []), None

    @staticmethod
    def _merge_geometry(kept: Dict, other: Dict) -> None:
        """Fill the null positions of kept's way / relation geometry from the same element of another tile."""
        for a, b in ((kept, other), *zip(kept.get("members", []), other.get("members", []))):
            ga, gb = a.get("geometry"), b.get("geometry")
            if ga and gb and len(ga) == len(gb):
                a["geometry"] = [x or y for x, y in zip(ga, gb)]

    @staticmethod
    def fetch_elements(dataset: Dict, bbox: list, as_points: bool, depth: int = 0):
        """
        Overpass elements of the dataset inside bbox [west, south, east, north] (WGS84):
        (elements, None) or (None, ImportResult error). Falls back to tiles as described above;
        an element met in several tiles (a way across a tile edge) is kept once.
        """
        elements, error = OSMImporter._run(dataset, bbox, as_points)
        if error is None:
            return elements, None
        west, south, east, north = bbox
        if (depth >= OSMImporter.SPLIT_DEPTH or min(east - west, north - south) / 2 < OSMImporter.MIN_TILE_DEG
                or not getattr(error, "try_smaller_area", True)):
            return None, error
        say("osm", f"{dataset['key']}: no answer for the whole area, retrying as 4 tiles (level {depth + 1})")
        mid_x, mid_y = (west + east) / 2, (south + north) / 2
        merged = {}
        for tile in ([west, south, mid_x, mid_y], [mid_x, south, east, mid_y],
                     [west, mid_y, mid_x, north], [mid_x, mid_y, east, north]):
            part, tile_error = OSMImporter.fetch_elements(dataset, tile, as_points, depth + 1)
            if tile_error is not None:
                return None, tile_error
            for element in part:
                key = (element["type"], element["id"])
                if key in merged:
                    OSMImporter._merge_geometry(merged[key], element)
                else:
                    merged[key] = element
        return list(merged.values()), None

    @staticmethod
    def fetch(dataset: Dict, bbox: list) -> ImportResult:
        """
        Run the dataset's Overpass query over bbox [west, south, east, north]
        (WGS84) and import the result into dataset['target_model'].
        """
        dataset_key = dataset["key"]
        try:
            mapping = FIELD_MAPPINGS.get(dataset_key)
            if not mapping:
                return ImportResult("error", f"No field mapping defined for {dataset_key}")
            try:
                Model = get_model_class(dataset["target_model"])
            except ValueError as e:
                return ImportResult("error", str(e))

            geom_type = Model._meta.get_field(mapping.get("__geometry__", "geom")).geom_type
            as_points = geom_type in ("POINT", "MULTIPOINT")
            elements, error = OSMImporter.fetch_elements(dataset, bbox, as_points)
            if error is not None:
                return error

            features = OSMImporter.to_geojson_features(
                elements, dataset,
                polygons_only=geom_type in ("POLYGON", "MULTIPOLYGON"),
            )
            logger.info(f"Fetched {len(features)} feature(s) for {dataset_key}")
            say("osm", f"Overpass returned {len(elements)} OSM element(s) -> "
                       f"{len(features)} feature(s) kept for {dataset_key}")
            if not features:
                return ImportResult("success", "No features found in the specified area.", 0)

            OSMImporter._coerce_numbers(features, Model, mapping)
            try:
                created_count, updated_count, errors = _import_geojson_features(features, dataset, Model, mapping)
            except _ImportBlocked as e:
                return ImportResult("error", str(e))

            msg_parts = []
            if created_count:
                msg_parts.append(f"created {created_count}")
            if updated_count:
                msg_parts.append(f"updated {updated_count}")
            msg = f"Imported {len(features)} OpenStreetMap features: " + ", ".join(msg_parts) + "."
            if errors:
                msg += f" ({len(errors)} errors)"
                logger.warning(f"Import errors for {dataset_key}: {errors[:5]}")
                say("WARNING", f"Import errors for {dataset_key}: {errors[:5]}")
            return ImportResult("success", msg, created_count, updated_count)

        except requests.RequestException as e:
            return ImportResult("error", f"Overpass request failed: {e}")
        except Exception as e:
            logger.exception(f"Overpass import error for {dataset_key}")
            say("ERROR", f"Overpass import error for {dataset_key} (traceback above)")
            return ImportResult("error", f"Import failed: {e}")


def import_dataset(
    dataset_key: str,
    bbox: Optional[list] = None,
    date_from: str = None,
    date_to: str = None,
    openeo_client_id: str = None,
    openeo_client_secret: str = None,
) -> ImportResult:
    """
    Main dispatcher for importing a dataset.

    Args:
        dataset_key: Key from EXTERNAL_DATA_CATALOG
        bbox: Bounding box [xmin, ymin, xmax, ymax]
        date_from: Start date for temporal datasets
        date_to: End date for temporal datasets
        openeo_client_id: CDSE OIDC client id (for Sentinel-2 openEO datasets)
        openeo_client_secret: CDSE OIDC client secret (for Sentinel-2 openEO datasets)

    Returns:
        ImportResult with status and details
    """
    if dataset_key not in CATALOG_BY_KEY:
        return ImportResult("error", f"Unknown dataset: {dataset_key}")
    
    dataset = CATALOG_BY_KEY[dataset_key]
    
    # Check if enabled
    if not dataset.get("enabled", True):
        say("fetch", f"{dataset_key}: skipped, the dataset is not enabled yet")
        return ImportResult("skipped", "Dataset is not yet enabled.")

    # Check bbox requirement
    if dataset.get("requires_bbox") and not bbox:
        say("fetch", f"{dataset_key}: skipped, it needs an area (bbox) and none was given")
        return ImportResult("skipped", "This dataset requires a bounding box.")

    # Initialize GEE if needed
    if dataset["source"] == "gee" and not GEEAuthManager.is_initialized():
        say("gee", "Initializing Google Earth Engine ...")
        success, msg = GEEAuthManager.initialize(getattr(settings, "GEE_PROJECT_ID", None))
        if not success:
            say("ERROR", f"Earth Engine: {msg}")
            return ImportResult("error", msg)

    # Dispatch based on source and format
    source = dataset["source"]
    fmt = dataset.get("format", "wfs")

    say("fetch", f"{dataset_key}: source={source}, format={fmt}, bbox={bbox or '-'}, "
                 f"dates={date_from or '-'} .. {date_to or '-'}")
    if source in ("pdok", "rivm", "bodemdata", "kea", "bij12") or (source == "CBS" and fmt == "wfs"):

        if fmt == "wfs":
            return PDOKImporter.fetch_wfs(dataset, bbox)
        elif fmt == "wcs":
            return PDOKImporter.fetch_wcs(dataset, bbox)
        elif fmt == "wms":
            return PDOKImporter.register_wms(dataset)
        elif fmt == "atom":
            return PDOKImporter.fetch_atom(dataset, bbox)
        elif fmt == "ogc_api":
            return PDOKImporter.fetch_ogc_features(dataset, bbox)

    elif source == "CBS" and fmt == "odata":
        return CBSImporter.fetch(dataset, date_from, date_to, bbox)

    elif source == "CBS" and fmt == "odata_buurt":
        from . import cbs_woz
        return cbs_woz.fetch(dataset, bbox)

    elif source == "CBS" and fmt == "odata_income_classes":
        from . import cbs_income_classes
        return cbs_income_classes.fetch(dataset, bbox)

    elif source == "CBS" and fmt == "odata_buurt_income":
        from . import cbs_income
        return cbs_income.fetch(dataset, bbox)

    elif source == "CBS" and fmt == "odata_woonlasten":
        from . import cbs_woonlasten
        return cbs_woonlasten.fetch(dataset, bbox)

    elif source == "CBS" and fmt == "odata_hpi":
        from . import cbs_hpi
        return cbs_hpi.fetch(dataset, bbox)

    elif source == "pararius" and fmt == "flourish":
        from . import pararius_rent
        return pararius_rent.fetch(dataset, bbox)

    elif source == "dnb" and fmt == "dnb_json":
        from . import dnb_mortgage
        return dnb_mortgage.fetch(dataset, bbox)

    elif source == "sentinel2":
        if fmt == "wcs":
            return Sentinel2Importer.fetch_wcs(dataset, bbox)
        elif fmt == "openeo":
            return Sentinel2Importer.fetch_openeo(
                dataset, bbox, date_from, date_to, openeo_client_id, openeo_client_secret
            )
        elif fmt == "wms":
            return Sentinel2Importer.register_wms(dataset)
    
    elif source == "gee":
        return GEEImporter.export_raster(dataset, bbox, date_from, date_to)

    elif source == "knmi":
        if fmt == "wms":
            return register_wms_layer(dataset)
        if fmt == "daily":
            return KNMIImporter.fetch_daily(dataset, bbox, date_from, date_to)
        return KNMIImporter.fetch_latest(dataset)

    elif source == "osm" and fmt == "overpass":
        return OSMImporter.fetch(dataset, bbox)

    elif source == "osm" and fmt == "overpass_network":
        from . import osm_network
        return osm_network.fetch(dataset, bbox)

    return ImportResult("error on EXTERNAL_DATA", f"No handler for source={source}, format={fmt}")
