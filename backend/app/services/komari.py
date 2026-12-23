"""Read Komari monitoring APIs without forwarding upstream secrets or errors."""
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import json
from ipaddress import ip_address, ip_network
import socket
from math import ceil, isfinite
from statistics import median

import httpx

from app.config import get_settings

WINDOW = timedelta(hours=24)
BUCKET = timedelta(minutes=5)
BUCKETS = 288
FAKE_IP_RANGE = ip_network('198.18.0.0/15')


class KomariError(Exception):
    pass


def credentials():
    from app.database import SessionLocal
    from app.komari_models import KomariConnection
    from app.security import decrypt_secret

    settings = get_settings()
    with SessionLocal() as db:
        record = db.get(KomariConnection, 1)
        if record:
            try:
                return record.url, decrypt_secret(record.key_encrypted)
            except RuntimeError as exc:
                raise KomariError("invalid_configuration") from exc
    return settings.komari_url, settings.komari_api_key.get_secret_value()


def site():
    base, key = credentials()
    return validate_site(base, key)


def validate_site(base, key):
    base = base.strip().rstrip("/")
    if not base:
        raise KomariError("unconfigured")
    try:
        parsed = httpx.URL(base)
    except (httpx.InvalidURL, ValueError) as exc:
        raise KomariError("invalid_configuration") from exc
    if (parsed.scheme != "https" or not parsed.host or parsed.userinfo or parsed.query
            or parsed.fragment or any(c.isspace() or ord(c) < 32 or c == chr(127) for c in base)
            or chr(92) in base or "@" in base.removeprefix("https://").split("/", 1)[0]):
        raise KomariError("invalid_configuration")
    return str(parsed).rstrip("/")


def public_ip(host, port):
    try:
        addresses = [ip_address(row[4][0]) for row in socket.getaddrinfo(
            host, port, type=socket.SOCK_STREAM)]
    except (OSError, ValueError) as exc:
        raise KomariError("upstream_unavailable") from exc
    trusted_host = get_settings().komari_fake_ip_host.strip().lower()
    if port == 443 and trusted_host == host.lower() and addresses and all(
        address in FAKE_IP_RANGE for address in addresses
    ):
        return str(addresses[0])
    if not addresses or any(
        not address.is_global or address.is_multicast or address.is_reserved
        or getattr(address, "ipv4_mapped", None) is not None
        or getattr(address, "sixtofour", None) is not None
        or getattr(address, "teredo", None) is not None
        or getattr(address, "scope_id", None) is not None
        for address in addresses
    ):
        raise KomariError("non_public_address")
    return str(addresses[0])


def get(path, params=None):
    base, key = credentials()
    return read(base, key, path, params)


def read(base, key, path, params=None):
    target = httpx.URL(validate_site(base, key) + path)
    hostname = target.raw_host.decode("ascii")
    address = public_ip(hostname, target.port or 443)
    # Connect to the validated IP. The original host is retained for TLS and HTTP.
    pinned = target.copy_with(host=address)
    headers = {"Host": target.netloc.decode("ascii")}
    if key:
        headers["Authorization"] = "Bearer " + key
    try:
        with httpx.Client(timeout=8, follow_redirects=False, trust_env=False) as client, client.stream(
            "GET", pinned, params=params, headers=headers, extensions={"sni_hostname": hostname}
        ) as r:
            if 300 <= r.status_code < 400:
                raise KomariError("redirect_blocked")
            if r.status_code in (401, 403):
                raise KomariError("access_denied")
            r.raise_for_status()
            body = bytearray()
            for chunk in r.iter_bytes():
                body.extend(chunk)
                if len(body) > 4 * 1024 * 1024:
                    raise KomariError("response_too_large")
            value = json.loads(body)
    except (httpx.HTTPError, ValueError) as exc:
        raise KomariError("upstream_unavailable") from exc
    if not isinstance(value, dict) or value.get("status") != "success":
        raise KomariError("upstream_rejected")
    return value.get("data")


def as_object(value):
    return value if isinstance(value, dict) else {}


def as_list(value):
    if not isinstance(value, list):
        raise KomariError("unsupported_response")
    return value


def timestamp(value):
    try:
        parsed = datetime.fromisoformat(value)
        return parsed.astimezone(timezone.utc) if parsed.tzinfo else None
    except (TypeError, ValueError, OverflowError):
        return None


def number(value):
    return value if type(value) in (int, float) and 0 <= value <= 10**20 and isfinite(value) else None


def normalize_report(records, node_uuid, now):
    valid = []
    for raw in as_list(records):
        entry = as_object(raw)
        at = timestamp(entry.get("updated_at"))
        if at and at <= now and entry.get("uuid", node_uuid) == node_uuid:
            valid.append((at, entry))
    if not valid:
        return None
    at, entry = max(valid, key=lambda pair: pair[0])
    ram, disk, network = (as_object(entry.get(key)) for key in ("ram", "disk", "network"))
    return dict(sample_at=at.isoformat(), cpu_pct=number(as_object(entry.get("cpu")).get("usage")),
                ram_used=number(ram.get("used")), ram_total=number(ram.get("total")),
                disk_used=number(disk.get("used")), disk_total=number(disk.get("total")),
                upload_rate=number(network.get("up")), download_rate=number(network.get("down")),
                upload_total=number(network.get("totalUp")), download_total=number(network.get("totalDown")))


def ping_points(records, node_uuid, task_id, start, end):
    points = {}
    for raw in as_list(records):
        row = as_object(raw)
        at, value = timestamp(row.get("time")), row.get("value")
        if (row.get("client") == node_uuid and row.get("task_id") == task_id and at and start <= at < end
                and (number(value) is not None or type(value) is int and value == -1)):
            points[at] = value if at not in points or points[at] == value else None
    return sorted((at, value) for at, value in points.items() if value is not None)


def summarize(points, end, observed_since, interval):
    start = end - WINDOW
    since = max(start, observed_since)
    buckets = [[] for _ in range(BUCKETS)]
    success, differences = [], []
    previous = failure = recovery = None
    failures = 0
    for at, value in points:
        if not since <= at < end:
            continue
        buckets[(at - start) // BUCKET].append(value)
        contiguous = previous and at - previous[0] <= timedelta(seconds=interval * 1.5)
        if value >= 0:
            success.append(value)
            if contiguous and previous[1] >= 0:
                differences.append(abs(value - previous[1]))
            if contiguous and previous[1] < 0:
                recovery = at
        else:
            failures += 1
            first = failure[0] if contiguous and previous[1] < 0 else at
            failure = (first, at)
        previous = (at, value)
    total = len(success) + failures
    expected = max(0, BUCKETS - max(0, (since - start) // BUCKET))
    covered = sum(bool(bucket) for bucket in buckets)
    ordered = sorted(success)
    return dict(trend=[median(ok) if (ok := [v for v in bucket if v >= 0]) else None for bucket in buckets],
                failure_buckets=[i for i, bucket in enumerate(buckets) if any(v < 0 for v in bucket)],
                sample_p95=ordered[ceil(.95 * len(ordered)) - 1] if ordered else None,
                sample_median=median(success) if success else None, sample_max=max(success) if success else None,
                sample_jitter=sum(differences) / len(differences) if differences else None,
                observed_availability=len(success) / total if total else None,
                covered_buckets=covered, expected_buckets=expected,
                failed_samples=failures, successful_samples=len(success), packet_loss=None,
                last_sample=previous[0].isoformat() if previous else None,
                failure_start=failure[0].isoformat() if failure else None,
                failure_end=failure[1].isoformat() if failure else None,
                failure_observed_seconds=(failure[1] - failure[0]).total_seconds() if failure else None,
                last_recovery=recovery.isoformat() if recovery else None)


@lru_cache(maxsize=8)
def task_list(base, minute):
    return as_list(get("/api/admin/ping/"))


@lru_cache(maxsize=32)
def history(base, node_uuid, task_id, minute):
    response = as_object(get("/api/records/ping", {"uuid": node_uuid, "task_id": task_id, "hours": 24}))
    records = as_list(response.get("records"))
    if len(records) > 10000:
        raise KomariError("response_too_large")
    return {"records": [
        {key: row.get(key) for key in ("client", "task_id", "time", "value")}
        for row in records if isinstance(row, dict) and row.get("client") == node_uuid and row.get("task_id") == task_id
    ]}
