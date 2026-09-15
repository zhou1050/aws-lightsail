import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi import HTTPException

from app.routers import instances
from app.schemas import InstanceCreate
from app.services import xiaov2board


def _request(**overrides):
    values = {
        "region": "ap-northeast-1",
        "instance_name": "template-instance",
        "blueprint_id": "ubuntu_24_04",
        "bundle_id": "nano_3_0",
        "allocate_static_ip": True,
        "xiaov2board_template_id": 31,
        "monitor_enabled": True,
        "auto_change_ip": True,
    }
    values.update(overrides)
    return InstanceCreate(**values)


class InstanceTemplateCreateTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.encrypt_secret_patcher = patch.object(
            instances, "encrypt_secret", return_value="encrypted-password"
        )
        self.encrypt_secret_patcher.start()
        self.template_context_patcher = patch.object(
            instances.xiaov2board,
            "get_template_launch_context",
            return_value={
                "requirements": {
                    "cert_mode": None,
                    "needs_domain": False,
                    "needs_reality_sni": False,
                    "has_fixed_reality_sni": False,
                },
                "health": {"has_errors": False, "issues": []},
                "profile": None,
            },
        )
        self.template_context_patcher.start()

    def tearDown(self):
        self.template_context_patcher.stop()
        self.encrypt_secret_patcher.stop()

    async def test_recommended_auto_deploy_precreates_node_then_syncs_public_ip(self):
        user = SimpleNamespace(id=1, is_admin=True)
        credential = SimpleNamespace(id=2, account_label="test")
        setting = SimpleNamespace()
        db = MagicMock()
        lock = MagicMock()
        lock.acquire.return_value = True
        events: list[str] = []

        def create_aws(*_args, **_kwargs):
            events.append("aws")
            return {
                "name": "template-instance",
                "region": "ap-northeast-1",
                "static_ip_name": "template-instance-sip",
                "message": "实例已创建",
            }

        create_instance = MagicMock(side_effect=create_aws)

        def create_panel_node(*_args, **_kwargs):
            events.append("panel")
            return {"id": 44, "port": 443}

        def sync_panel_node(*_args, **_kwargs):
            events.append("sync")

        with (
            patch.object(instances, "_keys", return_value=("ak", "sk", credential)),
            patch.object(instances, "_validate_unique_node_binding", return_value=None),
            patch.object(instances, "instance_operation_lock", return_value=lock),
            patch.object(instances.ls, "build_instance_user_data") as build_user_data,
            patch.object(instances.ls, "create_instance", create_instance),
            patch.object(
                instances.ls, "get_instance", return_value={"public_ip": "203.0.113.44"}
            ),
            patch.object(instances, "get_setting", return_value=setting),
            patch.object(instances, "_log"),
            patch.object(instances.instance_cache, "drop"),
            patch.object(
                instances.xiaov2board,
                "agent_install_config",
                return_value=("https://panel.example.com", "server-token"),
            ),
            patch.object(
                instances.xiaov2board,
                "get_auto_deploy_template_profile",
                return_value={"profile": "xhttp-auto"},
            ),
            patch.object(
                instances.xiaov2board,
                "create_node_from_template",
                side_effect=create_panel_node,
            ) as create_from_template,
            patch.object(
                instances.xiaov2board, "sync_node_ip", side_effect=sync_panel_node
            ) as sync_node_ip,
        ):
            result = await instances.create_instance(
                _request(auto_deploy_v2node=True, enable_network_tuning=True),
                user=user,
                db=db,
            )

        create_from_template.assert_called_once_with(
            31,
            name="template-instance",
            host="pending",
            require_auto_deployable=True,
        )
        build_user_data.assert_called_once()
        self.assertIs(build_user_data.call_args.args[-1], True)
        deploy_config = create_instance.call_args.args[-2]
        self.assertIs(create_instance.call_args.args[-1], True)
        self.assertEqual(deploy_config.api_host, "https://panel.example.com")
        self.assertEqual(deploy_config.node_id, 44)
        self.assertEqual(deploy_config.api_key, "server-token")
        sync_node_ip.assert_called_once_with("v2node", 44, "203.0.113.44")
        self.assertEqual(events, ["panel", "aws", "sync"])
        self.assertEqual(setting.xiaov2board_node_id, 44)
        self.assertEqual(setting.xiaov2board_node_type, "v2node")
        self.assertIn("已注入 v2node 自动部署脚本", result.message)

    async def test_nginx_auto_deploy_keeps_panel_hostname_and_updates_dns(self):
        user = SimpleNamespace(id=1, is_admin=True)
        credential = SimpleNamespace(id=2, account_label="test")
        setting = SimpleNamespace()
        db = MagicMock()
        db.query.return_value.filter.return_value.first.return_value = None
        lock = MagicMock()
        lock.acquire.return_value = True
        events: list[str] = []

        def create_panel(*_args, **_kwargs):
            events.append("panel")
            return {"id": 55, "port": 443, "deployment": {"profile": "nginx-cover"}}

        def create_aws(*_args, **_kwargs):
            events.append("aws")
            return {
                "name": "template-instance",
                "region": "ap-northeast-1",
                "static_ip_name": "template-instance-sip",
                "message": "实例已创建",
            }

        def update_dns(*_args, **_kwargs):
            events.append("dns")
            return {"domain_id": 3, "record_id": "record-55", "created": True}

        profile = {
            "profile": "nginx-cover",
            "cert_mode": "http",
            "xhttp_path": "/edge",
            "cert_file": "/etc/v2node/{domain}.cer",
            "key_file": "/etc/v2node/{domain}.key",
        }
        instances.xiaov2board.get_template_launch_context.return_value = {
            "requirements": {
                "cert_mode": "http", "needs_domain": True,
                "needs_reality_sni": False, "has_fixed_reality_sni": False,
            },
            "health": {"has_errors": False, "issues": []},
            "profile": profile,
        }
        with (
            patch.object(instances, "_keys", return_value=("ak", "sk", credential)),
            patch.object(instances, "_validate_unique_node_binding", return_value=None),
            patch.object(instances, "instance_operation_lock", return_value=lock),
            patch.object(instances.ls, "build_instance_user_data"),
            patch.object(instances.ls, "create_instance", side_effect=create_aws) as aws_create,
            patch.object(
                instances.ls, "get_instance", return_value={"public_ip": "203.0.113.55"}
            ),
            patch.object(instances, "get_setting", return_value=setting),
            patch.object(instances, "_log"),
            patch.object(instances.instance_cache, "drop"),
            patch.object(
                instances.xiaov2board,
                "agent_install_config",
                return_value=("https://panel.example.com", "server-token"),
            ),
            patch.object(
                instances.xiaov2board,
                "get_auto_deploy_template_profile",
                return_value=profile,
            ),
            patch.object(
                instances.xiaov2board,
                "create_node_from_template",
                side_effect=create_panel,
            ) as create_from_template,
            patch.object(instances.xiaov2board, "sync_node_ip") as sync_node_ip,
            patch.object(
                instances.dnsmgr,
                "split_fqdn",
                return_value={
                    "domain_id": 3,
                    "domain_name": "example.com",
                    "record_name": "edge-55",
                    "host": "edge-55.example.com",
                },
            ),
            patch.object(
                instances.dnsmgr,
                "ensure_record_points_to_ip",
                side_effect=update_dns,
            ) as ensure_dns,
            patch.object(instances.dnsmgr, "existing_a_records", return_value=[]),
        ):
            result = await instances.create_instance(
                _request(
                    auto_deploy_v2node=True,
                    target_hostname="EDGE-55.example.com.",
                ),
                user=user,
                db=db,
            )

        create_from_template.assert_called_once_with(
            31,
            name="template-instance",
            host="edge-55.example.com",
            require_auto_deployable=True,
            tls_settings_overrides={"server_name": "edge-55.example.com"},
        )
        deploy_config = aws_create.call_args.args[-2]
        self.assertIs(aws_create.call_args.args[-1], False)
        self.assertEqual(deploy_config.profile, "nginx-cover")
        self.assertEqual(deploy_config.fqdn, "edge-55.example.com")
        self.assertEqual(deploy_config.cert_mode, "http")
        ensure_dns.assert_called_once_with("edge-55.example.com", "203.0.113.55")
        sync_node_ip.assert_not_called()
        self.assertEqual(events, ["panel", "aws", "dns"])
        entry = next(
            call.args[0]
            for call in db.add.call_args_list
            if isinstance(call.args[0], instances.EntryPoint)
        )
        self.assertEqual(entry.management_mode, "dns")
        self.assertEqual(entry.dnsmgr_record_id, "record-55")
        self.assertEqual(entry.status, "propagating")
        self.assertIn("更新 DNS", result.message)

    async def test_template_node_is_created_after_aws_and_bound(self):
        user = SimpleNamespace(id=1, is_admin=True)
        credential = SimpleNamespace(id=2, account_label="test")
        setting = SimpleNamespace()
        db = MagicMock()
        lock = MagicMock()
        lock.acquire.return_value = True

        with (
            patch.object(instances, "_keys", return_value=("ak", "sk", credential)),
            patch.object(instances, "_validate_unique_node_binding", return_value=None),
            patch.object(instances, "instance_operation_lock", return_value=lock),
            patch.object(
                instances.ls,
                "create_instance",
                return_value={
                    "name": "template-instance",
                    "region": "ap-northeast-1",
                    "static_ip_name": "template-instance-sip",
                    "message": "实例已创建",
                },
            ),
            patch.object(
                instances.ls, "get_instance", return_value={"public_ip": "203.0.113.44"}
            ),
            patch.object(instances, "get_setting", return_value=setting),
            patch.object(instances, "_log"),
            patch.object(instances.instance_cache, "drop"),
            patch.object(
                instances.xiaov2board,
                "create_node_from_template",
                return_value={"id": 44, "port": 443},
            ) as create_from_template,
        ):
            result = await instances.create_instance(_request(), user=user, db=db)

        create_from_template.assert_called_once_with(
            31, name="template-instance", host="203.0.113.44"
        )
        self.assertEqual(setting.xiaov2board_node_id, 44)
        self.assertEqual(setting.xiaov2board_node_type, "v2node")
        self.assertTrue(setting.auto_change_ip)
        self.assertIn("已从模板创建并绑定", result.message)
        db.commit.assert_called_once()
        lock.release.assert_called_once()

    async def test_template_failure_keeps_instance_and_disables_auto_recovery(self):
        user = SimpleNamespace(id=1, is_admin=True)
        credential = SimpleNamespace(id=2, account_label="test")
        setting = SimpleNamespace()
        db = MagicMock()
        lock = MagicMock()
        lock.acquire.return_value = True

        with (
            patch.object(instances, "_keys", return_value=("ak", "sk", credential)),
            patch.object(instances, "_validate_unique_node_binding", return_value=None),
            patch.object(instances, "instance_operation_lock", return_value=lock),
            patch.object(
                instances.ls,
                "create_instance",
                return_value={
                    "name": "template-instance",
                    "region": "ap-northeast-1",
                    "static_ip_name": "template-instance-sip",
                    "message": "实例已创建",
                },
            ),
            patch.object(
                instances.ls, "get_instance", return_value={"public_ip": "203.0.113.44"}
            ),
            patch.object(instances, "get_setting", return_value=setting),
            patch.object(instances, "_log"),
            patch.object(instances.instance_cache, "drop"),
            patch.object(
                instances.xiaov2board,
                "create_node_from_template",
                side_effect=xiaov2board.Xiaov2boardError("port 校验失败"),
            ),
        ):
            result = await instances.create_instance(_request(), user=user, db=db)

        self.assertIsNone(setting.xiaov2board_node_id)
        self.assertIsNone(setting.xiaov2board_node_type)
        self.assertFalse(setting.auto_change_ip)
        self.assertEqual(setting.monitor_status, "error")
        self.assertIn("实例本身不受影响", result.message)
        self.assertIn("port 校验失败", setting.monitor_message)
        db.commit.assert_called_once()
        lock.release.assert_called_once()

    async def test_existing_node_auto_deploy_reuses_node_id_without_creating_node(self):
        user = SimpleNamespace(id=1, is_admin=True)
        credential = SimpleNamespace(id=2, account_label="test")
        setting = SimpleNamespace()
        db = MagicMock()
        lock = MagicMock()
        lock.acquire.return_value = True

        with (
            patch.object(instances, "_keys", return_value=("ak", "sk", credential)),
            patch.object(
                instances, "_validate_unique_node_binding", return_value=None
            ),
            patch.object(instances, "instance_operation_lock", return_value=lock),
            patch.object(instances.ls, "build_instance_user_data"),
            patch.object(
                instances.ls,
                "create_instance",
                return_value={
                    "name": "template-instance",
                    "region": "ap-northeast-1",
                    "static_ip_name": "template-instance-sip",
                    "message": "实例已创建",
                },
            ) as create_aws,
            patch.object(
                instances.ls, "get_instance", return_value={"public_ip": "203.0.113.4"}
            ),
            patch.object(instances, "get_setting", return_value=setting),
            patch.object(instances, "_log"),
            patch.object(instances.instance_cache, "drop"),
            patch.object(
                instances.xiaov2board,
                "agent_install_config",
                return_value=("https://panel.example.com", "server-token"),
            ),
            patch.object(
                instances.xiaov2board,
                "get_auto_deploy_node_profile",
                return_value={"profile": "xhttp-auto", "host": "198.51.100.4"},
            ),
            patch.object(
                instances.xiaov2board, "create_node_from_template"
            ) as create_from_template,
            patch.object(instances.xiaov2board, "sync_node_ip") as sync_node_ip,
        ):
            await instances.create_instance(
                _request(
                    xiaov2board_template_id=None,
                    xiaov2board_node_id=4,
                    xiaov2board_node_type="v2node",
                    auto_deploy_v2node=True,
                ),
                user=user,
                db=db,
            )

        deploy_config = create_aws.call_args.args[-2]
        self.assertEqual(deploy_config.api_host, "https://panel.example.com")
        self.assertEqual(deploy_config.node_id, 4)
        self.assertEqual(deploy_config.api_key, "server-token")
        create_from_template.assert_not_called()
        sync_node_ip.assert_called_once_with("v2node", 4, "203.0.113.4")
        self.assertEqual(setting.xiaov2board_node_id, 4)
        self.assertEqual(setting.xiaov2board_node_type, "v2node")

    async def test_takeover_unbinds_old_setting_and_binds_new_setting(self):
        user = SimpleNamespace(id=1, is_admin=True)
        credential = SimpleNamespace(id=2, account_label="test")
        old_setting = SimpleNamespace(
            region="ap-northeast-1",
            instance_name="old-node",
            xiaov2board_node_id=4,
            xiaov2board_node_type="v2node",
        )
        new_setting = SimpleNamespace()
        db = MagicMock()
        lock = MagicMock()
        lock.acquire.return_value = True

        with (
            patch.object(instances, "_keys", return_value=("ak", "sk", credential)),
            patch.object(
                instances,
                "_validate_unique_node_binding",
                return_value=old_setting,
            ),
            patch.object(instances, "instance_operation_lock", return_value=lock),
            patch.object(instances.ls, "build_instance_user_data"),
            patch.object(
                instances.ls,
                "create_instance",
                return_value={
                    "name": "template-instance",
                    "region": "ap-northeast-1",
                    "static_ip_name": "template-instance-sip",
                    "message": "实例已创建",
                },
            ),
            patch.object(
                instances.ls, "get_instance", return_value={"public_ip": "203.0.113.4"}
            ),
            patch.object(instances, "get_setting", return_value=new_setting),
            patch.object(instances.instance_cache, "drop"),
            patch.object(
                instances.xiaov2board,
                "agent_install_config",
                return_value=("https://panel.example.com", "server-token"),
            ),
            patch.object(
                instances.xiaov2board,
                "get_auto_deploy_node_profile",
                return_value={"profile": "xhttp-auto", "host": "198.51.100.4"},
            ),
            patch.object(instances.xiaov2board, "create_node_from_template") as create_node,
            patch.object(instances.xiaov2board, "sync_node_ip"),
        ):
            result = await instances.create_instance(
                _request(
                    xiaov2board_template_id=None,
                    xiaov2board_node_id=4,
                    xiaov2board_node_type="v2node",
                    auto_deploy_v2node=True,
                    takeover_bound_node=True,
                ),
                user=user,
                db=db,
            )

        self.assertIsNone(old_setting.xiaov2board_node_id)
        self.assertIsNone(old_setting.xiaov2board_node_type)
        self.assertEqual(new_setting.xiaov2board_node_id, 4)
        self.assertEqual(new_setting.xiaov2board_node_type, "v2node")
        self.assertIn(
            "已从 ap-northeast-1/old-node 接管节点，请确认旧实例已停止后再删除",
            result.message,
        )
        takeover_log = next(
            call.args[0]
            for call in db.add.call_args_list
            if isinstance(call.args[0], instances.OperationLog)
            and call.args[0].action == "takeover_node_binding"
        )
        self.assertIn("old-node", takeover_log.message)
        create_node.assert_not_called()

    async def test_bound_node_without_takeover_still_returns_409(self):
        user = SimpleNamespace(id=1, is_admin=True)
        credential = SimpleNamespace(id=2, account_label="test")
        old_setting = SimpleNamespace(region="ap-northeast-1", instance_name="old-node")
        db = MagicMock()
        db.query.return_value.filter.return_value.first.return_value = old_setting

        with (
            patch.object(instances, "_keys", return_value=("ak", "sk", credential)),
            patch.object(instances.ls, "create_instance") as create_aws,
        ):
            with self.assertRaises(HTTPException) as raised:
                await instances.create_instance(
                    _request(
                        xiaov2board_template_id=None,
                        xiaov2board_node_id=4,
                        xiaov2board_node_type="v2node",
                        takeover_bound_node=False,
                    ),
                    user=user,
                    db=db,
                )

        self.assertEqual(raised.exception.status_code, 409)
        self.assertIn("ap-northeast-1/old-node", raised.exception.detail)
        create_aws.assert_not_called()

    async def test_invalid_existing_node_profile_returns_400_before_aws_create(self):
        user = SimpleNamespace(id=1, is_admin=True)
        credential = SimpleNamespace(id=2, account_label="test")
        db = MagicMock()
        lock = MagicMock()
        lock.acquire.return_value = True

        with (
            patch.object(instances, "_keys", return_value=("ak", "sk", credential)),
            patch.object(
                instances, "_validate_unique_node_binding", return_value=None
            ),
            patch.object(instances, "instance_operation_lock", return_value=lock),
            patch.object(instances.ls, "build_instance_user_data") as build_user_data,
            patch.object(instances.ls, "create_instance") as create_aws,
            patch.object(
                instances.xiaov2board,
                "agent_install_config",
                return_value=("https://panel.example.com", "server-token"),
            ),
            patch.object(
                instances.xiaov2board,
                "get_auto_deploy_node_profile",
                side_effect=xiaov2board.Xiaov2boardError(
                    "v2node 节点 #4 不满足自动部署要求: "
                    "network_settings.mode 必须是 auto 或 packet-up"
                ),
            ),
        ):
            with self.assertRaises(HTTPException) as raised:
                await instances.create_instance(
                    _request(
                        xiaov2board_template_id=None,
                        xiaov2board_node_id=4,
                        xiaov2board_node_type="v2node",
                        auto_deploy_v2node=True,
                    ),
                    user=user,
                    db=db,
                )

        self.assertEqual(raised.exception.status_code, 400)
        self.assertIn("network_settings.mode", raised.exception.detail)
        build_user_data.assert_not_called()
        create_aws.assert_not_called()
        lock.release.assert_called_once()


    async def test_http_template_requires_domain_before_aws_create(self):
        user = SimpleNamespace(id=1, is_admin=True)
        credential = SimpleNamespace(id=2, account_label="test")
        db = MagicMock()
        instances.xiaov2board.get_template_launch_context.return_value = {
            "requirements": {
                "cert_mode": "http", "needs_domain": True,
                "needs_reality_sni": False, "has_fixed_reality_sni": False,
            },
            "health": {"has_errors": False, "issues": []}, "profile": None,
        }
        with (
            patch.object(instances, "_keys", return_value=("ak", "sk", credential)),
            patch.object(instances.ls, "create_instance") as create_aws,
        ):
            with self.assertRaises(HTTPException) as raised:
                await instances.create_instance(_request(), user=user, db=db)
        self.assertEqual(raised.exception.status_code, 400)
        self.assertIn("需要填写实例域名", raised.exception.detail)
        create_aws.assert_not_called()

    def _http_template_context(self):
        instances.xiaov2board.get_template_launch_context.return_value = {
            "requirements": {
                "cert_mode": "http", "needs_domain": True,
                "needs_reality_sni": False, "has_fixed_reality_sni": False,
            },
            "health": {"has_errors": False, "issues": []}, "profile": None,
        }

    async def _create_with_existing_records(self, request, **records_patch):
        user = SimpleNamespace(id=1, is_admin=True, auto_stop_on_limit_default=False)
        credential = SimpleNamespace(id=2, account_label="test")
        self._http_template_context()
        binding = {
            "domain_id": 3, "domain_name": "example.com",
            "record_name": "hk1", "host": "hk1.example.com",
        }
        with (
            patch.object(instances, "_keys", return_value=("ak", "sk", credential)),
            patch.object(instances.dnsmgr, "split_fqdn", return_value=binding),
            patch.object(instances.dnsmgr, "existing_a_records", **records_patch) as existing,
            patch.object(instances.dnsmgr, "ensure_record_points_to_ip") as ensure_dns,
            patch.object(instances, "_validate_unique_node_binding", side_effect=RuntimeError("reached creation")),
            patch.object(instances.ls, "create_instance") as create_aws,
        ):
            try:
                await instances.create_instance(request, user=user, db=MagicMock())
            except HTTPException as exc:
                return exc, existing, ensure_dns, create_aws
            except RuntimeError as exc:
                return exc, existing, ensure_dns, create_aws
        raise AssertionError("create_instance unexpectedly finished")

    async def test_existing_a_record_requires_confirmation_before_aws_create(self):
        raised, existing, ensure_dns, create_aws = await self._create_with_existing_records(
            _request(target_hostname="HK1.example.com", auto_change_ip=False),
            return_value=[{"RecordId": "7", "Name": "hk1", "Type": "A", "Value": "198.51.100.7"}],
        )
        self.assertIsInstance(raised, HTTPException)
        self.assertEqual(raised.status_code, 400)
        self.assertIn("hk1.example.com 已有 A 记录指向 198.51.100.7", raised.detail)
        existing.assert_called_once()
        self.assertEqual(existing.call_args.args[0], "hk1.example.com")
        ensure_dns.assert_not_called()
        create_aws.assert_not_called()

    async def test_confirmed_or_new_hostname_continues_to_creation(self):
        records = [{"RecordId": "7", "Name": "hk1", "Type": "A", "Value": ["198.51.100.7"]}]
        for request, patch_kwargs in (
            (_request(target_hostname="hk1.example.com", auto_change_ip=False, confirm_dns_overwrite=True),
             {"return_value": records}),
            (_request(target_hostname="hk1.example.com", auto_change_ip=False), {"return_value": []}),
        ):
            raised, _existing, ensure_dns, create_aws = await self._create_with_existing_records(
                request, **patch_kwargs
            )
            self.assertEqual(str(raised), "reached creation")
            ensure_dns.assert_not_called()
            create_aws.assert_not_called()

    async def test_record_lookup_failure_blocks_creation(self):
        raised, _existing, ensure_dns, create_aws = await self._create_with_existing_records(
            _request(target_hostname="hk1.example.com", auto_change_ip=False, confirm_dns_overwrite=True),
            side_effect=instances.dnsmgr.DnsmgrError("签名错误"),
        )
        self.assertIsInstance(raised, HTTPException)
        self.assertEqual(raised.status_code, 400)
        self.assertIn("读取 dnsmgr 解析记录失败", raised.detail)
        ensure_dns.assert_not_called()
        create_aws.assert_not_called()

    async def test_reality_template_requires_sni_before_aws_create(self):
        user = SimpleNamespace(id=1, is_admin=True)
        credential = SimpleNamespace(id=2, account_label="test")
        db = MagicMock()
        instances.xiaov2board.get_template_launch_context.return_value = {
            "requirements": {
                "cert_mode": None, "needs_domain": False,
                "needs_reality_sni": True, "has_fixed_reality_sni": False,
            },
            "health": {"has_errors": False, "issues": []}, "profile": None,
        }
        with (
            patch.object(instances, "_keys", return_value=("ak", "sk", credential)),
            patch.object(instances.ls, "create_instance") as create_aws,
        ):
            with self.assertRaises(HTTPException) as raised:
                await instances.create_instance(_request(), user=user, db=db)
        self.assertEqual(raised.exception.status_code, 400)
        self.assertIn("选择一个未占用的合格 SNI", raised.exception.detail)
        create_aws.assert_not_called()

    async def test_fixed_sni_reality_template_still_requires_selection(self):
        user = SimpleNamespace(id=1, is_admin=True)
        credential = SimpleNamespace(id=2, account_label="test")
        fixed_template = {
            "protocol": "vless", "tls": 2,
            "tls_settings": {"dest": "fixed.example.com", "server_name": "fixed.example.com"},
        }
        instances.xiaov2board.get_template_launch_context.return_value = {
            "requirements": xiaov2board.template_requirements(fixed_template),
            "health": {"has_errors": False, "issues": []}, "profile": None,
        }
        with (
            patch.object(instances, "_keys", return_value=("ak", "sk", credential)),
            patch.object(instances.ls, "create_instance") as create_aws,
        ):
            with self.assertRaises(HTTPException) as raised:
                await instances.create_instance(_request(), user=user, db=MagicMock())
        self.assertEqual(raised.exception.status_code, 400)
        self.assertIn("选择一个未占用的合格 SNI", raised.exception.detail)
        create_aws.assert_not_called()

    async def test_selected_template_sni_is_copied_and_bound_to_new_node(self):
        user = SimpleNamespace(id=1, is_admin=True, auto_stop_on_limit_default=False)
        credential = SimpleNamespace(id=2, account_label="test")
        entry = SimpleNamespace(id=5, domain="cover.example.com", bound_node_id=None)
        setting = SimpleNamespace()
        db = MagicMock()
        lock = MagicMock()
        lock.acquire.return_value = True
        instances.xiaov2board.get_template_launch_context.return_value = {
            "requirements": {
                "cert_mode": None, "needs_domain": False,
                "needs_reality_sni": True, "has_fixed_reality_sni": False,
            },
            "health": {"has_errors": False, "issues": []}, "profile": None,
        }
        with (
            patch.object(instances, "_keys", return_value=("ak", "sk", credential)),
            patch.object(instances, "_template_sni_entry", return_value=entry),
            patch.object(instances, "_validate_unique_node_binding", return_value=None),
            patch.object(instances, "instance_operation_lock", return_value=lock),
            patch.object(instances.ls, "build_instance_user_data"),
            patch.object(instances.ls, "create_instance", return_value={
                "name": "template-instance", "region": "ap-northeast-1",
                "static_ip_name": "template-instance-sip", "message": "实例已创建",
            }),
            patch.object(instances.ls, "get_instance", return_value={"public_ip": "203.0.113.90"}),
            patch.object(instances, "get_setting", return_value=setting),
            patch.object(instances, "_log"),
            patch.object(instances.instance_cache, "drop"),
            patch.object(instances.xiaov2board, "create_node_from_template", return_value={"id": 90}) as create_node,
            patch.object(instances.sni_library, "bind_entry_to_node") as bind,
        ):
            await instances.create_instance(
                _request(auto_change_ip=False, xiaov2board_sni_id=5), user=user, db=db
            )

        create_node.assert_called_once_with(
            31, name="template-instance", host="203.0.113.90",
            tls_settings_overrides={
                "dest": "cover.example.com", "server_name": "cover.example.com",
            },
        )
        bind.assert_called_once_with(
            db, entry, node_id=90, node_type="v2node", takeover=False
        )


class ExistingNodeDnsConfirmationTest(unittest.IsolatedAsyncioTestCase):
    async def test_existing_node_migration_reuses_hostname_without_overwrite_confirmation(self):
        existing_entry = SimpleNamespace(id=9, host="edge.example.com")
        db = MagicMock()
        db.query.return_value.filter.return_value.first.return_value = existing_entry
        profile = {
            "profile": "nginx-cover", "cert_mode": "http", "host": "edge.example.com",
            "xhttp_path": "/edge", "cert_file": "/etc/v2node/{domain}.cer",
            "key_file": "/etc/v2node/{domain}.key",
        }
        with (
            patch.object(instances.dnsmgr, "split_fqdn", return_value={
                "domain_id": 3, "domain_name": "example.com",
                "record_name": "edge", "host": "edge.example.com",
            }),
            patch.object(instances.dnsmgr, "existing_a_records") as existing_records,
            patch.object(instances.ls, "build_instance_user_data"),
        ):
            plan = await instances._prepare_auto_deploy_plan(
                db, SimpleNamespace(id=1),
                instance_name="migrated", blueprint_id="ubuntu_24_04", root_password="pw-123456",
                platform="LINUX_UNIX", startup_script=None, startup_script_mode="once",
                enable_network_tuning=False, node_id=8, profile=profile,
                agent_config=("https://panel.example.com", "token"),
            )

        existing_records.assert_not_called()
        self.assertEqual(plan.target_hostname, "edge.example.com")
        self.assertIs(plan.existing_dns_entry, existing_entry)


if __name__ == "__main__":
    unittest.main()
