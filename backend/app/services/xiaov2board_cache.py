"""Small in-process caches for the Xiaov2board session and node snapshot."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from threading import Lock
from time import monotonic


CacheKey = tuple[str, str, str, str, bool]


@dataclass
class NodeSnapshot:
    nodes: list[dict]
    refreshed_at: float


@dataclass
class AuthSnapshot:
    auth_data: str
    refreshed_at: float


_node_snapshots: dict[CacheKey, NodeSnapshot] = {}
_auth_snapshots: dict[CacheKey, AuthSnapshot] = {}
_data_lock = Lock()
_node_refresh_lock = Lock()
_auth_refresh_lock = Lock()


def is_fresh(refreshed_at: float | None, ttl_seconds: int) -> bool:
    return bool(refreshed_at is not None and monotonic() - refreshed_at < ttl_seconds)


def get_node_snapshot(key: CacheKey) -> NodeSnapshot | None:
    with _data_lock:
        snapshot = _node_snapshots.get(key)
        if snapshot is None:
            return None
        return NodeSnapshot(deepcopy(snapshot.nodes), snapshot.refreshed_at)


def store_node_snapshot(key: CacheKey, nodes: list[dict]) -> NodeSnapshot:
    snapshot = NodeSnapshot(deepcopy(nodes), monotonic())
    with _data_lock:
        _node_snapshots[key] = snapshot
    return NodeSnapshot(deepcopy(snapshot.nodes), snapshot.refreshed_at)


def invalidate_nodes() -> None:
    with _data_lock:
        _node_snapshots.clear()


def get_auth_snapshot(key: CacheKey) -> AuthSnapshot | None:
    with _data_lock:
        return _auth_snapshots.get(key)


def store_auth_snapshot(key: CacheKey, auth_data: str) -> AuthSnapshot:
    snapshot = AuthSnapshot(auth_data=auth_data, refreshed_at=monotonic())
    with _data_lock:
        _auth_snapshots[key] = snapshot
    return snapshot


def invalidate_auth(key: CacheKey | None = None) -> None:
    with _data_lock:
        if key is None:
            _auth_snapshots.clear()
        else:
            _auth_snapshots.pop(key, None)


def node_refresh_lock() -> Lock:
    return _node_refresh_lock


def auth_refresh_lock() -> Lock:
    return _auth_refresh_lock


def clear() -> None:
    invalidate_nodes()
    invalidate_auth()
