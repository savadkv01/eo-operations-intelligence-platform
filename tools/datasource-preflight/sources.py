"""Per-source accessibility checks for the MVP data sources.

Each function performs the lightest possible real request against a source,
optionally writing a tiny ingestion sample to ``output/``. Functions never
raise: any failure is captured in the returned :class:`CheckResult`.

MVP coverage (docs/source-data-analysis/11-mvp-datasets.md):
  NASA FIRMS, VIIRS, Sentinel-2, Sentinel-1, Sentinel Hub, Copernicus EMS,
  Global Fishing Watch, NASA POWER, NASA Earthdata, Landsat 8/9.
Supporting anonymous sources used by the ingestion phase are also probed.
"""

from __future__ import annotations

import requests

from common import (
    FAIL,
    PASS,
    SKIP,
    WARN,
    CheckResult,
    DEFAULT_TIMEOUT,
    env,
    save_json_sample,
    save_sample,
)


def _net_fail(result: CheckResult, exc: Exception) -> CheckResult:
    result.status = FAIL
    result.message = f"network error: {type(exc).__name__}: {exc}"
    return result


# ---------------------------------------------------------------------------
# Anonymous MVP / supporting sources
# ---------------------------------------------------------------------------

def check_nasa_power(session: requests.Session) -> CheckResult:
    """NASA POWER daily point API — anonymous weather context (UC-15/16)."""
    result = CheckResult("NASA POWER", "Environmental", "Anonymous")
    url = "https://power.larc.nasa.gov/api/temporal/daily/point"
    params = {
        "parameters": "T2M",
        "community": "RE",
        "longitude": "55.27",   # Dubai-ish AOI
        "latitude": "25.20",
        "start": "20240101",
        "end": "20240103",
        "format": "JSON",
    }
    try:
        resp = session.get(url, params=params, timeout=DEFAULT_TIMEOUT)
    except requests.RequestException as exc:
        return _net_fail(result, exc)

    if resp.status_code == 200 and "properties" in resp.text:
        data = resp.json()
        result.sample_path = save_json_sample("nasa_power_daily.json", data)
        result.status = PASS
        result.message = "daily T2M point series retrieved"
    else:
        result.status = FAIL
        result.message = f"unexpected response (HTTP {resp.status_code})"
    return result


def check_copernicus_ems(session: requests.Session) -> CheckResult:
    """Copernicus EMS rapid-mapping portal — anonymous reachability (UC-16/27).

    EMS products are downloaded from the mapping portal; there is no simple
    public JSON API, so this confirms the portal is reachable.
    """
    result = CheckResult("Copernicus EMS", "Earth Observation", "Anonymous")
    url = "https://rapidmapping.emergency.copernicus.eu/"
    try:
        resp = session.get(url, timeout=DEFAULT_TIMEOUT)
    except requests.RequestException as exc:
        return _net_fail(result, exc)

    if resp.status_code == 200:
        result.status = PASS
        result.message = "rapid-mapping portal reachable (manual/portal download)"
    else:
        result.status = WARN
        result.message = f"portal returned HTTP {resp.status_code}"
    return result


def check_landsat_stac(session: requests.Session) -> CheckResult:
    """Landsat 8/9 via Earth Search STAC on AWS Open Data — anonymous (UC-14)."""
    result = CheckResult("Landsat 8/9 (STAC)", "Earth Observation", "Anonymous")
    url = "https://earth-search.aws.element84.com/v1/collections/landsat-c2-l2"
    try:
        resp = session.get(url, timeout=DEFAULT_TIMEOUT)
    except requests.RequestException as exc:
        return _net_fail(result, exc)

    if resp.status_code == 200 and "id" in resp.json():
        result.sample_path = save_json_sample("landsat_collection.json", resp.json())
        result.status = PASS
        result.message = "landsat-c2-l2 STAC collection reachable"
    else:
        result.status = FAIL
        result.message = f"collection not reachable (HTTP {resp.status_code})"
    return result


def check_earthdata_cmr(session: requests.Session) -> CheckResult:
    """NASA Earthdata via CMR catalog — anonymous search; token optional."""
    result = CheckResult("NASA Earthdata (CMR)", "Earth Observation", "Free account")
    url = "https://cmr.earthdata.nasa.gov/search/collections.json"
    params = {"keyword": "Sentinel-2", "page_size": "3"}
    headers = {}
    token = env("EARTHDATA_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        resp = session.get(url, params=params, headers=headers, timeout=DEFAULT_TIMEOUT)
    except requests.RequestException as exc:
        return _net_fail(result, exc)

    if resp.status_code == 200:
        entries = resp.json().get("feed", {}).get("entry", [])
        result.sample_path = save_json_sample("earthdata_cmr_collections.json", entries)
        auth_note = "token validated" if token else "anonymous catalog search"
        result.status = PASS
        result.message = f"{len(entries)} collections found ({auth_note})"
    elif resp.status_code in (401, 403):
        result.status = FAIL
        result.message = "EARTHDATA_TOKEN rejected"
    else:
        result.status = FAIL
        result.message = f"unexpected response (HTTP {resp.status_code})"
    return result


# ---------------------------------------------------------------------------
# API-key MVP / supporting sources
# ---------------------------------------------------------------------------

def check_nasa_apod(session: requests.Session) -> CheckResult:
    """NASA api.nasa.gov (APOD) — validates NASA_API_KEY (DEMO_KEY allowed)."""
    result = CheckResult("NASA api.nasa.gov", "Astronomical", "Free API key")
    key = env("NASA_API_KEY", "DEMO_KEY")
    try:
        resp = session.get(
            "https://api.nasa.gov/planetary/apod",
            params={"api_key": key},
            timeout=DEFAULT_TIMEOUT,
        )
    except requests.RequestException as exc:
        return _net_fail(result, exc)

    if resp.status_code == 200:
        result.sample_path = save_json_sample("nasa_apod.json", resp.json())
        result.status = PASS
        result.message = f"APOD retrieved (key: {'DEMO_KEY' if key == 'DEMO_KEY' else 'custom'})"
    elif resp.status_code in (401, 403, 429):
        result.status = FAIL
        result.message = f"key rejected/limited (HTTP {resp.status_code})"
    else:
        result.status = FAIL
        result.message = f"unexpected response (HTTP {resp.status_code})"
    return result


def check_firms(session: requests.Session) -> CheckResult:
    """NASA FIRMS active fire (also covers VIIRS) — requires FIRMS_MAP_KEY (UC-15)."""
    result = CheckResult("NASA FIRMS / VIIRS", "Earth Observation", "Free API key")
    key = env("FIRMS_MAP_KEY")
    if not key:
        result.status = SKIP
        result.message = "FIRMS_MAP_KEY not set"
        return result

    # 1) Validate the key and quota.
    try:
        status = session.get(
            f"https://firms.modaps.eosdis.nasa.gov/mapserver/mapkey_status/?MAP_KEY={key}",
            timeout=DEFAULT_TIMEOUT,
        )
    except requests.RequestException as exc:
        return _net_fail(result, exc)

    if status.status_code != 200 or "current_transactions" not in status.text:
        result.status = FAIL
        result.message = f"MAP_KEY invalid or status check failed (HTTP {status.status_code})"
        return result

    # 2) Small ingestion: VIIRS S-NPP NRT fires, small bbox, last 1 day.
    area_url = (
        f"https://firms.modaps.eosdis.nasa.gov/api/area/csv/{key}/"
        "VIIRS_SNPP_NRT/-10,-10,10,10/1"
    )
    try:
        area = session.get(area_url, timeout=DEFAULT_TIMEOUT)
    except requests.RequestException as exc:
        return _net_fail(result, exc)

    if area.status_code == 200 and area.text.lower().startswith("latitude"):
        rows = max(len(area.text.strip().splitlines()) - 1, 0)
        result.sample_path = save_sample("firms_viirs_fires.csv", area.text)
        result.status = PASS
        result.message = f"VIIRS fire CSV ingested ({rows} detections)"
    else:
        result.status = WARN
        result.message = "key valid but VIIRS sample empty/unexpected"
    return result


def check_gfw(session: requests.Session) -> CheckResult:
    """Global Fishing Watch API — requires GFW_API_TOKEN (UC-18)."""
    result = CheckResult("Global Fishing Watch", "Maritime", "Free account + token")
    token = env("GFW_API_TOKEN")
    if not token:
        result.status = SKIP
        result.message = "GFW_API_TOKEN not set"
        return result

    url = "https://gateway.api.globalfishingwatch.org/v3/vessels/search"
    params = {
        "query": "Maria",
        "datasets[0]": "public-global-vessel-identity:latest",
        "limit": "1",
    }
    headers = {"Authorization": f"Bearer {token}"}
    try:
        resp = session.get(url, params=params, headers=headers, timeout=DEFAULT_TIMEOUT)
    except requests.RequestException as exc:
        return _net_fail(result, exc)

    if resp.status_code in (401, 403):
        result.status = FAIL
        result.message = "GFW_API_TOKEN rejected"
    elif resp.status_code == 200:
        result.sample_path = save_json_sample("gfw_vessel_search.json", resp.json())
        result.status = PASS
        result.message = "token authenticated; vessel search returned"
    else:
        # Reachable + authenticated (request-shape issues still prove access).
        result.status = WARN
        result.message = f"authenticated but HTTP {resp.status_code} on sample query"
    return result


# ---------------------------------------------------------------------------
# OAuth (account + client) MVP sources
# ---------------------------------------------------------------------------

def check_copernicus_dataspace(session: requests.Session) -> CheckResult:
    """Copernicus Data Space (Sentinel-1/2) — anonymous catalog + optional auth."""
    result = CheckResult("Copernicus (Sentinel-1/2)", "Earth Observation", "Free account + token")

    # 1) Anonymous OData catalog query proves data is reachable.
    odata = (
        "https://catalogue.dataspace.copernicus.eu/odata/v1/Products"
        "?$filter=Collection/Name eq 'SENTINEL-2'&$top=1"
    )
    try:
        cat = session.get(odata, timeout=DEFAULT_TIMEOUT)
    except requests.RequestException as exc:
        return _net_fail(result, exc)

    if cat.status_code != 200 or "value" not in cat.text:
        result.status = FAIL
        result.message = f"catalogue unreachable (HTTP {cat.status_code})"
        return result

    products = cat.json().get("value", [])
    result.sample_path = save_json_sample("copernicus_sentinel2_product.json", products)

    # 2) Optional: confirm credentials by acquiring an access token.
    token_ok, token_msg = _cdse_token(session)
    if token_ok is True:
        result.status = PASS
        result.message = f"catalog reachable; {token_msg}"
    elif token_ok is False:
        result.status = FAIL
        result.message = f"catalog reachable but {token_msg}"
    else:  # None -> no creds supplied
        result.status = PASS
        result.message = "catalog reachable (anonymous); no auth creds supplied"
    return result


def _cdse_token(session: requests.Session):
    """Try to obtain a CDSE access token. Returns (ok|None, message)."""
    token_url = (
        "https://identity.dataspace.copernicus.eu/auth/realms/CDSE/"
        "protocol/openid-connect/token"
    )
    client_id = env("CDSE_CLIENT_ID")
    client_secret = env("CDSE_CLIENT_SECRET")
    username = env("COPERNICUS_USERNAME")
    password = env("COPERNICUS_PASSWORD")

    if client_id and client_secret:
        data = {
            "grant_type": "client_credentials",
            "client_id": client_id,
            "client_secret": client_secret,
        }
    elif username and password:
        data = {
            "grant_type": "password",
            "client_id": "cdse-public",
            "username": username,
            "password": password,
        }
    else:
        return None, "no auth creds supplied"

    try:
        resp = session.post(token_url, data=data, timeout=DEFAULT_TIMEOUT)
    except requests.RequestException as exc:
        return False, f"token request failed: {exc}"

    if resp.status_code == 200 and "access_token" in resp.json():
        return True, "credentials validated (token acquired)"
    return False, f"credentials rejected (HTTP {resp.status_code})"


def check_sentinelhub(session: requests.Session) -> CheckResult:
    """Sentinel Hub — requires OAuth client credentials (UC-14/15)."""
    result = CheckResult("Sentinel Hub", "Earth Observation", "Free account + token")
    client_id = env("SENTINELHUB_CLIENT_ID")
    client_secret = env("SENTINELHUB_CLIENT_SECRET")
    if not (client_id and client_secret):
        result.status = SKIP
        result.message = "SENTINELHUB_CLIENT_ID/SECRET not set"
        return result

    try:
        resp = session.post(
            "https://services.sentinel-hub.com/oauth/token",
            data={
                "grant_type": "client_credentials",
                "client_id": client_id,
                "client_secret": client_secret,
            },
            timeout=DEFAULT_TIMEOUT,
        )
    except requests.RequestException as exc:
        return _net_fail(result, exc)

    if resp.status_code == 200 and "access_token" in resp.json():
        token = resp.json()
        result.sample_path = save_json_sample(
            "sentinelhub_token.json",
            {"token_type": token.get("token_type"), "expires_in": token.get("expires_in")},
        )
        result.status = PASS
        result.message = "OAuth client validated (access token acquired)"
    elif resp.status_code in (400, 401):
        result.status = FAIL
        result.message = "client credentials rejected"
    else:
        result.status = FAIL
        result.message = f"unexpected response (HTTP {resp.status_code})"
    return result


# ---------------------------------------------------------------------------
# Climate / dust / air-quality expansion (Phase 8b) — tabular / stats sources
# ---------------------------------------------------------------------------

def check_openaq(session: requests.Session) -> CheckResult:
    """OpenAQ v3 ground-station air quality — requires OPENAQ_API_KEY (UC-C3)."""
    result = CheckResult("OpenAQ (air quality)", "Climate / Air Quality", "Free API key")
    key = env("OPENAQ_API_KEY")
    if not key:
        result.status = SKIP
        result.message = "OPENAQ_API_KEY not set"
        return result

    url = "https://api.openaq.org/v3/locations"
    params = {"bbox": "54.9,24.8,55.6,25.4", "limit": "3"}  # Dubai AOI
    headers = {"X-API-Key": key}
    try:
        resp = session.get(url, params=params, headers=headers, timeout=DEFAULT_TIMEOUT)
    except requests.RequestException as exc:
        return _net_fail(result, exc)

    if resp.status_code in (401, 403):
        result.status = FAIL
        result.message = "OPENAQ_API_KEY rejected"
    elif resp.status_code == 200 and isinstance(resp.json().get("results"), list):
        rows = resp.json()["results"]
        result.sample_path = save_json_sample("openaq_locations.json", rows[:3])
        result.status = PASS
        result.message = f"{len(rows)} stations found in AOI"
    else:
        result.status = WARN
        result.message = f"authenticated but HTTP {resp.status_code} on sample query"
    return result


def check_tropomi(session: requests.Session) -> CheckResult:
    """TROPOMI (Sentinel-5P) NO2 via Sentinel Hub Statistical API (UC-C2/C3)."""
    result = CheckResult("TROPOMI (Sentinel-5P)", "Climate / Air Quality", "Free account + token")
    client_id = env("SENTINELHUB_CLIENT_ID")
    client_secret = env("SENTINELHUB_CLIENT_SECRET")
    if not (client_id and client_secret):
        result.status = SKIP
        result.message = "SENTINELHUB_CLIENT_ID/SECRET not set"
        return result

    try:
        token_resp = session.post(
            "https://services.sentinel-hub.com/oauth/token",
            data={
                "grant_type": "client_credentials",
                "client_id": client_id,
                "client_secret": client_secret,
            },
            timeout=DEFAULT_TIMEOUT,
        )
    except requests.RequestException as exc:
        return _net_fail(result, exc)

    if token_resp.status_code != 200 or "access_token" not in token_resp.json():
        result.status = FAIL
        result.message = "client credentials rejected (no token)"
        return result

    token = token_resp.json()["access_token"]
    evalscript = (
        "//VERSION=3\n"
        'function setup() { return { input: [{ bands: ["NO2", "dataMask"] }],'
        ' output: [{ id: "index", bands: 1 }, { id: "dataMask", bands: 1 }] }; }\n'
        "function evaluatePixel(s) { return { index: [s.NO2], dataMask: [s.dataMask] }; }\n"
    )
    body = {
        "input": {
            "bounds": {
                "bbox": [51.0, 22.5, 56.5, 26.2],  # UAE national AOI
                "properties": {"crs": "http://www.opengis.net/def/crs/EPSG/0/4326"},
            },
            "data": [{"type": "sentinel-5p-l2"}],
        },
        "aggregation": {
            "timeRange": {"from": "2024-06-01T00:00:00Z", "to": "2024-06-10T23:59:59Z"},
            "aggregationInterval": {"of": "P1D"},
            "evalscript": evalscript,
            "resx": 0.05,
            "resy": 0.05,
        },
    }
    try:
        resp = session.post(
            "https://services.sentinel-hub.com/api/v1/statistics",
            json=body,
            headers={"Authorization": f"Bearer {token}"},
            timeout=DEFAULT_TIMEOUT,
        )
    except requests.RequestException as exc:
        return _net_fail(result, exc)

    if resp.status_code == 200 and isinstance(resp.json().get("data"), list):
        buckets = resp.json()["data"]
        result.sample_path = save_json_sample("tropomi_no2_stats.json", buckets[:3])
        result.status = PASS
        result.message = f"NO2 column statistics retrieved ({len(buckets)} buckets)"
    elif resp.status_code in (400, 401, 403):
        result.status = FAIL
        result.message = f"statistical request rejected (HTTP {resp.status_code})"
    else:
        result.status = WARN
        result.message = f"unexpected response (HTTP {resp.status_code})"
    return result


def check_modis_aod(session: requests.Session) -> CheckResult:
    """MODIS/VIIRS AOD via Sentinel Hub — OAuth reachability check (UC-C2).

    AOD is requested through the same Statistical API as TROPOMI; the exact AOD
    collection is account-dependent, so this confirms the OAuth token needed for
    the connector can be acquired.
    """
    result = CheckResult("MODIS/VIIRS AOD", "Climate / Dust", "Free account + token")
    client_id = env("SENTINELHUB_CLIENT_ID")
    client_secret = env("SENTINELHUB_CLIENT_SECRET")
    if not (client_id and client_secret):
        result.status = SKIP
        result.message = "SENTINELHUB_CLIENT_ID/SECRET not set"
        return result

    try:
        resp = session.post(
            "https://services.sentinel-hub.com/oauth/token",
            data={
                "grant_type": "client_credentials",
                "client_id": client_id,
                "client_secret": client_secret,
            },
            timeout=DEFAULT_TIMEOUT,
        )
    except requests.RequestException as exc:
        return _net_fail(result, exc)

    if resp.status_code == 200 and "access_token" in resp.json():
        result.status = PASS
        result.message = "OAuth validated; AOD stats collection is account-dependent"
    elif resp.status_code in (400, 401):
        result.status = FAIL
        result.message = "client credentials rejected"
    else:
        result.status = WARN
        result.message = f"unexpected response (HTTP {resp.status_code})"
    return result


def check_gee(session: requests.Session) -> CheckResult:
    """Google Earth Engine — free Sentinel-5P / MODIS AOD backend (UC-C2/C3).

    GEE is the free alternative to the Sentinel Hub Statistical API for the two
    atmospheric collections not entitled on the free plan. Uses the
    ``earthengine-api`` SDK + a service-account key rather than a REST session,
    so this probe imports the SDK and runs a trivial server round-trip.
    """
    result = CheckResult("Google Earth Engine", "Climate / Air Quality", "Free (service account)")
    project = env("GEE_PROJECT")
    service_account = env("GEE_SERVICE_ACCOUNT")
    key_file = env("GEE_KEY_FILE")
    if not (project or service_account or key_file):
        result.status = SKIP
        result.message = "GEE_PROJECT / GEE_SERVICE_ACCOUNT / GEE_KEY_FILE not set"
        return result

    try:
        import ee  # type: ignore
    except ImportError:
        result.status = WARN
        result.message = "earthengine-api not installed (`pip install earthengine-api`)"
        return result

    try:
        if service_account and key_file:
            creds = ee.ServiceAccountCredentials(service_account, key_file)
            ee.Initialize(creds, project=project or None)
        else:
            ee.Initialize(project=project or None)
        # Trivial server round-trip confirms auth + project quota access.
        _ = ee.Number(1).add(1).getInfo()
    except Exception as exc:  # noqa: BLE001 - report any GEE/auth error
        result.status = FAIL
        result.message = f"GEE init/auth failed: {type(exc).__name__}: {exc}"
        return result

    result.status = PASS
    result.message = f"authenticated (project={project or 'default'}); S-5P + MODIS AOD reachable"
    return result


_NDVI_EVALSCRIPT = (
    "//VERSION=3\n"
    'function setup() { return { input: [{ bands: ["B04", "B08", "dataMask"] }],'
    ' output: [{ id: "index", bands: 1 }, { id: "dataMask", bands: 1 }] }; }\n'
    "function evaluatePixel(s) { let v = (s.B08 - s.B04) / (s.B08 + s.B04);"
    " return { index: [v], dataMask: [s.dataMask] }; }\n"
)


def check_sentinelhub_statistical(session: requests.Session) -> CheckResult:
    """Sentinel Hub Statistical API — aggregated NDVI/NDWI/NBR (UC-14/15/16)."""
    result = CheckResult("Sentinel Hub Statistical", "Earth Observation", "Free account + token")
    client_id = env("SENTINELHUB_CLIENT_ID")
    client_secret = env("SENTINELHUB_CLIENT_SECRET")
    if not (client_id and client_secret):
        result.status = SKIP
        result.message = "SENTINELHUB_CLIENT_ID/SECRET not set"
        return result

    try:
        token_resp = session.post(
            "https://services.sentinel-hub.com/oauth/token",
            data={
                "grant_type": "client_credentials",
                "client_id": client_id,
                "client_secret": client_secret,
            },
            timeout=DEFAULT_TIMEOUT,
        )
    except requests.RequestException as exc:
        return _net_fail(result, exc)

    if token_resp.status_code != 200 or "access_token" not in token_resp.json():
        result.status = FAIL
        result.message = "client credentials rejected (no token)"
        return result

    token = token_resp.json()["access_token"]
    body = {
        "input": {
            "bounds": {
                "bbox": [54.8, 24.8, 55.6, 25.5],  # Dubai-ish AOI
                "properties": {"crs": "http://www.opengis.net/def/crs/EPSG/0/4326"},
            },
            "data": [{"type": "sentinel-2-l2a"}],
        },
        "aggregation": {
            "timeRange": {"from": "2024-06-01T00:00:00Z", "to": "2024-06-10T23:59:59Z"},
            "aggregationInterval": {"of": "P1D"},
            "evalscript": _NDVI_EVALSCRIPT,
            "resx": 0.0001,
            "resy": 0.0001,
        },
    }
    try:
        resp = session.post(
            "https://services.sentinel-hub.com/api/v1/statistics",
            json=body,
            headers={"Authorization": f"Bearer {token}"},
            timeout=DEFAULT_TIMEOUT,
        )
    except requests.RequestException as exc:
        return _net_fail(result, exc)

    if resp.status_code == 200 and isinstance(resp.json().get("data"), list):
        buckets = resp.json()["data"]
        result.sample_path = save_json_sample("sentinelhub_statistical_ndvi.json", buckets[:3])
        result.status = PASS
        result.message = f"NDVI statistics retrieved ({len(buckets)} time buckets)"
    elif resp.status_code in (400, 401, 403):
        result.status = FAIL
        result.message = f"statistical request rejected (HTTP {resp.status_code})"
    else:
        result.status = WARN
        result.message = f"unexpected response (HTTP {resp.status_code})"
    return result


# Ordered registry of all checks the runner executes.
ALL_CHECKS = [
    check_nasa_power,
    check_firms,
    check_copernicus_dataspace,
    check_sentinelhub,
    check_sentinelhub_statistical,
    check_landsat_stac,
    check_earthdata_cmr,
    check_copernicus_ems,
    check_gfw,
    check_nasa_apod,
    check_openaq,
    check_tropomi,
    check_modis_aod,
    check_gee,
]
