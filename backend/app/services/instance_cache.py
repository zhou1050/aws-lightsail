"""Small in-process cache for expensive cross-region Lightsail scans."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from threading import Lock
from time import monotonic


CacheKey = tuple[int, int]


@dataclass
class InstanceSnapshot:
    regions: dict[str, list[dict]]
    refreshed_at: float

    def all_instances(self) -> list[dict]:
        return [dict(item) for items in self.regions.values() for item in items]


_snapshots: dict[CacheKey, InstanceSnapshot] = {}
_scan_locks: dict[CacheKey, asyncio.Lock] = {}
_data_lock = Lock()


def get_snapshot(key: CacheKey) -> InstanceSnapshot | None:
    with _data_lock:
        return _snapshots.get(key)


def is_fresh(snapshot: InstanceSnapshot | None, ttl_seconds: int) -> bool:
    return bool(snapshot and monotonic() - snapshot.refreshed_at < ttl_seconds)


def store_snapshot(key: CacheKey, regions: dict[str, list[dict]]) -> InstanceSnapshot:
    snapshot = InstanceSnapshot(
        regions={region: [dict(item) for item in items] for region, items in regions.items()},
        refreshed_at=monotonic(),
    )
    with _data_lock:
        _snapshots[key] = snapshot
    return snapshot


def scan_lock(key: CacheKey) -> asyncio.Lock:
    # Uvicorn runs these coroutines on one event loop, so lock creation is serialized.
    lock = _scan_locks.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _scan_locks[key] = lock
    return lock


def invalidate(key: CacheKey) -> None:
    with _data_lock:
        snapshot = _snapshots.get(key)
        if snapshot:
            snapshot.refreshed_at = 0


def drop(key: CacheKey) -> None:
    with _data_lock:
        _snapshots.pop(key, None)


def upsert_instance(key: CacheKey, raw: dict) -> None:
    region = raw.get("region")
    name = raw.get("name")
    if not region or not name:
        return
    with _data_lock:
        snapshot = _snapshots.get(key)
        if not snapshot:
            return
        items = snapshot.regions.setdefault(region, [])
        for index, item in enumerate(items):
            if item.get("name") == name:
                items[index] = dict(raw)
                break
        else:
            items.append(dict(raw))


def update_instance_fields(
    key: CacheKey, region: str, name: str, **fields: object
) -> None:
    with _data_lock:
        snapshot = _snapshots.get(key)
        if not snapshot:
            return
        for item in snapshot.regions.get(region, []):
            if item.get("name") == name:
                item.update(fields)
                return


def remove_instance(key: CacheKey, region: str, name: str) -> None:
    with _data_lock:
        snapshot = _snapshots.get(key)
        if not snapshot:
            return
        snapshot.regions[region] = [
            item for item in snapshot.regions.get(region, []) if item.get("name") != name
        ]
