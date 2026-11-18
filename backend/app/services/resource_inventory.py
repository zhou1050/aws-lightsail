from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timezone

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from app.services import lightsail as ls

CONFIG = Config(connect_timeout=4, read_timeout=12, retries={"total_max_attempts": 1})


def client_for(service: str, access_key: str, secret_key: str, region: str):
    return boto3.session.Session().client(
        service, region_name=region, aws_access_key_id=access_key,
        aws_secret_access_key=secret_key, config=CONFIG,
    )


def enabled_regions(access_key: str, secret_key: str) -> list[str]:
    try:
        client = client_for("account", access_key, secret_key, "us-east-1")
        names = []
        token = None
        while True:
            page = client.list_regions(**({"NextToken": token} if token else {}))
            names.extend(
                row["RegionName"] for row in page.get("Regions", [])
                if row["RegionOptStatus"] in {"ENABLED", "ENABLED_BY_DEFAULT"}
            )
            token = page.get("NextToken")
            if not token:
                break
        return sorted(set(names))
    except Exception:
        try:
            page = client_for("ec2", access_key, secret_key, "us-east-1").describe_regions(AllRegions=True)
            return sorted(
                row["RegionName"] for row in page["Regions"]
                if row.get("OptInStatus") in {"opted-in", "opt-in-not-required"}
            )
        except Exception as exc:
            raise ls.LightsailError(
                "无法读取账户可用区域，请检查 account:ListRegions 或 ec2:DescribeRegions 权限"
            ) from exc


@dataclass(frozen=True)
class ResourceType:
    service: str
    operation: str
    result_key: str
    kind: str
    id_field: str
    state_field: str = ""
    arn_field: str = ""
    created_field: str = ""
    token_in: str = ""
    token_out: str = ""


TYPES = [
    ResourceType(
        "ec2", "describe_instances", "Reservations",
        "EC2 实例", "InstanceId",
        state_field="State", created_field="LaunchTime",
        token_in="NextToken", token_out="NextToken",
    ),
    ResourceType(
        "ec2", "describe_volumes", "Volumes",
        "EBS 磁盘", "VolumeId",
        state_field="State", created_field="CreateTime",
        token_in="NextToken", token_out="NextToken",
    ),
    ResourceType(
        "ec2", "describe_snapshots", "Snapshots",
        "EBS 快照", "SnapshotId",
        state_field="State", created_field="StartTime",
        token_in="NextToken", token_out="NextToken",
    ),
    ResourceType(
        "ec2", "describe_addresses", "Addresses",
        "弹性 IP", "AllocationId",
    ),
    ResourceType(
        "rds", "describe_db_instances", "DBInstances",
        "RDS 实例", "DBInstanceIdentifier",
        state_field="DBInstanceStatus", arn_field="DBInstanceArn",
        created_field="InstanceCreateTime", token_in="Marker",
        token_out="Marker",
    ),
    ResourceType(
        "rds", "describe_db_clusters", "DBClusters",
        "数据库集群", "DBClusterIdentifier",
        state_field="Status", arn_field="DBClusterArn",
        created_field="ClusterCreateTime", token_in="Marker",
        token_out="Marker",
    ),
    ResourceType(
        "lightsail", "get_instances", "instances",
        "Lightsail 实例", "name",
        state_field="state", arn_field="arn",
        created_field="createdAt", token_in="pageToken",
        token_out="nextPageToken",
    ),
    ResourceType(
        "lightsail", "get_static_ips", "staticIps",
        "Lightsail 静态 IP", "name",
        arn_field="arn", created_field="createdAt",
        token_in="pageToken", token_out="nextPageToken",
    ),
    ResourceType(
        "lightsail", "get_disks", "disks",
        "Lightsail 磁盘", "name",
        state_field="state", arn_field="arn",
        created_field="createdAt", token_in="pageToken",
        token_out="nextPageToken",
    ),
    ResourceType(
        "lightsail", "get_disk_snapshots", "diskSnapshots",
        "Lightsail 磁盘快照", "name",
        state_field="state", arn_field="arn",
        created_field="createdAt", token_in="pageToken",
        token_out="nextPageToken",
    ),
    ResourceType(
        "lightsail", "get_instance_snapshots", "instanceSnapshots",
        "Lightsail 实例快照", "name",
        state_field="state", arn_field="arn",
        created_field="createdAt", token_in="pageToken",
        token_out="nextPageToken",
    ),
    ResourceType(
        "lightsail", "get_relational_databases", "relationalDatabases",
        "Lightsail 数据库", "name",
        state_field="state", arn_field="arn",
        created_field="createdAt", token_in="pageToken",
        token_out="nextPageToken",
    ),
    ResourceType(
        "lightsail", "get_relational_database_snapshots", "relationalDatabaseSnapshots",
        "Lightsail 数据库快照", "name",
        state_field="state", arn_field="arn",
        created_field="createdAt", token_in="pageToken",
        token_out="nextPageToken",
    ),
    ResourceType(
        "lightsail", "get_load_balancers", "loadBalancers",
        "Lightsail 负载均衡", "name",
        state_field="state", arn_field="arn",
        created_field="createdAt", token_in="pageToken",
        token_out="nextPageToken",
    ),
]


def _resource(spec: ResourceType, raw: dict, region: str) -> dict:
    identifier = str(raw.get(spec.id_field) or raw.get("PublicIp") or "")
    tags = {tag.get("Key"): tag.get("Value") for tag in (raw.get("Tags") or [])}
    name = tags.get("Name")
    state = raw.get(spec.state_field) if spec.state_field else None
    if isinstance(state, dict):
        state = state.get("Name") or state.get("name")
    address = raw.get("PublicIpAddress") or raw.get("PublicIp") or raw.get("publicIpAddress") or raw.get("ipAddress")
    if spec.kind == "弹性 IP":
        state = "已绑定" if raw.get("AssociationId") else "未绑定"
    if spec.kind == "Lightsail 静态 IP":
        state = "已绑定" if raw.get("isAttached") else "未绑定"
    return {
        "service": spec.service,
        "kind": spec.kind,
        "region": region,
        "resource_id": identifier,
        "name": name or identifier,
        "state": state,
        "public_ip": address,
        "arn": raw.get(spec.arn_field) if spec.arn_field else None,
        "created_at": raw.get(spec.created_field) if spec.created_field else None,
    }


def collect_type(spec: ResourceType, access_key: str, secret_key: str, region: str) -> tuple[list[dict], dict | None]:
    items = []
    token = None
    try:
        client = client_for(spec.service, access_key, secret_key, region)
        while True:
            params = {"OwnerIds": ["self"]} if spec.operation == "describe_snapshots" else {}
            if token:
                params[spec.token_in] = token
            page = getattr(client, spec.operation)(**params)
            records = page.get(spec.result_key, [])
            if spec.operation == "describe_instances":
                records = [instance for reservation in records for instance in reservation.get("Instances", [])]
            items.extend(_resource(spec, raw, region) for raw in records)
            token = page.get(spec.token_out) if spec.token_out else None
            if not token:
                break
        return items, None
    except Exception as exc:
        return items, query_error(spec.service, spec.operation, region, exc)


def query_error(service: str, operation: str, region: str, exc: Exception) -> dict:
    code = exc.response.get("Error", {}).get("Code", "AWS错误") if isinstance(exc, ClientError) else "连接或响应异常"
    message = "读取权限不足" if code in {"AccessDenied", "AccessDeniedException", "UnauthorizedOperation", "AuthorizationError"} else "本次查询失败，可稍后重试"
    return {"service": service, "operation": operation, "region": region, "code": code, "message": message}


def collect_buckets(access_key: str, secret_key: str, region: str | None) -> tuple[list[dict], dict | None]:
    items = []
    try:
        client = client_for("s3", access_key, secret_key, "us-east-1")
        token = None
        while True:
            params = {"MaxBuckets": 1000}
            if token:
                params["ContinuationToken"] = token
            page = client.list_buckets(**params)
            for bucket in page.get("Buckets", []):
                bucket_region = bucket.get("BucketRegion") or "unknown"
                if region and bucket_region != region:
                    continue
                items.append({
                    "service": "s3", "kind": "S3 通用存储桶", "region": bucket_region,
                    "resource_id": bucket["Name"], "name": bucket["Name"],
                    "state": None, "public_ip": None, "arn": bucket.get("BucketArn"),
                    "created_at": bucket.get("CreationDate"),
                })
            token = page.get("ContinuationToken")
            if not token:
                break
        return items, None
    except Exception as exc:
        return items, query_error("s3", "list_buckets", "global", exc)


def scan(access_key: str, secret_key: str, region: str | None = None) -> dict:
    regions = enabled_regions(access_key, secret_key)
    if region and region not in regions:
        raise ls.LightsailError("所选区域未启用或不可用，请先在区域管理中核对")
    target_regions = [region] if region else regions
    errors = []
    try:
        supported_lightsail = {row["name"] for row in ls.get_regions(access_key, secret_key)}
    except Exception as exc:
        supported_lightsail = set()
        errors.append(query_error("lightsail", "get_regions", "global", exc))
    discovery_failures = len(errors)
    jobs = [(spec, name) for name in target_regions for spec in TYPES
            if spec.service != "lightsail" or name in supported_lightsail]
    items = []
    completed = 0
    with ThreadPoolExecutor(max_workers=8) as executor:
        futures = [executor.submit(collect_type, spec, access_key, secret_key, name) for spec, name in jobs]
        futures.append(executor.submit(collect_buckets, access_key, secret_key, region))
        for future in as_completed(futures):
            try:
                resources, error = future.result()
            except Exception as exc:
                raise ls.LightsailError("资源查询连接初始化失败，请核对凭证后重试") from exc
            items.extend(resources)
            if error:
                errors.append(error)
            else:
                completed += 1
    unique = {(row["service"], row["kind"], row["region"], row["resource_id"]): row for row in items}
    return {
        "items": sorted(unique.values(), key=lambda row: (row["service"], row["region"], row["kind"], row["name"])),
        "errors": sorted(errors, key=lambda error: (error["service"], error["region"], error["operation"])),
        "scanned_at": datetime.now(timezone.utc),
        "regions": target_regions,
        "successful_queries": completed,
        "total_queries": len(jobs) + 1 + discovery_failures,
    }
