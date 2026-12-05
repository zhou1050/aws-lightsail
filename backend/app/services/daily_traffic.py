from datetime import datetime, timedelta, timezone

from app.models import DailyTrafficUsage
from app.services.traffic import bytes_to_gb

CHINA = timezone(timedelta(hours=8))


def daily_start(now: datetime) -> datetime:
    return now.astimezone(CHINA).replace(hour=0, minute=0, second=0, microsecond=0)


def group_days(points: list[dict], now: datetime) -> dict[str, tuple[int, int]]:
    start = daily_start(now) - timedelta(days=6)
    buckets = {}
    for point in points:
        ts = point["timestamp"]
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        if not start <= ts < now:
            continue
        day = ts.astimezone(CHINA).date().isoformat()
        bucket = buckets.setdefault(day, [0, 0])
        bucket[0] += max(0, int(point.get("network_in_bytes") or 0))
        bucket[1] += max(0, int(point.get("network_out_bytes") or 0))
    return {day: tuple(values) for day, values in buckets.items()}


def upsert_days(db, user_id: int, credential_id: int, region: str, name: str, days: dict, now: datetime) -> None:
    for day, (inn, out) in days.items():
        row = db.query(DailyTrafficUsage).filter_by(
            user_id=user_id, credential_id=credential_id, region=region, instance_name=name, usage_day=day,
        ).first()
        if row is not None and row.last_synced_at and row.last_synced_at.replace(tzinfo=timezone.utc) > now:
            continue
        if row is None:
            row = DailyTrafficUsage(user_id=user_id, credential_id=credential_id, region=region, instance_name=name, usage_day=day)
            db.add(row)
        row.network_in_bytes, row.network_out_bytes, row.last_synced_at = inn, out, now


def summary(db, user, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(CHINA).date().isoformat()
    start = (now.astimezone(CHINA).date() - timedelta(days=6)).isoformat()
    records = db.query(DailyTrafficUsage).filter(
        DailyTrafficUsage.user_id == user.id, DailyTrafficUsage.usage_day >= start,
        DailyTrafficUsage.usage_day <= today,
    ).all()
    labels = {c.id: c.account_label for c in user.credentials}
    days = {}
    credential_days = {}
    current = []
    for row in records:
        bucket = days.setdefault(row.usage_day, {"day": row.usage_day, "in_bytes": 0, "out_bytes": 0, "instance_count": 0})
        bucket["in_bytes"] += row.network_in_bytes
        bucket["out_bytes"] += row.network_out_bytes
        bucket["instance_count"] += 1
        cred_bucket = credential_days.setdefault((row.usage_day, row.credential_id), {
            "day": row.usage_day, "credential_id": row.credential_id,
            "account_label": labels.get(row.credential_id), "in_bytes": 0, "out_bytes": 0, "instance_count": 0,
        })
        cred_bucket["in_bytes"] += row.network_in_bytes
        cred_bucket["out_bytes"] += row.network_out_bytes
        cred_bucket["instance_count"] += 1
        if row.usage_day == today:
            current.append({
                "name": row.instance_name, "region": row.region, "credential_id": row.credential_id,
                "account_label": labels.get(row.credential_id),
                "in_gb": bytes_to_gb(row.network_in_bytes), "out_gb": bytes_to_gb(row.network_out_bytes),
                "total_gb": bytes_to_gb(row.network_in_bytes + row.network_out_bytes),
                "last_synced_at": row.last_synced_at.replace(tzinfo=timezone.utc),
            })
    return {
        "today": today, "timezone": "Asia/Shanghai", "instances": current,
        "days": [{
            "day": day, "in_gb": bytes_to_gb(b["in_bytes"]), "out_gb": bytes_to_gb(b["out_bytes"]),
            "total_gb": bytes_to_gb(b["in_bytes"] + b["out_bytes"]), "instance_count": b["instance_count"],
        } for day, b in sorted(days.items())],
        "by_credential": [{
            "day": b["day"], "credential_id": b["credential_id"], "account_label": b["account_label"],
            "in_gb": bytes_to_gb(b["in_bytes"]), "out_gb": bytes_to_gb(b["out_bytes"]),
            "total_gb": bytes_to_gb(b["in_bytes"] + b["out_bytes"]), "instance_count": b["instance_count"],
        } for _, b in sorted(credential_days.items())],
        "last_synced_at": max((r.last_synced_at.replace(tzinfo=timezone.utc) for r in records), default=None),
        "note": "按北京时间自然日汇总 AWS 入站+出站指标；未采集日期不补零。指标存在延迟，非实时账单。",
    }
