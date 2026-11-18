import boto3
from botocore.exceptions import BotoCoreError, ClientError

from app.services import billing
from app.services import lightsail as ls


def client_for(access_key: str, secret_key: str):
    return boto3.client(
        "freetier", region_name="us-east-1", aws_access_key_id=access_key,
        aws_secret_access_key=secret_key, config=billing.READ_CONFIG,
    )


def _error(error: Exception, permission: str) -> ls.LightsailError:
    if isinstance(error, ClientError):
        code = error.response.get("Error", {}).get("Code")
        if code in {"AccessDeniedException", "AccessDenied", "UnauthorizedOperation"}:
            return ls.LightsailError(f"AWS 权限不足，需要 {permission}。", code="AccessDenied")
        if code == "ResourceNotFoundException":
            return ls.LightsailError("AWS 未提供该账户的 Free Tier 计划记录，请在 AWS 控制台确认账户计划。")
        if code == "ValidationException":
            return ls.LightsailError("AWS 未接受升级请求，请在 AWS 控制台核对该账户的升级条件。")
        if code in {"ThrottlingException", "Throttling"}:
            return ls.LightsailError("AWS 查询限流，请稍后重试。")
    return ls.LightsailError("AWS 计划状态暂时无法读取，请稍后刷新或在 AWS 控制台核对。")


def get_plan(access_key: str, secret_key: str) -> dict | None:
    try:
        return billing._free_tier_plan(client_for(access_key, secret_key))
    except (ClientError, BotoCoreError, KeyError, ArithmeticError) as exc:
        raise _error(exc, "freetier:GetAccountPlanState") from exc


def upgrade(access_key: str, secret_key: str) -> dict:
    client = client_for(access_key, secret_key)
    try:
        current = billing._free_tier_plan(client)
    except (ClientError, BotoCoreError, KeyError, ArithmeticError) as exc:
        raise _error(exc, "freetier:GetAccountPlanState") from exc
    if current is None:
        raise ls.LightsailError("AWS 未提供该账户的 Free Tier 计划记录，请在 AWS 控制台确认。")
    if current["plan_type"] == "PAID":
        return {"plan_type": "PAID", "status": current["status"], "message": "该账户已是付费计划"}
    if current["plan_type"] != "FREE":
        raise ls.LightsailError("账户计划类型未确认，请先刷新状态。")

    try:
        result = client.upgrade_account_plan(accountPlanType="PAID")
    except (ClientError, BotoCoreError) as exc:
        # A transport failure can happen after AWS has applied the upgrade.
        if isinstance(exc, ClientError) and exc.response.get("Error", {}).get("Code") in {
            "AccessDeniedException", "AccessDenied", "UnauthorizedOperation", "ValidationException", "ResourceNotFoundException",
        }:
            raise _error(exc, "freetier:UpgradeAccountPlan") from exc
        try:
            state = billing._free_tier_plan(client)
        except (ClientError, BotoCoreError, KeyError, ArithmeticError):
            state = None
        if state and state["plan_type"] == "PAID":
            return {"plan_type": "PAID", "status": state["status"], "message": "已核实升级为付费计划"}
        raise ls.LightsailError(
            "升级请求结果未确认，请先刷新计划状态或到 AWS 控制台核对，再决定是否重试。",
            code="UpgradeStatusUnknown",
        ) from exc

    if result.get("accountPlanType") != "PAID":
        raise ls.LightsailError("AWS 返回的升级状态尚未确认为付费计划，请刷新状态核对。", code="UpgradeStatusUnknown")
    return {"plan_type": "PAID", "status": result["accountPlanStatus"], "message": "已升级为付费计划"}
