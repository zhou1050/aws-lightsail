from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from app.services import lightsail as ls

METRICS = {
    "cpu_percent": ("CPUUtilization", "Percent", "Average"),
    "network_in_bytes": ("NetworkIn", "Bytes", "Sum"),
    "network_out_bytes": ("NetworkOut", "Bytes", "Sum"),
    "disk_read_bytes": ("DiskReadBytes", "Bytes", "Sum"),
    "disk_write_bytes": ("DiskWriteBytes", "Bytes", "Sum"),
}


_metric_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="performance-read")


def series(ak, sk, region, name, start, end, period):
    client = ls.make_client(ak, sk, region)
    points, errors = {}, {}
    pending = {
        key: _metric_pool.submit(
            client.get_instance_metric_data, instanceName=name, metricName=metric,
            unit=unit, statistics=[statistic], startTime=start, endTime=end, period=period,
        )
        for key, (metric, unit, statistic) in METRICS.items()
    }
    for key, (metric, unit, statistic) in METRICS.items():
        try:
            response = pending[key].result()
            for point in response.get("metricData", []):
                ts, value = point.get("timestamp"), point.get(statistic.lower())
                if ts is None or value is None:
                    continue
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=timezone.utc)
                points.setdefault(ts, {"timestamp": ts})[key] = value
        except Exception:
            errors[key] = f"{metric} 暂不可用，请核对 AWS 区域支持与读取指标权限"
    return {"points": [points[ts] for ts in sorted(points)], "errors": errors, "period_seconds": period}
