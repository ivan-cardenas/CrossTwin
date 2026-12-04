import os

# The PostGIS installer sets PROJ_LIB/PROJ_DATA machine-wide to its own (older)
# proj.db, which breaks rasterio's bundled PROJ ("DATABASE.LAYOUT.VERSION.MINOR").
# Drop them before rasterio loads so it uses the PROJ data inside its wheel.
for _var in ("PROJ_LIB", "PROJ_DATA"):
    os.environ.pop(_var, None)

# GDAL settings for serving local COGs: don't list the cogs/ folder on every
# file open (it looks for sidecar files), keep decoded blocks in a 512 MB cache.
os.environ.setdefault("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
os.environ.setdefault("GDAL_CACHEMAX", "512")

from titiler.core.factory import TilerFactory, TMSFactory
from titiler.core.dependencies import DatasetParams
from fastapi import FastAPI, Query
from rio_tiler.io import Reader
from rio_tiler.models import ImageData
import numpy as np
from starlette.middleware.cors import CORSMiddleware

from pathlib import Path
from urllib.parse import unquote, urlparse

from starlette.responses import JSONResponse

DEBUG = os.environ.get("DEBUG", "False").lower() == "true"

# Interactive docs and the OpenAPI document only in development: in production
# the tile service is an implementation detail behind the Django proxy.
app = FastAPI(
    title="Raster TiTiler",
    docs_url="/docs" if DEBUG else None,
    redoc_url="/redoc" if DEBUG else None,
    openapi_url="/openapi.json" if DEBUG else None,
)

# Tiles are public map data (NL API Strategie 3.7.2: a wildcard is acceptable for
# open APIs) but the service takes no credentials, so never allow them. Set
# TITILER_CORS_ORIGINS (comma-separated) to restrict it to the Django origin.
_cors_origins = [
    o.strip() for o in os.environ.get("TITILER_CORS_ORIGINS", "*").split(",") if o.strip()
] or ["*"]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "HEAD", "OPTIONS"],
    allow_headers=["*"],
)

# `?url=file://<path>` may only point into the COG export folder (core/rasterOperations.py::
# COG_DIRECTORY, <repo>/cogs) or the folders in TITILER_ALLOWED_ROOTS (os.pathsep-separated).
# Without this any client could make TiTiler open any raster file on the server.
_ALLOWED_ROOTS = [Path(__file__).resolve().parent / "cogs"] + [
    Path(p) for p in os.environ.get("TITILER_ALLOWED_ROOTS", "").split(os.pathsep) if p
]
_ALLOWED_ROOTS = [r.resolve() for r in _ALLOWED_ROOTS]


def _url_allowed(value: str) -> bool:
    parsed = urlparse(value)
    if parsed.scheme not in ("file", ""):
        return False  # http(s)/s3 sources would turn TiTiler into an open proxy
    raw = unquote(parsed.path if parsed.scheme == "file" else value)
    if len(raw) > 2 and raw[0] == "/" and raw[2] == ":":  # file:///C:/x -> C:/x
        raw = raw[1:]
    try:
        target = Path(raw).resolve()
    except (OSError, ValueError):
        return False
    return any(target == root or root in target.parents for root in _ALLOWED_ROOTS)


@app.middleware("http")
async def restrict_source_url(request, call_next):
    value = request.query_params.get("url")
    if value is not None and not _url_allowed(value):
        return JSONResponse({"detail": "Source url is outside the allowed raster folders."}, status_code=403)
    return await call_next(request)


@app.middleware("http")
async def cache_versioned_tiles(request, call_next):
    """
    Tile and info responses whose URL carries `v=` (the COG's mtime, added by
    core/views.py::get_raster_tiles) never change, so the browser may keep them;
    a rewritten COG gets a new `v` and thus new URLs. Unversioned ones are not cached.
    """
    response = await call_next(request)
    if response.status_code == 200 and "v" in request.query_params:
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    else:
        response.headers.setdefault("Cache-Control", "no-cache")
    return response


# Standard COG tiler for pre-exported files
cog = TilerFactory()
app.include_router(cog.router, prefix="/cog", tags=["COG"])

# OGC API - Tiles: the tile matrix sets the COG tiles are cut in (/tileMatrixSets,
# /tileMatrixSets/WebMercatorQuad, ...), linked from the catalogue's raster records.
app.include_router(TMSFactory().router, tags=["Tile matrix sets"])