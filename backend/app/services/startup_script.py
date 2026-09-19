"""Boot scripts: a shared default template, per-instance overrides, variables and drift.

The active template lives in the database, never in code, so it can be upgraded at any
time; ``boot_template.sh`` is only the recommended starting text. ``{{NAME}}`` is replaced
when userData is built (instance creation or replacement): five built-ins come from the
panel config and the instance, everything else is a user-defined variable that an instance
can override. ``{{NAME|default}}`` supplies a fallback so optional variables need no
definition. Scripts routinely carry secrets, so everything is stored with the same Fernet
key as the other credentials. AWS only reads userData at first boot, so a saved edit does
not reach a running machine; a hash of what was last injected lets the UI say so.
"""

from __future__ import annotations

import hashlib
import json
import re
import shlex
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy.orm import Session

from app.models import InstanceSetting, StartupScriptDefault
from app.security import decrypt_secret, encrypt_secret
from app.services import xiaov2board
from app.services.lightsail import LightsailError, build_instance_user_data

BUILTIN_VARIABLES = {
    "PANEL_URL": "面板地址（不含后台路径）",
    "SERVER_TOKEN": "面板 Server Token（通讯密钥）",
    "NODE_ID": "该实例绑定的面板节点 ID",
    "INSTANCE_NAME": "实例名称",
    "REGION": "实例所在区域",
}
CUSTOM_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,39}$")
_REFERENCE_RE = re.compile(r"\{\{\s*([A-Z][A-Z0-9_]*)\s*(?:\|([^{}]*))?\}\}")
MAX_VARIABLES = 50
MAX_VARIABLE_VALUE = 2048
RECOMMENDED_TEMPLATE_PATH = Path(__file__).with_name("boot_template.sh")

# Worst case for sizing: the longest password, and the longest plausible built-in values.
_WORST_CASE_PASSWORD = "a" * 64
_WORST_CASE_BUILTINS = {
    "PANEL_URL": "p" * 200,
    "SERVER_TOKEN": "t" * 256,
    "NODE_ID": "9999999",
    "INSTANCE_NAME": "n" * 64,
    "REGION": "r" * 32,
}


class StartupScriptError(LightsailError):
    def __init__(self, message: str):
        super().__init__(message, code="InvalidUserData")


def normalize_mode(mode: str | None) -> str:
    return mode or "once"


def recommended_template() -> str:
    return RECOMMENDED_TEMPLATE_PATH.read_text(encoding="utf-8")


# ---------------------------------------------------------------- variables


def check_variables(variables: dict | None) -> dict[str, str]:
    if not variables:
        return {}
    if len(variables) > MAX_VARIABLES:
        raise StartupScriptError(f"自定义变量最多 {MAX_VARIABLES} 个")
    cleaned: dict[str, str] = {}
    for name, value in variables.items():
        if not isinstance(name, str) or not CUSTOM_NAME_RE.match(name):
            raise StartupScriptError(
                f"变量名 {name!r} 不合法：只能用大写字母、数字、下划线，且以字母开头（最长 40 位）"
            )
        if name in BUILTIN_VARIABLES:
            raise StartupScriptError(f"{name} 是内置变量，不能自定义")
        if not isinstance(value, str) or len(value) > MAX_VARIABLE_VALUE or "\x00" in value:
            raise StartupScriptError(f"变量 {name} 的值必须是不超过 {MAX_VARIABLE_VALUE} 字符的文本")
        cleaned[name] = value
    return cleaned


def _dump_map(values: dict[str, str]) -> str | None:
    if not values:
        return None
    return encrypt_secret(json.dumps(values, sort_keys=True, ensure_ascii=False))


def _load_map(token: str | None) -> dict[str, str]:
    if not token:
        return {}
    loaded = json.loads(decrypt_secret(token))
    return {str(k): str(v) for k, v in loaded.items()} if isinstance(loaded, dict) else {}


def read_variables(setting: InstanceSetting) -> dict[str, str]:
    return _load_map(getattr(setting, "startup_variables", None))


def store_variables(setting: InstanceSetting, variables: dict | None) -> None:
    setting.startup_variables = _dump_map(check_variables(variables))


# ------------------------------------------------------------ script storage


def read_script(setting: InstanceSetting) -> str | None:
    if not setting.startup_script:
        return None
    return decrypt_secret(setting.startup_script)


def store_script(setting: InstanceSetting, script: str | None) -> None:
    text = (script or "").strip()
    setting.startup_script = encrypt_secret(text) if text else None


@dataclass(frozen=True)
class DefaultTemplate:
    script: str | None
    mode: str
    variables: dict[str, str]
    updated_at: datetime | None


def load_default(db: Session) -> DefaultTemplate:
    row = db.get(StartupScriptDefault, 1)
    if row is None:
        return DefaultTemplate(None, "once", {}, None)
    return DefaultTemplate(
        decrypt_secret(row.script_enc) if row.script_enc else None,
        normalize_mode(row.mode),
        _load_map(row.variables_enc),
        row.updated_at,
    )


def save_default(
    db: Session, *, script: str | None, mode: str | None, variables: dict | None
) -> None:
    text = (script or "").strip()
    row = db.get(StartupScriptDefault, 1) or StartupScriptDefault(id=1)
    row.script_enc = encrypt_secret(text) if text else None
    row.mode = normalize_mode(mode)
    row.variables_enc = _dump_map(check_variables(variables))
    db.add(row)
    db.flush()


# ----------------------------------------------------------------- resolving


@dataclass(frozen=True)
class Effective:
    template: str
    mode: str
    source: str  # "instance" or "default"
    variables: dict[str, str]


def effective_for(
    default: DefaultTemplate,
    *,
    script: str | None,
    mode: str | None,
    variables: dict[str, str] | None,
) -> Effective | None:
    """An instance's own script wins; otherwise it follows the shared default template."""
    merged = {**default.variables, **(variables or {})}
    own = (script or "").strip()
    if own:
        return Effective(own, normalize_mode(mode), "instance", merged)
    if default.script:
        return Effective(default.script.strip(), default.mode, "default", merged)
    return None


def effective(db: Session, setting: InstanceSetting | None) -> Effective | None:
    default = load_default(db)
    if setting is None:
        return effective_for(default, script=None, mode=None, variables=None)
    return effective_for(
        default,
        script=read_script(setting),
        mode=setting.startup_script_mode,
        variables=read_variables(setting),
    )


def script_hash(
    script: str | None, mode: str | None, variables: dict[str, str] | None = None
) -> str | None:
    text = (script or "").strip()
    if not text:
        return None
    payload = json.dumps(
        {"mode": normalize_mode(mode), "script": text, "variables": variables or {}},
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def effective_hash(eff: Effective | None) -> str | None:
    return None if eff is None else script_hash(eff.template, eff.mode, eff.variables)


def mark_applied(db: Session, setting: InstanceSetting) -> None:
    """Record what was injected into a new instance's userData."""
    setting.startup_script_applied_hash = effective_hash(effective(db, setting))


def is_pending(db: Session, setting: InstanceSetting) -> bool:
    """True when the saved template/variables differ from what the running instance booted with."""
    current = effective_hash(effective(db, setting))
    return current is not None and current != setting.startup_script_applied_hash


# ----------------------------------------------------------------- rendering


def referenced_names(template: str) -> set[str]:
    return {match.group(1) for match in _REFERENCE_RE.finditer(template)}


def render(
    template: str,
    *,
    builtins: dict[str, str],
    missing: dict[str, str],
    variables: dict[str, str],
) -> str:
    """Substitute ``{{NAME}}`` / ``{{NAME|default}}`` with shell-quoted values.

    Values are quoted, so write ``KEY={{NAME}}`` without extra quotes; a plain value such
    as a URL or a number comes out unquoted and either style works.
    """

    def substitute(match: re.Match[str]) -> str:
        name, default = match.group(1), match.group(2)
        if name in BUILTIN_VARIABLES:
            if name in builtins:
                return shlex.quote(builtins[name])
            if default is not None:
                return shlex.quote(default)
            raise StartupScriptError(missing.get(name) or f"内置变量 {{{{{name}}}}} 当前不可用")
        if name in variables:
            return shlex.quote(variables[name])
        if default is not None:
            return shlex.quote(default)
        raise StartupScriptError(
            f"变量 {{{{{name}}}}} 没有定义：请在「开机脚本模板」页添加，"
            f"或在实例变量里设置，或写成 {{{{{name}|默认值}}}}"
        )

    return _REFERENCE_RE.sub(substitute, template)


def builtin_values(
    names: set[str], *, node_id: int | None, region: str, instance_name: str
) -> tuple[dict[str, str], dict[str, str]]:
    """Return (available, unavailable-with-reason) for the built-ins the script uses."""
    values: dict[str, str] = {}
    missing: dict[str, str] = {}
    if "INSTANCE_NAME" in names:
        values["INSTANCE_NAME"] = instance_name
    if "REGION" in names:
        values["REGION"] = region
    if "NODE_ID" in names:
        if node_id:
            values["NODE_ID"] = str(int(node_id))
        else:
            missing["NODE_ID"] = "脚本用到了 {{NODE_ID}}，但这台实例没有绑定面板节点"
    if names & {"PANEL_URL", "SERVER_TOKEN"}:
        try:
            config = xiaov2board.runtime_config()
            error = ""
        except xiaov2board.Xiaov2boardError as exc:
            config, error = None, str(exc)
        if config is not None and config.base_url.strip():
            values["PANEL_URL"] = config.base_url.rstrip("/")
        else:
            missing["PANEL_URL"] = error or "面板地址未配置，请先在「面板联动」页填写"
        if config is not None and config.server_token.strip():
            values["SERVER_TOKEN"] = config.server_token
        else:
            missing["SERVER_TOKEN"] = error or "面板 Server Token 未配置，请先在「面板联动」页填写"
    return values, missing


def prepare(
    eff: Effective, *, node_id: int | None, region: str, instance_name: str
) -> str:
    """Render the template for one concrete instance; raises StartupScriptError."""
    builtins, missing = builtin_values(
        referenced_names(eff.template) & set(BUILTIN_VARIABLES),
        node_id=node_id,
        region=region,
        instance_name=instance_name,
    )
    return render(eff.template, builtins=builtins, missing=missing, variables=eff.variables)


def validate_effective(
    eff: Effective | None,
    *,
    platform: str | None = None,
    blueprint_id: str | None = None,
) -> None:
    """Render with worst-case values and dry-run the real userData builder.

    Using the builder itself keeps the limit exact: every_boot inflates the script by
    base64, and non-ASCII text counts in bytes, so no character cap can be right.
    """
    if eff is None:
        return
    rendered = render(
        eff.template, builtins=_WORST_CASE_BUILTINS, missing={}, variables=eff.variables
    )
    build_instance_user_data(
        _WORST_CASE_PASSWORD,
        rendered,
        eff.mode,
        platform=platform,
        blueprint_id=blueprint_id,
    )


def validate(
    script: str | None,
    mode: str | None,
    *,
    variables: dict[str, str] | None = None,
    platform: str | None = None,
    blueprint_id: str | None = None,
) -> None:
    text = (script or "").strip()
    if not text:
        return
    validate_effective(
        Effective(text, normalize_mode(mode), "instance", variables or {}),
        platform=platform,
        blueprint_id=blueprint_id,
    )
