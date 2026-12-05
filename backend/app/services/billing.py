from calendar import monthrange
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

READ_CONFIG = Config(connect_timeout=5, read_timeout=15, retries={"total_max_attempts": 1})


def _error_message(error: Exception, permission: str) -> str:
    if isinstance(error, ClientError):
        code = error.response.get("Error", {}).get("Code")
        if code in {"AccessDenied", "AccessDeniedException", "UnauthorizedOperation"}:
            return f"AWS 拒绝访问，请检查该凭证的 {permission} 权限及账户的账单访问设置。"
        if code in {"DataUnavailableException", "BillingViewHealthStatusException"}:
            return "AWS 消费数据暂未就绪，请检查 Cost Explorer 是否已启用。"
        if code in {"Throttling", "ThrottlingException", "LimitExceededException"}:
            return "AWS 查询限流，请稍后重试。"
    return "AWS 暂时无法返回此数据，请稍后重试或在 AWS 控制台查看。"


def _balances(client, account: str, now: datetime) -> list[dict]:
    payload = client.get_credits(accountId=account, startDate=now - timedelta(days=364))
    balances: dict[str, dict] = {}
    for credit in payload["credits"]:
        if credit.get("creditType", "").casefold() != "promotion":
            continue
        if credit.get("creditStatus") == "DISABLED":
            continue
        expires = credit.get("endDate")
        starts = credit.get("startDate")
        if (expires and expires <= now) or (starts and starts > now):
            continue

        remaining = credit["remainingAmount"]
        amount = abs(Decimal(remaining["currencyAmount"]))
        if not amount:
            continue
        currency = remaining["currencyCode"]
        balance = balances.setdefault(currency, {
            "currency": currency,
            "remaining": Decimal(0),
            "estimated": Decimal(0),
            "nearest_expiry": None,
        })
        balance["remaining"] += amount
        estimate = credit.get("estimatedAmount")
        if estimate and estimate.get("currencyCode") == currency and balance["estimated"] is not None:
            balance["estimated"] += abs(Decimal(estimate["currencyAmount"]))
            if not Decimal(estimate["currencyAmount"]):
                continue
        else:
            balance["estimated"] = None
        if expires and (balance["nearest_expiry"] is None or expires < balance["nearest_expiry"]):
            balance["nearest_expiry"] = expires
    return [balances[currency] for currency in sorted(balances)]


def _monthly_costs(client, account: str, now: datetime) -> list[dict]:
    today = now.date()
    current = today.replace(day=1)
    previous = (current - timedelta(days=1)).replace(day=1)
    # AWS only reports elapsed days. On the first UTC day, only query last month.
    query = {
        "TimePeriod": {"Start": previous.isoformat(), "End": today.isoformat()},
        "Granularity": "MONTHLY",
        "Metrics": ["UnblendedCost"],
        "Filter": {"Dimensions": {"Key": "LINKED_ACCOUNT", "Values": [account]}},
        "GroupBy": [{"Type": "DIMENSION", "Key": "RECORD_TYPE"}],
    }
    periods: dict[tuple[str, str], dict] = {}
    while True:
        page = client.get_cost_and_usage(**query)
        for period in page["ResultsByTime"]:
            month = period["TimePeriod"]["Start"][:7]
            for group in period.get("Groups", []):
                metric = group["Metrics"]["UnblendedCost"]
                currency = metric["Unit"]
                result = periods.setdefault((month, currency), {
                    "month": month,
                    "currency": currency,
                    "before_credits": Decimal(0),
                    "net": Decimal(0),
                    "estimated": False,
                })
                amount = Decimal(metric["Amount"])
                result["net"] += amount
                if group["Keys"][0] not in {"Credit", "Refund"}:
                    result["before_credits"] += amount
                result["estimated"] |= period["Estimated"]
        token = page.get("NextPageToken")
        if not token:
            break
        query["NextPageToken"] = token
    return [periods[key] for key in sorted(periods)]


def _free_tier_plan(client) -> dict | None:
    try:
        plan = client.get_account_plan_state()
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ResourceNotFoundException":
            return None
        raise
    credit = plan.get("accountPlanRemainingCredits")
    return {
        "plan_type": plan["accountPlanType"],
        "status": plan["accountPlanStatus"],
        "remaining": Decimal(str(credit["amount"])) if credit else None,
        "currency": credit["unit"] if credit else None,
        "expires_at": plan.get("accountPlanExpirationDate"),
    }


def query_account(access_key: str, secret_key: str, *, include_costs: bool = True) -> dict:
    now = datetime.now(timezone.utc)
    previous = (now.date().replace(day=1) - timedelta(days=1))
    result = {
        "queried_at": now,
        "current_month": now.strftime("%Y-%m"),
        "previous_month": previous.strftime("%Y-%m"),
        "previous_month_days": monthrange(previous.year, previous.month)[1],
        "balances": None,
        "costs": None,
        "credit_error": None,
        "cost_error": None,
        "free_tier": None,
        "free_tier_error": None,
    }
    session = boto3.Session(
        aws_access_key_id=access_key, aws_secret_access_key=secret_key, region_name="us-east-1"
    )
    try:
        account = session.client("sts", config=READ_CONFIG).get_caller_identity()["Account"]
    except (ClientError, BotoCoreError) as error:
        message = _error_message(error, "sts:GetCallerIdentity")
        return {**result, "credit_error": message, "cost_error": message, "free_tier_error": message}

    try:
        result["balances"] = _balances(session.client("billing", config=READ_CONFIG), account, now)
    except (ClientError, BotoCoreError, KeyError, ArithmeticError) as error:
        result["credit_error"] = _error_message(error, "billing:GetCredits")

    try:
        if include_costs:
            result["costs"] = _monthly_costs(session.client("ce", config=READ_CONFIG), account, now)
    except (ClientError, BotoCoreError, KeyError, ArithmeticError) as error:
        result["cost_error"] = _error_message(error, "ce:GetCostAndUsage")

    try:
        result["free_tier"] = _free_tier_plan(session.client("freetier", config=READ_CONFIG))
    except (ClientError, BotoCoreError, KeyError, ArithmeticError) as error:
        result["free_tier_error"] = _error_message(error, "freetier:GetAccountPlanState")

    return result


def query_credits(access_key: str, secret_key: str, *, include_costs: bool = False) -> dict:
    result = query_account(access_key, secret_key, include_costs=include_costs)
    result['cost_query_performed'] = include_costs
    result["organization_role"] = "unknown"
    result["cash_balance_available"] = False
    session = boto3.Session(aws_access_key_id=access_key, aws_secret_access_key=secret_key, region_name="us-east-1")
    try:
        account = session.client("sts", config=READ_CONFIG).get_caller_identity()["Account"]
        result["account_id"] = account
        org = session.client("organizations", config=READ_CONFIG).describe_organization()["Organization"]
        result["organization_role"] = "management" if account == (org.get("ManagementAccountId") or org.get("MasterAccountId")) else "member"
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "AWSOrganizationsNotInUseException":
            result["organization_role"] = "standalone"
    except (BotoCoreError, KeyError):
        pass
    return result
