"""Interpret existing observations conservatively. Missing data never closes an incident."""
import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.health_models import HealthIncident, HealthMaintenance

FRESH = timedelta(minutes=20)


def fresh(at, now):
    if not at:
        return False
    if isinstance(at, str):
        try:
            at = datetime.fromisoformat(at)
        except ValueError:
            return False
    at = at.replace(tzinfo=timezone.utc) if at.tzinfo is None else at
    return now - FRESH <= at <= now


def decode(value):
    try:
        result = json.loads(value or "{}")
        return result if isinstance(result, dict) else {}
    except (ValueError, TypeError):
        return {}


def observations(now, profile=None, komari=None, program=None, panel=None, panel_at=None, panel_expected=False):
    checks = {}

    def add(category, state, source, count=None):
        checks[category] = {"state": state, "source": source, "count": count}

    report = decode(profile.summary_json) if profile else {}
    ssh_state = report.get("ssh")
    live = bool(profile and fresh(profile.checked_at, now))
    add("ssh", "unconfigured" if not profile else "unknown" if not profile.checked_at
        else "stale" if not live else {"ok": "healthy", "error": "confirmed"}.get(ssh_state, "unknown"), "ssh")
    units = report.get("units", [])
    unhealthy = sum(unit.get("state") in ("failed", "inactive") for unit in units)
    add("service", "stale" if report and not live else "unknown" if ssh_state != "ok" or not live
        else "confirmed" if unhealthy else "suspected" if report.get("service_scan") == "ok" and not units
        else "healthy" if units and all(unit.get("state") == "active" for unit in units) else "unknown",
        "ssh", unhealthy)
    for category in ("auth", "limit", "tls", "oom", "clock", "other"):
        counts = [unit["log_categories"].get(category, 0) for unit in units if unit.get("log_categories") is not None]
        hits = sum(counts)
        add("log_" + category, "stale" if report and not live else "unknown" if not counts
            else "suspected" if hits else "healthy", "journal", hits)
    certs = report.get("certificates", [])
    tls_config = bool(profile and profile.tls_json not in (None, "", "[]"))
    expired = sum(cert.get("status") == "expired" for cert in certs)
    expiring = sum(cert.get("status") == "expiring" for cert in certs)
    add("certificate", "unconfigured" if not tls_config else "stale" if report and not live
        else "confirmed" if expired else "suspected" if expiring
        else "healthy" if certs and all(cert.get("status") == "valid" for cert in certs) else "unknown",
        "tls", expired + expiring)
    metrics = (komari.metrics or {}) if komari else {}
    for category, prefix in (("disk", "disk"), ("memory", "ram")):
        used, total = metrics.get(prefix + "_used"), metrics.get(prefix + "_total")
        ratio = used / total if isinstance(used, (int, float)) and isinstance(total, (int, float)) and total > 0 else None
        add(category, "unconfigured" if not komari else "unknown" if not metrics
            else "stale" if komari.error or not fresh(metrics.get("sample_at"), now)
            else "unknown" if ratio is None else "suspected" if ratio >= .9 else "healthy", "komari",
            round(ratio * 100) if ratio is not None else None)
    add("program_inventory", "unknown" if not program else "stale" if not fresh(program.observed_at, now)
        else "healthy" if program.metadata_json.get("services") else "unknown", "program_inventory")
    code = panel.get("available_status") if panel else None
    add("panel", "not_applicable" if not panel_expected else "unknown" if not panel_at
        else "stale" if not fresh(panel_at, now) else "suspected" if code == 0
        else "healthy" if isinstance(code, int) and code > 0 and fresh(panel.get("last_check_at"), now)
        else "stale" if panel and panel.get("last_check_at") else "unknown", "panel_snapshot", code)
    return checks


def reconcile(db, asset_id, checks, now):
    maintenance = db.get(HealthMaintenance, asset_id)
    muted = bool(maintenance and maintenance.until.replace(tzinfo=timezone.utc) > now)
    current = {row.category: row for row in db.scalars(select(HealthIncident).where(
        HealthIncident.asset_id == asset_id, HealthIncident.resolved_at.is_(None)))}
    transitions = []
    for category, evidence in checks.items():
        incident = current.get(category)
        state = evidence["state"]
        if state in {"confirmed", "suspected"}:
            if incident:
                incident.last_seen_at = now
                incident.evidence = evidence
            else:
                if not muted:
                    transitions.append((category, "opened"))
                db.add(HealthIncident(asset_id=asset_id, category=category, evidence=evidence,
                                      opened_at=now, last_seen_at=now, muted=muted))
        elif state == "healthy" and incident:
            incident.resolved_at = now
            incident.recovery_muted = muted
            if not muted and not incident.muted:
                transitions.append((category, "resolved"))
    return transitions
