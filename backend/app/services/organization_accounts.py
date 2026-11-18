import boto3
from botocore.exceptions import BotoCoreError, ClientError

from app.services import billing
from app.services import lightsail as ls


def client_for(service: str, access_key: str, secret_key: str):
    return boto3.client(
        service, region_name="us-east-1", aws_access_key_id=access_key,
        aws_secret_access_key=secret_key, config=billing.READ_CONFIG,
    )


def _error(exc: Exception, operation: str) -> ls.LightsailError:
    if isinstance(exc, ClientError):
        error = exc.response.get("Error", {})
        code = error.get("Code", "AWS错误")
        if code in {"AccessDenied", "AccessDeniedException", "UnauthorizedOperation"}:
            return ls.LightsailError(f"读取或创建权限不足，需要 organizations:{operation}。", code="AccessDenied")
        reason = exc.response.get("Reason") or error.get("Reason")
        return ls.LightsailError(f"AWS 未接受此操作（{code}{' / ' + reason if reason else ''}），请核对组织状态、账户配额和计费条件。")
    return ls.LightsailError("AWS 组织接口暂时无法连接，请稍后刷新。")


def context(access_key: str, secret_key: str) -> tuple[object, dict]:
    client = client_for("organizations", access_key, secret_key)
    try:
        account_id = client_for("sts", access_key, secret_key).get_caller_identity()["Account"]
        try:
            org = client.describe_organization()["Organization"]
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "AWSOrganizationsNotInUseException":
                return client, {"account_id": account_id, "organization": None, "is_management_account": False}
            raise
        management = org.get("ManagementAccountId") or org.get("MasterAccountId")
        return client, {
            "account_id": account_id,
            "organization": {"id": org["Id"], "management_account_id": management, "feature_set": org.get("FeatureSet")},
            "is_management_account": account_id == management,
        }
    except (ClientError, BotoCoreError, KeyError) as exc:
        raise _error(exc, "DescribeOrganization") from exc


def _pages(client, operation: str, result_key: str) -> list[dict]:
    rows = []
    token = None
    while True:
        page = getattr(client, operation)(**({"NextToken": token} if token else {}))
        rows.extend(page.get(result_key, []))
        token = page.get("NextToken")
        if not token:
            return rows


def request_status(raw: dict) -> dict:
    return {
        "request_id": raw["Id"],
        "account_name": raw.get("AccountName"),
        "state": raw.get("State") or "UNKNOWN",
        "account_id": raw.get("AccountId"),
        "requested_at": raw.get("RequestedTimestamp"),
        "completed_at": raw.get("CompletedTimestamp"),
        "failure_reason": raw.get("FailureReason"),
    }


def overview(access_key: str, secret_key: str) -> dict:
    client, result = context(access_key, secret_key)
    result.update(accounts=[], requests=[], errors=[])
    if not result["is_management_account"]:
        return result
    try:
        rows = _pages(client, "list_accounts", "Accounts")
        result["accounts"] = [{
            "id": row["Id"], "name": row["Name"], "email": row.get("Email"),
            "state": row.get("State") or row.get("Status") or "UNKNOWN",
            "joined_at": row.get("JoinedTimestamp"),
        } for row in rows]
    except (ClientError, BotoCoreError, KeyError) as exc:
        result["errors"].append(_error(exc, "ListAccounts").message)
    try:
        result["requests"] = [
            request_status(row) for row in _pages(client, "list_create_account_status", "CreateAccountStatuses")
        ]
    except (ClientError, BotoCoreError, KeyError) as exc:
        result["errors"].append(_error(exc, "ListCreateAccountStatus").message)
    return result


def create_account(access_key: str, secret_key: str, name: str, email: str) -> dict:
    client, info = context(access_key, secret_key)
    if not info["is_management_account"]:
        raise ls.LightsailError("只能使用 AWS 组织的管理账户凭证创建子账户，请先绑定管理账户凭证。")
    try:
        result = client.create_account(AccountName=name, Email=email)
    except ClientError as exc:
        raise _error(exc, "CreateAccount") from exc
    except BotoCoreError as exc:
        raise ls.LightsailError("创建请求结果未确认，请刷新创建记录并在 AWS 控制台核对该邮箱，避免重复提交。", code="CreateAccountStatusUnknown") from exc
    try:
        return request_status(result["CreateAccountStatus"])
    except KeyError as exc:
        raise ls.LightsailError("AWS 未返回完整创建请求信息，请在 AWS 控制台核对后刷新。", code="CreateAccountStatusUnknown") from exc
