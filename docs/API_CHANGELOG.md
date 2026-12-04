# API changelog and deprecation policy (`/ogc/v1`)

The public API is `/ogc/v1` (OGC API: Features, Records, Processes, Tiles; `docs/claude/ogc-api.md`). The map's own `/map/*` endpoints are internal plumbing and are not versioned or covered here (`docs/claude/api-routes.md`). The version is `ogcapi/config.py::API_VERSION`; it is sent as the `API-Version` header and is the `info.version` of `/ogc/v1/openapi`.

## Policy

Follows the NL API Strategie, section 4 (Versioning).

- **Semantic versioning.** Major = backward-incompatible (new path prefix `/v2`); minor = backward-compatible additions; patch = fixes. Only the major version is in the URL.
- **Deprecate before removing.** A deprecated endpoint or version stays up for **6 months, never more than 1 year**, with **at most two major versions** live at once.
- **Announce it actively (API-21).** Add an entry to `ogcapi/deprecations.py::DEPRECATIONS`: every response of that path then carries `Warning: 299 <endpoint> "<text> Removal on <date>."`, plus `Sunset: <HTTP-date>` (RFC 8594) and `Link: <successor>; rel="successor-version"`. Also record it below under "Deprecated" with the removal date, the migration path and the contact.
- **Security fixes** may tighten access without the deprecation period; they are listed under "Security".
- Every API-visible change gets a line here in the same commit, and `API_VERSION` moves with it.

Nothing is deprecated at the moment.

## 1.1.0 (December 2026)

Additive; hardening against the NL API Strategie (docs/claude/ogc-api.md, "Decisions").

**Added**
- CORS for `/ogc/*` (`OGC_API_CORS_ORIGINS`, default `*`, no credentials) with preflight.
- `Accept-Crs` request header on `/items` (`EPSG:4326|3857|4258|28992`, `CRS84`); a CRS outside the list answers 406. `crs=` still wins. A request without either still gets CRS84.
- EPSG:4258 (ETRS89) in every collection's `crs` list.
- Weak `ETag` + `Cache-Control: no-cache` on GET/HEAD, `304 Not Modified` for `If-None-Match`; `Vary: Accept, Accept-Crs`.
- `API-Version` header on every answer, errors included.
- Rate limits per client address: 30 requests/minute for the open what-if executions, 600/minute for everything else (`OGC_API_RATE_PROCESSES`, `OGC_API_RATE_DEFAULT`; staff exempt). Headers `X-Rate-Limit-Limit`, `X-Rate-Limit-Remaining`, `X-Rate-Limit-Reset` (seconds left in the window); `429 Too Many Requests` with `Retry-After`.
- Bearer tokens for scripts of staff users: `Authorization: Bearer <token>` (header only), issued with `manage.py ogc_token create`. A token needs no session and no CSRF token.
- OpenAPI: `securitySchemes` (`sessionCookie`, `csrfToken`, `bearerAuth`) on the write processes and `/jobs`, `API-Version` header, `/TileMatrixSets`.

**Changed**
- Unknown `/ogc/v1/...` paths answer an OGC exception (`{"code","description"}`, 404), no longer an HTML page.
- The 401 for a missing login now also mentions the bearer token.

**Fixed**
- `openapi.json` had about 1,100 broken `$ref` URLs (a backslash from a Windows path join).

**Security**
- `GET /jobs`, `/jobs/{id}` and `/jobs/{id}/results` are staff-only (a job stores its inputs and the submitting user). Before, anyone could read them. Clients that polled a job anonymously must authenticate (session or token).

## 1.0.0

First publication: Common, Features (Part 1 and 2, CRS84 default, EPSG:28992/4326/3857), Records (catalogue), Processes (open what-ifs, staff-only async writers), Tiles (vector MVT).
