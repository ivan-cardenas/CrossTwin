"""
Zonal statistics of a raster over the PC6 postcode areas of the hedonic price model: the variability of the landscape.

The digital surface model (DSM, physicalEnv.DigitalSurfaceModel) holds the height of everything above sea level, ground,
buildings and trees. Its standard deviation inside a postcode area is high where tall and low surfaces alternate (a
mix of building heights, open space, trees) and low where the surface is uniformly flat or uniformly built. It is an
area attribute of the price model (control chain.DSM_SD): a dwelling takes the value of its own PC6 area.

* The statistic is the population standard deviation of the valid DSM cells whose centre lies inside the area
  (rasterio.mask with all_touched=False). It is expressed in the unit of the DSM, metres.
* An area with fewer than MIN_DSM_CELLS valid cells, or outside the raster, has no value (the model then takes the
  fit's mean of the control, or drops the control when under 80 % of the areas have it).
* The result is stored on housing.PostcodePrice with the surface model it comes from (provider, year, acquisition
  date) and the method string, so a number can be traced and recomputed. It is recomputed when the newest surface
  model changes, never otherwise.

Heavy libraries are imported inside the functions. The statistic is an association input, not a causal measure: it
credits the price with everything that goes with an uneven surface (housing type, plot size, street trees).
"""
import logging
import os

logger = logging.getLogger(__name__)

DSM_METHOD = "population std of the DSM cells with centre inside the PC6 area (rasterio.mask, all_touched=False), min 100 cells (v1)"
MIN_DSM_CELLS = 100   # fewer valid cells than this (about 64 m2 at 0.8 m) are too few for a standard deviation of the area


def cell_std(values):
    """(population standard deviation, number of cells) of the finite values; (None, n) with fewer than MIN_DSM_CELLS of them."""
    import numpy as np

    values = np.asarray(values, dtype=float)
    values = values[np.isfinite(values)]
    if len(values) < MIN_DSM_CELLS:
        return None, int(len(values))
    return float(values.std()), int(len(values))


def zonal_std(raster_path, geometries, srid):
    """
    [(std or None, cells)] of the DSM at `raster_path` for each geometry (shapely or GEOS, in EPSG `srid`), in order.
    A geometry outside the raster, or with too few valid cells, gives (None, cells).
    """
    import rasterio
    import rasterio.mask
    from rasterio.warp import transform_geom
    from shapely.geometry import box, shape

    out = []
    with rasterio.open(raster_path) as src:
        crs_epsg = src.crs.to_epsg() if src.crs else None
        extent = box(*src.bounds)
        for geometry in geometries:
            geo = geometry.__geo_interface__ if hasattr(geometry, "__geo_interface__") else geometry.geojson
            if isinstance(geo, str):
                import json

                geo = json.loads(geo)
            if crs_epsg != srid:
                geo = transform_geom(f"EPSG:{srid}", src.crs, geo)
            if not extent.intersects(shape(geo)):
                out.append((None, 0))
                continue
            try:
                cells, _ = rasterio.mask.mask(src, [geo], crop=True, all_touched=False, filled=False, indexes=1)
            except ValueError:   # the area lies between two cell centres: no cell
                out.append((None, 0))
                continue
            out.append(cell_std(cells.compressed()))
    return out


def surface_models():
    """The measured surface models that have a readable raster file, newest first (physicalEnv.DigitalSurfaceModel)."""
    from physicalEnv.models import DigitalSurfaceModel

    rows = DigitalSurfaceModel.objects.exclude(cog_path__isnull=True).exclude(cog_path="").order_by("-year", "-date", "-pk")
    return [row for row in rows if os.path.exists(row.cog_path)]


def source_label(model):
    """Provider, year and acquisition date of a surface model: what a stored value is traced to."""
    date = model.date.date().isoformat() if model.date else "no date"
    return f"{model.source or 'DSM'} {model.year}, {date}, {os.path.basename(model.cog_path)}"[:150]


def refresh_dsm_variability(rows, overwrite=False):
    """
    Write dsmSd_m, dsmCells, dsmSource and dsmMethod on the housing.PostcodePrice `rows` from the newest surface model
    that covers each area. A row already computed from the newest surface model is kept unless `overwrite`. Rows are
    saved with bulk_update (no signals). Returns the number of rows that now carry a value. Without a surface model nothing changes.
    """
    from housing.models import PostcodePrice

    models = surface_models()
    if not models:
        logger.info("No digital surface model file: the DSM variability of the postcode areas is not computed")
        return 0
    newest = source_label(models[0])
    todo = [r for r in rows if r.geom is not None and (overwrite or r.dsmSource != newest or r.dsmMethod != DSM_METHOD)]
    pending = list(todo)
    for model in models:
        if not pending:
            break
        label = source_label(model)
        results = zonal_std(model.cog_path, [r.geom for r in pending], pending[0].geom.srid)
        left = []
        for row, (std, cells) in zip(pending, results):
            if std is None:
                left.append(row)
                continue
            row.dsmSd_m, row.dsmCells, row.dsmSource, row.dsmMethod = round(std, 4), cells, label, DSM_METHOD
        pending = left
    for row in pending:   # no surface model covers the area: no value, stamped so it is not recomputed until the surface model changes
        row.dsmSd_m, row.dsmCells, row.dsmSource, row.dsmMethod = None, 0, newest, DSM_METHOD
    if todo:
        PostcodePrice.objects.bulk_update(todo, ["dsmSd_m", "dsmCells", "dsmSource", "dsmMethod"], batch_size=1000)
    return sum(1 for r in rows if r.dsmSd_m is not None)
