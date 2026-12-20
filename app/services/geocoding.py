"""Opt-in, bounded geocoding adapter. No public provider is enabled by default."""
from __future__ import annotations

from collections import OrderedDict
import hashlib
import hmac
import os
import secrets
import threading
import time
from urllib.parse import urlparse

import httpx

from app.services.geospatial import validate_coordinates

_CACHE: OrderedDict[str, tuple[float, dict]] = OrderedDict()
_CACHE_LOCK = threading.Lock()
_CACHE_MAX = 256
_CACHE_TTL_SECONDS = 300
# The geocoder cache is process-local and disposable. Use APP_HMAC_KEY when
# available; otherwise keep a process-only key so this cache has no JWT coupling.
_CACHE_KEY_SECRET = os.getenv("APP_HMAC_KEY", "").strip() or secrets.token_urlsafe(32)


class GeocodingUnavailable(RuntimeError):
    pass


def _configured_base() -> str:
    provider = os.getenv("RESQNET_GEOCODER_PROVIDER", "DISABLED").strip().upper()
    base = os.getenv("RESQNET_GEOCODER_BASE_URL", "").strip().rstrip("/")
    approved = os.getenv("RESQNET_GEOCODER_APPROVED", "0").strip() == "1"
    if provider == "DISABLED" or not base or not approved:
        raise GeocodingUnavailable("External geocoding is not configured")
    if provider != "NOMINATIM_SELF_HOSTED":
        raise GeocodingUnavailable("Configured geocoding provider is unsupported")
    parsed = urlparse(base)
    if parsed.scheme not in {"https", "http"} or not parsed.netloc or parsed.hostname == "nominatim.openstreetmap.org":
        raise GeocodingUnavailable("Only an explicitly configured self-hosted geocoder is supported")
    if parsed.scheme != "https" and parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise GeocodingUnavailable("Remote geocoding providers must use HTTPS")
    return base


def _cache_key(mode: str, query: str) -> str:
    message = (mode + "\0" + query.casefold().strip()).encode("utf-8")
    return hmac.new(_CACHE_KEY_SECRET.encode("utf-8"), message, hashlib.sha256).hexdigest()


def _cached(mode: str, query: str):
    key = _cache_key(mode, query)
    with _CACHE_LOCK:
        item = _CACHE.get(key)
        if not item:
            return None
        if time.monotonic() - item[0] > _CACHE_TTL_SECONDS:
            _CACHE.pop(key, None)
            return None
        _CACHE.move_to_end(key)
        return dict(item[1])


def _store(mode: str, query: str, result: dict):
    key = _cache_key(mode, query)
    with _CACHE_LOCK:
        _CACHE[key] = (time.monotonic(), dict(result))
        _CACHE.move_to_end(key)
        while len(_CACHE) > _CACHE_MAX:
            _CACHE.popitem(last=False)


def _request(path: str, params: dict):
    base = _configured_base()
    try:
        timeout = min(10.0, max(1.0, float(os.getenv("RESQNET_GEOCODER_TIMEOUT_SECONDS", "3"))))
        retries = min(2, max(0, int(os.getenv("RESQNET_GEOCODER_RETRIES", "1"))))
    except ValueError as exc:
        raise GeocodingUnavailable("Geocoder timeout or retry setting is invalid") from exc
    user_agent = os.getenv("RESQNET_GEOCODER_USER_AGENT", "ResQNet/2.0 (self-hosted geocoder)").strip()
    last_error = None
    for _ in range(retries + 1):
        try:
            with httpx.Client(timeout=timeout, headers={"User-Agent": user_agent}) as client:
                response = client.get(f"{base}/{path.lstrip('/')}", params=params)
                response.raise_for_status()
                data = response.json()
                if not isinstance(data, (dict, list)):
                    raise GeocodingUnavailable("Geocoder returned an invalid response")
                return data
        except (httpx.HTTPError, ValueError) as exc:
            last_error = exc
    raise GeocodingUnavailable("Geocoding provider did not return a result") from last_error


def reverse_geocode(latitude: float, longitude: float) -> dict:
    latitude, longitude = validate_coordinates(latitude, longitude)
    key = f"{latitude:.6f},{longitude:.6f}"
    cached = _cached("reverse", key)
    if cached is not None:
        return cached
    data = _request("reverse", {"lat": latitude, "lon": longitude, "format": "jsonv2", "addressdetails": 1})
    address = data.get("address", {})
    if not isinstance(address, dict):
        address = {}
    result = {
        "display_name": str(data.get("display_name", ""))[:500] or None,
        "state": address.get("state"), "district": address.get("state_district") or address.get("county"),
        "city": address.get("city") or address.get("town") or address.get("village"),
        "mandal": address.get("county"), "village": address.get("village"),
        "ward": address.get("suburb") or address.get("quarter"),
        "locality": address.get("neighbourhood") or address.get("suburb"),
        "postal_code": address.get("postcode"),
        "attribution": str(data.get("licence", "OpenStreetMap contributors"))[:200],
    }
    _store("reverse", key, result)
    return result


def forward_geocode(address: str) -> dict:
    address = " ".join(address.strip().split())
    if len(address) < 3 or len(address) > 300:
        raise ValueError("Address must contain between 3 and 300 characters")
    key = address
    cached = _cached("forward", key)
    if cached is not None:
        return cached
    data = _request("search", {"q": address, "format": "jsonv2", "addressdetails": 1, "limit": 1})
    # Nominatim search commonly returns a list; this code accepts only a
    # configured self-host's first structured result and does not infer data.
    if isinstance(data, list):
        if not data:
            raise GeocodingUnavailable("No matching address was found")
        data = data[0]
    try:
        latitude, longitude = validate_coordinates(data["lat"], data["lon"])
    except (KeyError, TypeError, ValueError) as exc:
        raise GeocodingUnavailable("Geocoder returned invalid coordinates") from exc
    result = {"latitude": latitude, "longitude": longitude, "attribution": str(data.get("licence", "OpenStreetMap contributors"))[:200]}
    _store("forward", key, result)
    return result
