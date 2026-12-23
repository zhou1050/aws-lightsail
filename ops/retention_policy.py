#!/usr/bin/env python3
"""Preview, install or restore NodeKeeper-managed log retention fragments."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import tempfile
from stat import S_IMODE

FRAGMENTS = {
    "journal": "etc/systemd/journald@nodekeeper-maintenance.conf.d/70-nodekeeper-retention.conf",
    "logrotate": "etc/logrotate.d/nodekeeper-maintenance",
}


def render(kind, days):
    if kind == "journal":
        return f"[Journal]\nMaxRetentionSec={days}day\n"
    return f"""/var/log/nodekeeper-maintenance/*.log {{
    daily
    rotate {days}
    missingok
    notifempty
    compress
    delaycompress
    nocreate
}}
"""


def replace(path, data, mode=0o600):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix="." + path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            os.fchmod(handle.fileno(), mode)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def read(path):
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError(f"Expected a regular file at {path}")
    return path.read_text(encoding="utf-8") if path.exists() else None


def change(root, kind, action, days):
    target = root / FRAGMENTS[kind]
    backup = root / "var/lib/nodekeeper-retention" / (kind + ".json")
    root = root.resolve()
    for path in (target, backup):
        if not path.resolve().is_relative_to(root):
            raise ValueError("Managed path escapes root")
    backup.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (backup.parent / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        previous = read(target)
        saved = read(backup)
        if action == "apply":
            desired = render(kind, days)
            if saved is None:
                if previous == desired:
                    return "already_applied"
                replace(backup, json.dumps({"previous": previous, "desired": desired,
                                            "mode": S_IMODE(target.stat().st_mode) if previous is not None else None}))
            else:
                original = json.loads(saved)
                if desired != original["desired"] or previous not in (original["previous"], desired):
                    raise ValueError("Existing backup or fragment differs. Restore the existing policy first.")
            if previous != desired:
                replace(target, desired)
            return "applied"
        if saved is None:
            return "no_backup"
        original = json.loads(saved)
        if previous not in (original["desired"], original["previous"]):
            raise ValueError("Managed fragment changed since backup. Review it before restoring.")
        if previous != original["previous"]:
            if original["previous"] is None:
                target.unlink()
            else:
                replace(target, original["previous"], original["mode"])
        backup.unlink()
        return "restored"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("preview", "apply", "restore"))
    parser.add_argument("kind", choices=tuple(FRAGMENTS))
    parser.add_argument("--days", type=int, choices=range(14, 366), default=14, metavar="14..365")
    parser.add_argument("--root", type=Path, default=Path("/"))
    parser.add_argument("--confirm", action="store_true", help="confirm host configuration write")
    args = parser.parse_args()
    root = args.root.resolve()
    target = root / FRAGMENTS[args.kind]
    if args.action == "preview":
        print(target)
        print(render(args.kind, args.days), end="")
        return
    if root == Path("/") and not args.confirm:
        parser.error("--confirm is required to change host configuration")
    try:
        print(change(root, args.kind, args.action, args.days))
    except (OSError, ValueError, KeyError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
