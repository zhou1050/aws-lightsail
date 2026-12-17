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


def support_client_for(access_key: str, secret_key: str):
    return boto3.client(
        "support", region_name="us-east-1", aws_access_key_id=access_key,
        aws_secret_access_key=secret_key, config=READ_CONFIG,
    )


def close_case(access_key: str, secret_key: str, region: str, request_id: str) -> dict:
    """Resolve only the case AWS associates with this account's Lightsail request.

    Closing a Support case does not imply quota withdrawal or approval. Always
    leave the quota status to Service Quotas; its synchronization can be delayed.
    """
    client = client_for(access_key, secret_key, region)
    try:
        raw = client.get_requested_service_quota_change(RequestId=request_id)["RequestedQuota"]
    except (ClientError, BotoCoreError) as exc:
        raise _error(exc, "GetRequestedServiceQuotaChange") from exc
    if raw.get("ServiceCode") != "lightsail":
        raise ls.LightsailError("该申请不属于 Lightsail，不能从此处关闭工单。")
    if raw.get("Status") == "CASE_CLOSED":
        return {"request_id": request_id, "already_closed": True,
                "message": "AWS 显示工单已关闭，请刷新配额状态确认能否重新申请。"}
    if raw.get("Status") not in {"PENDING", "CASE_OPENED"}:
        raise ls.LightsailError("申请已结束或状态未知，请刷新记录后核对，无需关闭工单。")
    case_id = raw.get("CaseId")
    if not case_id:
        raise ls.LightsailError("AWS 尚未建立工单；没有可关闭的工单，请等待或联系 AWS 支持。")
    support = support_client_for(access_key, secret_key)
    try:
        # Service Quotas can return the numeric Support displayId, whereas
        # ResolveCase expects the opaque caseId. Resolve the mapping first.
        lookup = {"displayId": case_id} if case_id.isdigit() else {"caseIdList": [case_id]}
        response = support.describe_cases(
            **lookup, includeResolvedCases=True, includeCommunications=False,
        )
        cases = [row for row in response.get("cases", [])
                 if case_id in {row.get("caseId"), row.get("displayId")}]
        if len(cases) != 1 or not cases[0].get("caseId"):
            raise ls.LightsailError("未能唯一匹配 AWS 工单，未执行关闭；请到 AWS 支持中心核对。")
        case = cases[0]
        if case.get("status") == "resolved":
            return {"request_id": request_id, "already_closed": True,
                    "message": "支持工单已关闭，但配额申请状态可能尚未同步，请刷新记录。"}
        result = support.resolve_case(caseId=case["caseId"])
        if result.get("finalCaseStatus") != "resolved":
            raise ls.LightsailError("AWS 尚未确认工单已关闭，请先到支持中心核对，不要重复操作。")
    except (ClientError, BotoCoreError) as exc:
        code = exc.response.get("Error", {}).get("Code", "") if isinstance(exc, ClientError) else ""
        if code == "SubscriptionRequiredException":
            raise ls.LightsailError(
                "当前账户的支持计划不允许调用 AWS Support API，未通过接口关闭工单。请点击“前往 AWS 工单”，在支持中心回复撤回申请并处理关闭。",
                code="SupportPlanRequired",
            ) from exc
        if code in {"AccessDenied", "AccessDeniedException"}:
            raise ls.LightsailError(
                "AWS 工单权限不足，未通过接口关闭工单；需要 support:DescribeCases 和 support:ResolveCase 权限，或前往 AWS 支持中心处理。",
                code="AccessDenied",
            ) from exc
        raise ls.LightsailError("工单关闭结果未确认，请前往 AWS 支持中心核对后再操作。") from exc
    return {"request_id": request_id, "already_closed": False,
            "message": "AWS 已确认支持工单关闭。关闭工单不等于配额已撤回；请刷新申请记录，待旧申请结束后再申请。"}


def _communication_error(exc: Exception, sending: bool = False) -> ls.LightsailError:
    code = exc.response.get("Error", {}).get("Code", "") if isinstance(exc, ClientError) else ""
    if code == "SubscriptionRequiredException":
        return ls.LightsailError(
            "当前账户的支持计划不支持 AWS Support API。控制台可用不代表 API 可用；请前往 AWS 工单查看和回复。",
            code="SupportPlanRequired",
        )
    if code in {"AccessDenied", "AccessDeniedException"}:
        permission = "support:DescribeCases、support:AddCommunicationToCase" if sending else "support:DescribeCases、support:DescribeCommunications"
        return ls.LightsailError(f"AWS 工单权限不足，需要 {permission} 权限。", code="AccessDenied")
    if code == "CaseIdNotFound":
        return ls.LightsailError("AWS 未找到该工单，请刷新配额记录或前往支持中心核对。", code="CaseNotFound")
    if sending:
        return ls.LightsailError("发送结果未确认，请先刷新消息并在 AWS 核对，避免重复发送。", code="CommunicationUnknown")
    return ls.LightsailError("工单消息暂时无法读取，请重试或前往 AWS 支持中心查看。", code="SupportReadFailed")


def _communication_case(access_key: str, secret_key: str, region: str, request_id: str):
    # Resolve only the case bound by AWS to this account's Lightsail request.
    client = client_for(access_key, secret_key, region)
    try:
        raw = client.get_requested_service_quota_change(RequestId=request_id)["RequestedQuota"]
    except (ClientError, BotoCoreError) as exc:
        raise _error(exc, "GetRequestedServiceQuotaChange") from exc
    if raw.get("ServiceCode") != "lightsail":
        raise ls.LightsailError("该申请不属于 Lightsail，不能从此处访问工单。")
    identifier = raw.get("CaseId")
    if not identifier:
        raise ls.LightsailError("AWS 尚未建立该申请的工单，请刷新申请记录。")
    support = support_client_for(access_key, secret_key)
    try:
        lookup = {"displayId": identifier} if identifier.isdigit() else {"caseIdList": [identifier]}
        response = support.describe_cases(**lookup, includeResolvedCases=True, includeCommunications=False)
        cases = [case for case in response.get("cases", []) if identifier in {case.get("caseId"), case.get("displayId")}]
        if len(cases) != 1 or not cases[0].get("caseId"):
            raise ls.LightsailError("未能唯一匹配该申请对应的 AWS 工单，请前往支持中心核对。")
    except (ClientError, BotoCoreError) as exc:
        raise _communication_error(exc) from exc
    return support, cases[0]


def communications(access_key: str, secret_key: str, region: str, request_id: str, next_token: str | None = None) -> dict:
    support, case = _communication_case(access_key, secret_key, region, request_id)
    try:
        page = support.describe_communications(
            caseId=case["caseId"], maxResults=50,
            **({"nextToken": next_token} if next_token else {}),
        )
    except (ClientError, BotoCoreError) as exc:
        raise _communication_error(exc) from exc
    return {
        "case": {"display_id": case.get("displayId"), "subject": case.get("subject"), "status": case.get("status")},
        "communications": [{
            "body": row.get("body", ""), "submitted_by": row.get("submittedBy", ""),
            "created_at": row.get("timeCreated", ""),
            "attachments": [item.get("fileName", "") for item in (row.get("attachments") or row.get("attachmentSet") or [])],
        } for row in page.get("communications", [])],
        "next_token": page.get("nextToken") or None,
    }


def send_communication(access_key: str, secret_key: str, region: str, request_id: str, message: str) -> dict:
    if not message.strip() or len(message) > 8000:
        raise ls.LightsailError("请输入 1–8000 字符的消息。")
    support, case = _communication_case(access_key, secret_key, region, request_id)
    if case.get("status") == "resolved":
        raise ls.LightsailError("工单已解决，当前仅支持查看；如需重新打开，请前往 AWS 支持中心。")
    # READ_CONFIG also disables SDK retries: never replay a possibly delivered message.
    try:
        result = support.add_communication_to_case(caseId=case["caseId"], communicationBody=message)
    except (ClientError, BotoCoreError) as exc:
        raise _communication_error(exc, sending=True) from exc
    if result.get("result") is not True:
        raise ls.LightsailError("AWS 未确认发送成功，请刷新消息并核对后再操作。", code="CommunicationUnknown")
    return {"message": "AWS 已确认消息发送成功。"}
