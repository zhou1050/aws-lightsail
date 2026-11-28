"""Lightsail quota requests. Contract: AWS Service Quotas API, 2019-06-24."""
import math
import re

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from app.services.billing import READ_CONFIG
from app.services import lightsail as ls


def client_for(access_key: str, secret_key: str, region: str):
    if not re.fullmatch(r"[a-z]{2}(?:-[a-z]+)+-\d+", region):
        raise ls.LightsailError("地区格式无效")
    return boto3.client(
        "service-quotas", region_name=region, aws_access_key_id=access_key,
        aws_secret_access_key=secret_key, config=READ_CONFIG,
    )


def _error(exc: Exception, action: str) -> ls.LightsailError:
    if isinstance(exc, ClientError):
        code = exc.response.get("Error", {}).get("Code", "")
        if code in {"AccessDenied", "AccessDeniedException", "DependencyAccessDeniedException"}:
            return ls.LightsailError(
                f"AWS 权限不足，请检查 servicequotas:{action} 权限；提交时还需允许 Service Quotas 创建支持工单。",
                code="AccessDenied",
            )
        if code == "ResourceAlreadyExistsException":
            return ls.LightsailError("该配额已有申请，请刷新申请记录后查看。")
        if code == "NoSuchResourceException":
            return ls.LightsailError("AWS 未提供该地区的可申请配额，请通过 AWS 支持中心提交。")
        return ls.LightsailError(f"AWS 未接受配额操作（{code}），请刷新记录或到 AWS 控制台核对。")
    return ls.LightsailError("AWS 配额接口暂时无法连接，请稍后刷新。")


def _pages(client, operation: str, key: str, **kwargs) -> list[dict]:
    result = []
    token = None
    while True:
        page = getattr(client, operation)(**kwargs, **({"NextToken": token} if token else {}))
        result.extend(page.get(key, []))
        token = page.get("NextToken")
        if not token:
            return result


def request_item(raw: dict) -> dict:
    return {
        "request_id": raw["Id"], "case_id": raw.get("CaseId") or None,
        "quota_code": raw.get("QuotaCode"), "quota_name": raw.get("QuotaName"),
        "desired_value": raw.get("DesiredValue"), "status": raw.get("Status") or "UNKNOWN",
        "created_at": raw.get("Created"), "updated_at": raw.get("LastUpdated"),
    }


def overview(access_key: str, secret_key: str, region: str) -> dict:
    client = client_for(access_key, secret_key, region)
    result = {"region": region, "quotas": [], "requests": [], "errors": []}
    try:
        rows = _pages(client, "list_service_quotas", "Quotas", ServiceCode="lightsail")
        result["quotas"] = [{
            "code": row["QuotaCode"], "name": row["QuotaName"], "value": row.get("Value"),
            "adjustable": bool(row.get("Adjustable")), "unit": row.get("Unit"),
        } for row in rows]
    except (ClientError, BotoCoreError) as exc:
        result["errors"].append(_error(exc, "ListServiceQuotas").message)
    try:
        rows = _pages(client, "list_requested_service_quota_change_history", "RequestedQuotas", ServiceCode="lightsail")
        result["requests"] = [request_item(row) for row in rows]
    except (ClientError, BotoCoreError) as exc:
        result["errors"].append(_error(exc, "ListRequestedServiceQuotaChangeHistory").message)
    return result


def submit(access_key: str, secret_key: str, region: str, quota_code: str, desired_value: float) -> dict:
    if not math.isfinite(desired_value) or not 0 < desired_value <= 10_000_000_000:
        raise ls.LightsailError("申请配额必须为大于 0 的有限数值")
    client = client_for(access_key, secret_key, region)
    try:
        quota = client.get_service_quota(ServiceCode="lightsail", QuotaCode=quota_code)["Quota"]
        if not quota.get("Adjustable") or quota.get("Value") is None:
            raise ls.LightsailError("该配额当前不能通过接口申请，请到 AWS 支持中心提交。")
        if desired_value <= float(quota["Value"]):
            raise ls.LightsailError("申请的是新的总配额，必须大于当前配额。")
        requests = _pages(
            client, "list_requested_service_quota_change_history_by_quota", "RequestedQuotas",
            ServiceCode="lightsail", QuotaCode=quota_code,
        )
        pending = next((row for row in requests if row.get("Status") in {"PENDING", "CASE_OPENED"}), None)
        if pending:
            return {**request_item(pending), "already_pending": True}
    except (ClientError, BotoCoreError) as exc:
        raise _error(exc, "GetServiceQuota / ListRequestedServiceQuotaChangeHistoryByQuota") from exc
    try:
        response = client.request_service_quota_increase(
            ServiceCode="lightsail", QuotaCode=quota_code, DesiredValue=desired_value,
            SupportCaseAllowed=True,
        )
        return {**request_item(response["RequestedQuota"]), "already_pending": False}
    except ClientError as exc:
        if exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0) >= 500:
            raise ls.LightsailError("提交结果未确认，请刷新申请记录并到 AWS 核对，避免重复提交。", code="QuotaRequestUnknown") from exc
        raise _error(exc, "RequestServiceQuotaIncrease") from exc
    except (BotoCoreError, KeyError) as exc:
        raise ls.LightsailError("提交结果未确认，请刷新申请记录并到 AWS 核对，避免重复提交。", code="QuotaRequestUnknown") from exc
