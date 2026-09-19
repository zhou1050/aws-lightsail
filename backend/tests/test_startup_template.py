import subprocess
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models import StartupScriptDefault
from app.routers import instances
from app.routers import startup_script as template_router
from app.schemas import (
    InstanceCreate,
    InstanceReplaceRequest,
    StartupTemplateUpdate,
)
from app.services import node_endpoint
from app.services import startup_script as scripts
from app.services.lightsail import LightsailError

CONFIG = SimpleNamespace(base_url="https://panel.example", server_token="tok123")
NO_DEFAULT = scripts.DefaultTemplate(None, "once", {}, None)


def _memory_db() -> Session:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    return Session(engine)


def _render(template, *, node_id=6, variables=None, region="us-west-2", name="US"):
    eff = scripts.Effective(template, "once", "instance", variables or {})
    with patch.object(scripts.xiaov2board, "runtime_config", return_value=CONFIG):
        return scripts.prepare(eff, node_id=node_id, region=region, instance_name=name)


class RenderTest(unittest.TestCase):
    def test_builtins_and_custom_variables_are_substituted(self):
        out = _render(
            "A={{PANEL_URL}} B={{SERVER_TOKEN}} C={{NODE_ID}} D={{R7_URL}}",
            variables={"R7_URL": "https://h/r7.sh"},
        )

        self.assertEqual(out, "A=https://panel.example B=tok123 C=6 D=https://h/r7.sh")

    def test_values_are_shell_quoted_so_they_cannot_break_out(self):
        out = _render(
            "X={{EVIL}}", variables={"EVIL": "a b; rm -rf / $(id) 'q' \"d\""}
        )

        ran = subprocess.run(
            ["bash", "-c", out + '\nprintf "%s" "$X"'], capture_output=True, text=True
        )
        self.assertEqual(ran.stdout, "a b; rm -rf / $(id) 'q' \"d\"")

    def test_default_after_a_pipe_fills_optional_variables(self):
        self.assertEqual(_render("M={{MODE|1}}"), "M=1")
        self.assertEqual(_render("M={{MODE|1}}", variables={"MODE": "3"}), "M=3")
        self.assertEqual(_render("F={{FORCE|}}"), "F=''")

    def test_undefined_variable_is_an_error_naming_it(self):
        with self.assertRaises(LightsailError) as raised:
            _render("X={{R7_URL}}")

        self.assertIn("{{R7_URL}}", raised.exception.message)
        self.assertIn("没有定义", raised.exception.message)

    def test_builtin_that_is_not_available_explains_why(self):
        with self.assertRaises(LightsailError) as raised:
            _render("N={{NODE_ID}}", node_id=None)

        self.assertIn("没有绑定面板节点", raised.exception.message)

    def test_missing_server_token_is_reported(self):
        eff = scripts.Effective("T={{SERVER_TOKEN}}", "once", "instance", {})
        with patch.object(
            scripts.xiaov2board,
            "runtime_config",
            return_value=SimpleNamespace(base_url="https://p", server_token=""),
        ):
            with self.assertRaises(LightsailError) as raised:
                scripts.prepare(eff, node_id=1, region="r", instance_name="n")

        self.assertIn("Server Token", raised.exception.message)

    def test_panel_config_is_only_read_when_the_script_uses_it(self):
        eff = scripts.Effective("echo {{INSTANCE_NAME}} {{REGION}}", "once", "instance", {})
        with patch.object(scripts.xiaov2board, "runtime_config") as config:
            out = scripts.prepare(eff, node_id=None, region="ap-east-1", instance_name="hk")

        config.assert_not_called()
        self.assertEqual(out, "echo hk ap-east-1")


class VariableRulesTest(unittest.TestCase):
    def test_names_must_be_uppercase_identifiers_and_not_builtin(self):
        for bad in ("lower", "1ABC", "HAS-DASH", "PANEL_URL", "A" * 41):
            with self.subTest(name=bad), self.assertRaises(LightsailError):
                scripts.check_variables({bad: "x"})
        self.assertEqual(scripts.check_variables({"R7_URL": "u"}), {"R7_URL": "u"})

    def test_values_are_bounded_text(self):
        with self.assertRaises(LightsailError):
            scripts.check_variables({"BIG": "x" * (scripts.MAX_VARIABLE_VALUE + 1)})


class EffectiveTest(unittest.TestCase):
    DEFAULT = scripts.DefaultTemplate("echo default", "every_boot", {"R7_URL": "g", "A": "1"}, None)

    def test_instance_script_wins_and_keeps_its_own_mode(self):
        eff = scripts.effective_for(
            self.DEFAULT, script="echo mine", mode="once", variables={"A": "2"}
        )

        self.assertEqual((eff.template, eff.mode, eff.source), ("echo mine", "once", "instance"))
        self.assertEqual(eff.variables, {"R7_URL": "g", "A": "2"})  # instance overrides global

    def test_without_own_script_it_follows_the_default_template_and_mode(self):
        eff = scripts.effective_for(self.DEFAULT, script="  ", mode="once", variables=None)

        self.assertEqual((eff.template, eff.mode, eff.source), ("echo default", "every_boot", "default"))

    def test_nothing_configured_means_no_script(self):
        self.assertIsNone(
            scripts.effective_for(NO_DEFAULT, script=None, mode=None, variables=None)
        )


class DefaultTemplateStorageTest(unittest.TestCase):
    def test_round_trip_is_encrypted_at_rest(self):
        db = _memory_db()
        scripts.save_default(
            db, script="curl {{SECRET_URL}}", mode="once", variables={"SECRET_URL": "https://s/x?k=SUPERSECRET"}
        )
        db.commit()

        row = db.get(StartupScriptDefault, 1)
        self.assertNotIn("SUPERSECRET", row.variables_enc)
        self.assertNotIn("SECRET_URL", row.script_enc)
        loaded = scripts.load_default(db)
        self.assertEqual(loaded.script, "curl {{SECRET_URL}}")
        self.assertEqual(loaded.variables, {"SECRET_URL": "https://s/x?k=SUPERSECRET"})

    def test_saving_again_replaces_it(self):
        db = _memory_db()
        scripts.save_default(db, script="one", mode="once", variables={})
        scripts.save_default(db, script=None, mode="every_boot", variables={"A": "1"})
        db.commit()

        loaded = scripts.load_default(db)
        self.assertIsNone(loaded.script)
        self.assertEqual((loaded.mode, loaded.variables), ("every_boot", {"A": "1"}))


class DriftWithVariablesTest(unittest.TestCase):
    def _setting(self):
        return SimpleNamespace(
            startup_script=None,
            startup_script_mode=None,
            startup_variables=None,
            startup_script_applied_hash=None,
        )

    def test_changing_a_shared_variable_marks_running_instances_pending(self):
        db = _memory_db()
        scripts.save_default(db, script="fetch {{R7_URL}}", mode="once", variables={"R7_URL": "v1"})
        setting = self._setting()
        scripts.mark_applied(db, setting)
        self.assertFalse(scripts.is_pending(db, setting))

        # Upgrading r7 = changing the variable; machines booted earlier are now behind.
        scripts.save_default(db, script="fetch {{R7_URL}}", mode="once", variables={"R7_URL": "v2"})
        self.assertTrue(scripts.is_pending(db, setting))

    def test_an_instance_override_is_part_of_the_hash(self):
        db = _memory_db()
        scripts.save_default(db, script="p={{FORCE|}}", mode="once", variables={})
        setting = self._setting()
        scripts.mark_applied(db, setting)

        scripts.store_variables(setting, {"FORCE": "4"})

        self.assertTrue(scripts.is_pending(db, setting))


class ValidateTemplateTest(unittest.TestCase):
    def test_unknown_variable_is_rejected_before_anything_is_created(self):
        with self.assertRaises(LightsailError):
            scripts.validate("echo {{NOT_DEFINED}}", "once")

    def test_size_is_checked_after_substitution_with_worst_case_values(self):
        # Short in the editor, but 60 references to a 256-char token blow the 16KB budget.
        script = "echo {{SERVER_TOKEN}}\n" * 60
        with self.assertRaises(LightsailError):
            scripts.validate(script, "once")
        scripts.validate("echo {{SERVER_TOKEN}}", "once")

    def test_custom_values_count_toward_the_size(self):
        with self.assertRaises(LightsailError):
            scripts.validate("echo {{BIG}}", "once", variables={"BIG": "y" * 16384})


class ShippedTemplateTest(unittest.TestCase):
    def test_recommended_template_renders_and_is_valid_bash_within_the_limit(self):
        template = scripts.recommended_template()
        variables = {"R7_URL": "https://h/r7.sh", "R7_SHA256": "ab" * 32}
        scripts.validate(template, "once", variables=variables)

        rendered = _render(template, variables=variables)

        with tempfile.NamedTemporaryFile("w", suffix=".sh", delete=False) as handle:
            handle.write(rendered)
        ran = subprocess.run(["bash", "-n", handle.name], capture_output=True, text=True)
        self.assertEqual(ran.returncode, 0, ran.stderr)
        self.assertIn("NODE_ID=6", rendered)
        self.assertIn("API_KEY=tok123", rendered)
        self.assertIn("FORCE_PROFILE=''", rendered)

    def test_template_without_its_variables_is_refused_with_a_clear_reason(self):
        with self.assertRaises(LightsailError) as raised:
            scripts.validate(scripts.recommended_template(), "once")

        self.assertIn("R7_URL", raised.exception.message)


class DefaultTemplateRouteTest(unittest.TestCase):
    def test_saving_validates_and_returns_the_stored_template(self):
        db = _memory_db()
        out = template_router.save_default_template(
            StartupTemplateUpdate(script="wget {{U}} && bash x 模式={{MODE|1}}", mode="once", variables={"U": "https://h/x.sh"}),
            _=SimpleNamespace(id=1),
            db=db,
        )

        self.assertEqual(out.variables, {"U": "https://h/x.sh"})
        self.assertIn("wget {{U}}", out.script)
        self.assertIn("PANEL_URL", out.builtin_variables)
        self.assertGreaterEqual(len(out.examples), 3)

    def test_undefined_variable_in_the_template_is_a_422(self):
        with self.assertRaises(HTTPException) as raised:
            template_router.save_default_template(
                StartupTemplateUpdate(script="wget {{MISSING}}", mode="once", variables={}),
                _=SimpleNamespace(id=1),
                db=_memory_db(),
            )

        self.assertEqual(raised.exception.status_code, 422)

    def test_clearing_the_template_is_allowed(self):
        db = _memory_db()
        template_router.save_default_template(
            StartupTemplateUpdate(script="echo hi", mode="once", variables={}), _=SimpleNamespace(id=1), db=db
        )
        out = template_router.save_default_template(
            StartupTemplateUpdate(script="", mode="once", variables={}), _=SimpleNamespace(id=1), db=db
        )

        self.assertIsNone(out.script)


def _create_body(**overrides):
    values = dict(
        region="us-west-2",
        instance_name="US",
        blueprint_id="debian_13",
        bundle_id="nano_3_0",
        credential_id=2,
        xiaov2board_node_id=6,
        xiaov2board_node_type="v2node",
    )
    values.update(overrides)
    return InstanceCreate(**values)


class CreateUsesTemplateTest(unittest.IsolatedAsyncioTestCase):
    async def _create(self, body, default):
        setting = SimpleNamespace()
        db = MagicMock()
        lock = MagicMock()
        lock.acquire.return_value = True
        with (
            patch.object(instances, "_keys", return_value=("ak", "sk", SimpleNamespace(id=2, account_label="t"))),
            patch.object(instances, "_validate_unique_node_binding", return_value=None),
            patch.object(instances, "instance_operation_lock", return_value=lock),
            patch.object(instances, "get_setting", return_value=setting),
            patch.object(instances.instance_cache, "drop"),
            patch.object(instances, "_bind_node_to_new_instance", return_value={}),
            patch.object(instances.startup_scripts, "load_default", return_value=default),
            patch.object(scripts.xiaov2board, "runtime_config", return_value=CONFIG),
            patch.object(
                instances.ls,
                "create_instance",
                return_value={"name": "US", "region": "us-west-2", "static_ip_name": "s", "message": "ok"},
            ) as create_aws,
        ):
            await instances.create_instance(
                body, user=SimpleNamespace(id=1, is_admin=True, auto_stop_on_limit_default=False), db=db
            )
        return create_aws, setting

    async def test_empty_script_follows_the_default_and_renders_variables(self):
        default = scripts.DefaultTemplate(
            "NODE={{NODE_ID}} R7={{R7_URL}} M={{MODE|1}}", "once", {"R7_URL": "https://h/r7.sh"}, None
        )

        create_aws, setting = await self._create(_create_body(), default)

        sent = create_aws.call_args.args[-2]
        self.assertIn("NODE=6 R7=https://h/r7.sh M=1", sent)
        self.assertIsNone(setting.startup_script)  # follows the default, no copy stored
        self.assertIsNone(setting.startup_script_mode)
        self.assertEqual(setting.startup_script_applied_hash, scripts.script_hash(default.script, "once", default.variables))

    async def test_instance_variables_override_the_shared_ones(self):
        default = scripts.DefaultTemplate("M={{MODE|1}} U={{U}}", "once", {"U": "g"}, None)

        create_aws, setting = await self._create(
            _create_body(startup_variables={"MODE": "3", "U": "mine"}), default
        )

        self.assertIn("M=3 U=mine", create_aws.call_args.args[-2])
        self.assertEqual(scripts.read_variables(setting), {"MODE": "3", "U": "mine"})

    async def test_own_script_beats_the_default(self):
        default = scripts.DefaultTemplate("echo default", "once", {}, None)

        create_aws, setting = await self._create(
            _create_body(startup_script="echo mine {{INSTANCE_NAME}}", startup_script_mode="every_boot"), default
        )

        self.assertIn("mine US", create_aws.call_args.args[-2])
        self.assertEqual(create_aws.call_args.args[-1], "every_boot")
        self.assertEqual(setting.startup_script_mode, "every_boot")

    async def test_no_script_anywhere_creates_a_plain_instance(self):
        create_aws, setting = await self._create(_create_body(), NO_DEFAULT)

        self.assertIsNone(create_aws.call_args.args[-2])
        self.assertIsNone(setting.startup_script_applied_hash)

    async def test_template_error_is_a_422_before_anything_is_created(self):
        default = scripts.DefaultTemplate("x={{NOT_SET}}", "once", {}, None)
        with (
            patch.object(instances, "_keys", return_value=("ak", "sk", SimpleNamespace(id=2, account_label="t"))),
            patch.object(instances, "_validate_unique_node_binding", return_value=None),
            patch.object(instances.startup_scripts, "load_default", return_value=default),
            patch.object(instances.ls, "create_instance") as create_aws,
        ):
            with self.assertRaises(HTTPException) as raised:
                await instances.create_instance(
                    _create_body(), user=SimpleNamespace(id=1, is_admin=True), db=MagicMock()
                )

        self.assertEqual(raised.exception.status_code, 422)
        self.assertIn("NOT_SET", raised.exception.detail)
        create_aws.assert_not_called()


class ReplaceUsesTemplateTest(unittest.IsolatedAsyncioTestCase):
    def _old_setting(self, script=None):
        return SimpleNamespace(
            monthly_limit_gb=None, auto_stop_on_limit=False, root_password_enc="old", note=None,
            monitor_enabled=True, monitor_port=443, monitor_failure_threshold=3,
            monitor_cooldown_minutes=360, auto_change_ip=False, xiaov2board_node_id=6,
            xiaov2board_node_type="v2node",
            startup_script=script, startup_script_mode="once" if script else None,
            startup_variables=None, startup_script_applied_hash=None,
        )

    async def _replace(self, default, *, script=None, **request):
        old = self._old_setting(script)
        lock = MagicMock()
        lock.acquire.return_value = True
        db = MagicMock()
        with (
            patch.object(instances, "_keys", return_value=("ak", "sk", SimpleNamespace(id=2, account_label="t"))),
            patch.object(instances, "instance_operation_lock", return_value=lock),
            patch.object(instances, "get_setting", side_effect=[old, None]),
            patch.object(instances, "_generate_instance_password", return_value="NewPass9:@abcdefghij"),
            patch.object(instances, "encrypt_secret", return_value="enc"),
            patch.object(instances.ls, "list_instances_in_region", return_value=[]),
            patch.object(
                instances.ls, "get_instance",
                side_effect=[
                    {"public_ip": "1.1.1.1", "blueprint_id": "debian_13", "bundle_id": "nano_3_0"},
                    {"public_ip": "2.2.2.2"},
                ],
            ),
            patch.object(instances.node_endpoint, "plan_ip_change", return_value=node_endpoint.EndpointPlan("v2node", 6, "1.1.1.1", "panel")),
            patch.object(instances.node_endpoint, "apply_ip_change"),
            patch.object(instances.startup_scripts, "load_default", return_value=default),
            patch.object(scripts.xiaov2board, "runtime_config", return_value=CONFIG),
            patch.object(instances, "wait_until_reachable", return_value={"reachable": True}) as wait,
            patch.object(instances, "_node_uses_udp", return_value=False),
            patch.object(instances.ls, "create_instance", return_value={"name": "n", "region": "us-west-2", "message": "ok"}) as create_aws,
            patch.object(instances.ls, "stop_instance"),
            patch.object(instances.notifications, "send_notification"),
            patch.object(instances.instance_cache, "drop"),
        ):
            result = await instances.replace_instance(
                "us-west-2", "US", InstanceReplaceRequest(new_instance_name="US-new", **request),
                credential_id=2, user=SimpleNamespace(id=1, is_admin=True), db=db,
            )
        return result, create_aws, wait, db

    async def test_a_machine_with_no_script_anywhere_is_refused_up_front(self):
        old = self._old_setting()
        lock = MagicMock()
        lock.acquire.return_value = True
        with (
            patch.object(instances, "_keys", return_value=("ak", "sk", SimpleNamespace(id=2, account_label="t"))),
            patch.object(instances, "instance_operation_lock", return_value=lock),
            patch.object(instances, "get_setting", side_effect=[old, None]),
            patch.object(instances, "_generate_instance_password", return_value="NewPass9:@abcdefghij"),
            patch.object(instances, "encrypt_secret", return_value="enc"),
            patch.object(instances.ls, "list_instances_in_region", return_value=[]),
            patch.object(instances.ls, "get_instance", return_value={"public_ip": "1.1.1.1", "blueprint_id": "d", "bundle_id": "b"}),
            patch.object(instances.node_endpoint, "plan_ip_change", return_value=node_endpoint.EndpointPlan("v2node", 6, "1.1.1.1", "panel")),
            patch.object(instances.startup_scripts, "load_default", return_value=NO_DEFAULT),
            patch.object(instances.ls, "create_instance") as create_aws,
        ):
            with self.assertRaises(HTTPException) as raised:
                await instances.replace_instance(
                    "us-west-2", "US", InstanceReplaceRequest(new_instance_name="US-new"),
                    credential_id=2, user=SimpleNamespace(id=1, is_admin=True), db=MagicMock(),
                )

        self.assertEqual(raised.exception.status_code, 400)
        self.assertIn("没有开机脚本", raised.exception.detail)
        create_aws.assert_not_called()

    async def test_the_shared_template_is_rendered_for_the_new_machine(self):
        default = scripts.DefaultTemplate("NODE={{NODE_ID}} NAME={{INSTANCE_NAME}} REGION={{REGION}}", "once", {}, None)

        _, create_aws, _, _ = await self._replace(default)

        self.assertIn("NODE=6 NAME=US-new REGION=us-west-2", create_aws.call_args.args[-2])

    async def test_empty_machine_is_allowed_only_when_explicitly_confirmed(self):
        _, create_aws, _, _ = await self._replace(NO_DEFAULT, allow_empty_startup_script=True)

        self.assertIsNone(create_aws.call_args.args[-2])

    async def test_ready_timeout_comes_from_the_request(self):
        default = scripts.DefaultTemplate("echo hi", "once", {}, None)

        _, _, wait, _ = await self._replace(default, ready_timeout_minutes=15)

        self.assertEqual(wait.call_args.kwargs["timeout_seconds"], 900)

    async def test_new_machine_records_what_it_was_booted_with(self):
        default = scripts.DefaultTemplate("R={{R7_URL}}", "once", {"R7_URL": "v2"}, None)

        _, _, _, db = await self._replace(default)

        new_setting = next(c.args[0] for c in db.add.call_args_list if hasattr(c.args[0], "startup_script_applied_hash"))
        self.assertEqual(new_setting.startup_script_applied_hash, scripts.script_hash("R={{R7_URL}}", "once", {"R7_URL": "v2"}))


class IpChangePlanTest(unittest.IsolatedAsyncioTestCase):
    async def _plan(self, *, setting, plan=None, error=None, admin=True):
        with (
            patch.object(instances, "_keys", return_value=("ak", "sk", SimpleNamespace(id=2))),
            patch.object(instances, "get_setting", return_value=setting),
            patch.object(
                instances.node_endpoint, "plan_ip_change", side_effect=error, return_value=plan
            ),
        ):
            return await instances.ip_change_plan(
                "us-west-2", "US", credential_id=2, user=SimpleNamespace(id=1, is_admin=admin), db=MagicMock()
            )

    def _bound(self):
        return SimpleNamespace(xiaov2board_node_id=6, xiaov2board_node_type="v2node")

    async def test_ip_host_is_rewritten_on_the_panel(self):
        out = await self._plan(setting=self._bound(), plan=node_endpoint.EndpointPlan("v2node", 6, "1.2.3.4", "panel"))

        self.assertTrue(out.ok)
        self.assertEqual(out.mode, "panel")
        self.assertIn("改成新 IP", out.message)

    async def test_domain_host_moves_only_the_dns_record(self):
        plan = node_endpoint.EndpointPlan("v2node", 6, "hk.example.com", "dns", domain_id=3, record_id="r1")

        out = await self._plan(setting=self._bound(), plan=plan)

        self.assertEqual(out.mode, "dns")
        self.assertIn("只改 dnsmgr 里的 A 记录", out.message)
        self.assertIn("更新已有 A 记录", out.message)

    async def test_refusal_reason_is_shown_instead_of_hidden(self):
        out = await self._plan(
            setting=self._bound(), error=node_endpoint.NodeEndpointError("dnsmgr 读不到 hk.example.com 的 A 记录")
        )

        self.assertTrue(out.bound)
        self.assertFalse(out.ok)
        self.assertIn("dnsmgr 读不到", out.message)

    async def test_unbound_instance_has_nothing_to_link(self):
        out = await self._plan(setting=SimpleNamespace(xiaov2board_node_id=None, xiaov2board_node_type=None))

        self.assertFalse(out.bound)


if __name__ == "__main__":
    unittest.main()
