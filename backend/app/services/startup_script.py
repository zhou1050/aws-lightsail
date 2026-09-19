"""Per-instance boot script: encrypted storage, size validation and drift tracking.

Scripts routinely carry secrets (panel tokens, API keys), so they are stored with the
same Fernet key as every other credential. AWS only reads userData at first boot, so a
saved edit does not reach a running machine; a hash of what was last injected lets the
UI say so.
"""

from __future__ import annotations

import hashlib

from app.models import InstanceSetting
from app.security import decrypt_secret, encrypt_secret
from app.services.lightsail import build_instance_user_data

# Worst case for the password segment (64 chars is the validated maximum).
_WORST_CASE_PASSWORD = "a" * 64


def normalize_mode(mode: str | None) -> str:
    return mode or "once"


def script_hash(script: str | None, mode: str | None) -> str | None:
    text = (script or "").strip()
    if not text:
        return None
    return hashlib.sha256(f"{normalize_mode(mode)}\n{text}".encode("utf-8")).hexdigest()


def read_script(setting: InstanceSetting) -> str | None:
    if not setting.startup_script:
        return None
    return decrypt_secret(setting.startup_script)


def store_script(setting: InstanceSetting, script: str | None) -> None:
    text = (script or "").strip()
    setting.startup_script = encrypt_secret(text) if text else None


def mark_applied(setting: InstanceSetting) -> None:
    """Record that the current script and mode were injected into a new instance."""
    setting.startup_script_applied_hash = script_hash(
        read_script(setting), setting.startup_script_mode
    )


def is_pending(setting: InstanceSetting) -> bool:
    """True when a saved script differs from what the running instance was booted with."""
    current = script_hash(read_script(setting), setting.startup_script_mode)
    return current is not None and current != setting.startup_script_applied_hash


def validate(
    script: str | None,
    mode: str | None,
    *,
    platform: str | None = None,
    blueprint_id: str | None = None,
) -> None:
    """Dry-run the real userData builder with the largest possible password.

    Using the builder itself keeps the limit exact: every_boot inflates the script by
    base64, and non-ASCII text counts in bytes, so no character cap can be right.
    """
    if not (script or "").strip():
        return
    build_instance_user_data(
        _WORST_CASE_PASSWORD,
        script,
        normalize_mode(mode),
        platform=platform,
        blueprint_id=blueprint_id,
    )

