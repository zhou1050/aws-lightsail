from threading import Lock


_locks: dict[str, Lock] = {}
_guard = Lock()


def instance_operation_lock(user_id: int, credential_id: int, region: str, name: str) -> Lock:
    key = f"{user_id}:{credential_id}:{region}:{name}"
    with _guard:
        if key not in _locks:
            _locks[key] = Lock()
        return _locks[key]
