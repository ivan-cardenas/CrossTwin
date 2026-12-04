"""
The map's SVF tool (core/static/js/SvfTool.js): sky-view factor for the area in view.

    GET  /physicalEnv/svf/info/?bbox=w,s,e,n[&radius=&resolution=]
         -> the DSM covering the view, the grid it would compute, and the
            stored SVF rows that already cover the view (Recalculate)
    POST /physicalEnv/svf/calculate/  bbox, [radius, resolution]
         -> computes and stores one SkyViewFactor over the view; returns its
            layer-catalog entry and the ids of the rows it replaced

Calculating writes a raster, so it is staff only, like map editing and the
LST tool. Synchronous: a few seconds for a neighbourhood at 0.5 m, up to about
a minute at the MAX_CELLS limit.
"""
import logging

from django.http import JsonResponse
from django.views.decorators.http import require_GET, require_POST
from core.http import problem

logger = logging.getLogger(__name__)

MIN_RADIUS_M = 5.0
MAX_RADIUS_M = 300.0
MIN_RESOLUTION_M = 0.25
MAX_RESOLUTION_M = 50.0


class BadRequest(ValueError):
    pass


def _bbox(value):
    try:
        west, south, east, north = (float(v) for v in (value or "").split(","))
    except ValueError:
        raise BadRequest("bbox must be west,south,east,north in degrees.") from None
    if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
        raise BadRequest("bbox is not a valid west,south,east,north box.")
    return [west, south, east, north]


def _number(data, name, default, low, high, unit="m"):
    raw = data.get(name)
    if raw in (None, ""):
        return default
    try:
        value = float(raw)
    except ValueError:
        raise BadRequest(f"{name} must be a number of metres.") from None
    if not low <= value <= high:
        raise BadRequest(f"{name} must be between {low:g} and {high:g} {unit}.")
    return value


def _params(data):
    from .calculations.svf import DEFAULT_RADIUS_M

    return {
        "bbox_wgs84": _bbox(data.get("bbox")),
        "radius_m": _number(data, "radius", DEFAULT_RADIUS_M, MIN_RADIUS_M, MAX_RADIUS_M),
        # Empty = the DSM's own cell size.
        "resolution": _number(data, "resolution", None, MIN_RESOLUTION_M, MAX_RESOLUTION_M),
    }


def _error(message, status=400):
    return problem(status, message)


def _dsm_json(dsm):
    return {"id": dsm.pk, "label": str(dsm), "source": dsm.source, "year": dsm.year}


def _existing_json(record):
    return {
        "id": record.pk,
        "date": record.date_time.isoformat() if record.date_time else None,
        "method": record.measurement_method,
        "resolution": record.resolution,
    }


def _run(view):
    """Map the tool's expected failures to 400 and anything else to 502."""
    from .calculations.svf import SVFError

    try:
        return view()
    except (BadRequest, SVFError) as e:
        return _error(str(e))
    except Exception as e:
        logger.exception("SVF tool failed")
        return _error(f"SVF calculation failed: {e}", status=502)


@require_GET
def svf_info(request):
    def view():
        from .calculations import svf

        p = _params(request.GET)
        plan = svf.plan(svf.wgs84_to_storage(p["bbox_wgs84"]),
                        radius_m=p["radius_m"], resolution=p["resolution"])
        existing = svf.existing_svf(plan["dsm"], plan["covered"], cell=plan["cell"])
        return JsonResponse({
            "dsm": _dsm_json(plan["dsm"]),
            "coverage": plan["coverage"],
            "grid": {"width": plan["width"], "height": plan["height"], "resolution": plan["cell"]},
            "radius_m": plan["radius_m"],
            "read_cells": plan["read_cells"],
            "max_cells": svf.MAX_CELLS,
            "existing": [_existing_json(r) for r in existing[:5]],
            "can_calculate": request.user.is_staff,
        })

    return _run(view)


def svf_calculate_payload(data):
    """
    Calculate and store the SVF of the view in `data` (bbox, radius, resolution; any mapping with
    .get) and return the tool's JSON body. Raises BadRequest / SVFError for a bad request. Shared by
    svf_calculate and the staff-only OGC process (ogcapi/processes/write.py).
    """
    from mainMap.views import raster_layer_entry

    from .calculations.svf import calculate_svf

    result = calculate_svf(**_params(data))
    record = result.record
    return {
        "id": record.pk,
        "model": record._meta.label,
        "layer": raster_layer_entry(record) if record.cog_path else None,
        "replaced": result.replaced,
        "dsm": _dsm_json(result.dsm),
        "grid": {"width": result.width, "height": result.height, "resolution": result.cell},
        "radius_m": result.radius_m,
        "stats": {"min": result.min, "max": result.max, "mean": result.mean},
        "valid_fraction": result.valid_fraction,
    }


@require_POST
def svf_calculate(request):
    if not request.user.is_staff:
        return _error("Log in as a staff user (at /admin/) to calculate the SVF.", status=403)
    return _run(lambda: JsonResponse(svf_calculate_payload(request.POST)))


@require_GET
def dsm_edited_status(request):
    """
    GET /physicalEnv/dsm/edited/status/ -> {"busy": bool}: whether map edits
    are still being written into the edited DSM COG (physicalEnv/calculations/dsm_edited.py,
    a background thread). The map reloads the DSM tiles once it reads false.
    """
    from .calculations.dsm_edited import busy

    return JsonResponse({"busy": busy()})
