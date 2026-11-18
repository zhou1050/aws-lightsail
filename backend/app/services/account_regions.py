import boto3

from app.services import lightsail as ls


def _client(access_key: str, secret_key: str):
    return boto3.client(
        "account", region_name="us-east-1",
        aws_access_key_id=access_key, aws_secret_access_key=secret_key,
        config=ls.AWS_CLIENT_CONFIG,
    )


def _raise(error: Exception) -> None:
    from botocore.exceptions import ClientError

    if isinstance(error, ClientError) and error.response.get("Error", {}).get("Code") in {
        "AccessDeniedException", "AccessDenied", "UnauthorizedOperation",
    }:
        raise ls.LightsailError(
            "区域管理权限不足，请为当前 AWS 凭证授权 account:ListRegions、account:GetRegionOptStatus 和 account:EnableRegion。",
            code="AccessDenied",
        ) from error
    ls._raise_from_aws(error)


def list_regions(access_key: str, secret_key: str) -> list[dict]:
    supported = ls.get_regions(access_key, secret_key)
    client = _client(access_key, secret_key)
    statuses = {}
    try:
        token = None
        while True:
            page = client.list_regions(**({"NextToken": token} if token else {}))
            statuses.update({item["RegionName"]: item["RegionOptStatus"] for item in page.get("Regions", [])})
            token = page.get("NextToken")
            if not token:
                break
    except Exception as exc:
        _raise(exc)
    return [
        {"name": region["name"], "display_name": region.get("display_name") or region["name"],
         "status": statuses.get(region["name"], "UNKNOWN")}
        for region in supported
    ]


def enable_region(access_key: str, secret_key: str, region: str) -> dict:
    if region not in {item["name"] for item in ls.get_regions(access_key, secret_key)}:
        raise ls.LightsailError("该区域未列入 Lightsail 支持的地区")
    client = _client(access_key, secret_key)
    try:
        status = client.get_region_opt_status(RegionName=region)["RegionOptStatus"]
        if status in {"ENABLED", "ENABLED_BY_DEFAULT"}:
            return {"status": status, "message": "该区域已启用"}
        if status == "ENABLING":
            return {"status": status, "message": "AWS 正在启用该区域，请等待完成"}
        if status != "DISABLED":
            raise ls.LightsailError("该区域当前正在变更或状态未知，请稍后刷新")
        client.enable_region(RegionName=region)
        return {"status": "ENABLING", "message": "已向 AWS 提交区域启用请求，完成后即可开通实例"}
    except ls.LightsailError:
        raise
    except Exception as exc:
        _raise(exc)
