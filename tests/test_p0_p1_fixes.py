import asyncio
import os
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from rich.console import Console

from meu_agente_cli import agent, db, llm, main, mcp_client, scheduler, security, tools


class TestP0StabilityFixes(unittest.TestCase):
    def test_llm_cloudflare_uses_os_environ_without_name_error(self):
        with mock.patch.dict(
            os.environ,
            {"CLOUDFLARE_API_TOKEN": "cf-token-xyz", "CLOUDFLARE_ACCOUNT_ID": "cf-acc-999"},
        ):
            prov, url, headers, is_claude = llm._resolve_provider_target("cloudflare", "", "")
            self.assertEqual(prov, "cloudflare")
            self.assertEqual(url, "https://api.cloudflare.com/client/v4/accounts/cf-acc-999/ai/run")
            self.assertEqual(headers["Authorization"], "Bearer cf-token-xyz")
            self.assertFalse(is_claude)

    def test_llm_gemini_openai_endpoint_fixed(self):
        prov, url, headers, _ = llm._resolve_provider_target("gemini", "gem-key", "")
        self.assertEqual(prov, "gemini")
        self.assertEqual(url, "https://generativelanguage.googleapis.com/v1beta/openai")
        self.assertEqual(headers["Authorization"], "Bearer gem-key")

    def test_main_has_os_imported_at_module_level(self):
        import importlib
        main_mod = importlib.import_module("meu_agente_cli.main")
        self.assertTrue(hasattr(main_mod, "os"))

    def test_silent_memory_extraction_preserves_chronological_order(self):
        captured_messages = []

        def fake_chat(model, messages, stream=False):
            captured_messages.extend(messages)
            return "{}"

        chronological_history = [
            ("user", "Primeira mensagem antiga"),
            ("assistant", "Primeira resposta"),
            ("user", "Segunda mensagem recente"),
        ]
        with mock.patch("meu_agente_cli.db.get_chat_history", return_value=chronological_history), \
             mock.patch("meu_agente_cli.db.get_user_profile", return_value={}), \
             mock.patch("meu_agente_cli.db.get_setting", return_value="test-model"), \
             mock.patch("meu_agente_cli.llm.chat_completion", side_effect=fake_chat):
            agent.run_silent_memory_extraction("bruno")

        self.assertEqual(len(captured_messages), 2)
        user_prompt = captured_messages[1]["content"]
        idx_first = user_prompt.index("Primeira mensagem antiga")
        idx_second = user_prompt.index("Segunda mensagem recente")
        self.assertLess(idx_first, idx_second)

    def test_mcp_http_branch_passes_sanitized_arguments(self):
        server_data = {
            "name": "srv",
            "url": "http://example.local/mcp",
            "api_key": None,
            "transport": "http",
            "headers": {},
            "is_active": True,
        }
        schema_tools = [
            {
                "name": "create_item",
                "input_schema": {
                    "properties": {
                        "project_id": {"type": "integer"},
                        "optional_note": {"type": "string"},
                    },
                    "required": ["project_id"],
                },
            }
        ]
        raw_args = {"project_id": "42", "optional_note": ""}

        captured = {}

        async def fake_http_call(target_url, actual_tool_name, arguments, headers):
            captured["args"] = arguments
            return "ok"

        with mock.patch("meu_agente_cli.db.get_mcp_server", return_value=server_data), \
             mock.patch("meu_agente_cli.mcp_client.fetch_server_tools", return_value=schema_tools), \
             mock.patch("meu_agente_cli.mcp_client._http_jsonrpc_call_tool", side_effect=fake_http_call):
            res = mcp_client.call_mcp_tool("srv", "create_item", raw_args)

        self.assertEqual(res, "ok")
        self.assertEqual(captured["args"], {"project_id": 42})

    def test_scheduler_marks_invalid_cron_as_error_instead_of_looping(self):
        past = datetime.now() - timedelta(minutes=5)
        bad_row = (99, "Job Quebrado", "INVALID CRON EXPR", past, None, "teste", "active")
        executed_sql = []

        class FakeCursor:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def execute(self, query, params=None):
                executed_sql.append((query, params))

            def fetchall(self):
                return [bad_row]

        class FakeConn:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def cursor(self):
                return FakeCursor()

            def commit(self):
                pass

        with mock.patch("meu_agente_cli.db.get_connection", return_value=FakeConn()):
            claimed = db.claim_due_cron_jobs(now=datetime.now())

        self.assertEqual(claimed, [])
        self.assertTrue(any("FOR UPDATE SKIP LOCKED" in q for q, _ in executed_sql))
        self.assertTrue(any("status = 'error'" in q and p == (99,) for q, p in executed_sql))

    def test_update_cron_job_recalculates_next_run(self):
        old_next = datetime(2026, 1, 1, 0, 0, 0)
        existing_job = {
            "id": 7,
            "name": "Resumo",
            "cron_expression": "0 8 * * *",
            "next_run": old_next,
            "last_run": None,
            "task_prompt": "resumo",
            "status": "active",
        }
        executed_params = {}

        class FakeCursor:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def execute(self, query, params):
                executed_params["query"] = query
                executed_params["params"] = params

        class FakeConn:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def cursor(self):
                return FakeCursor()

            def commit(self):
                pass

        with mock.patch("meu_agente_cli.db.get_active_cron_jobs", return_value=[existing_job]), \
             mock.patch("meu_agente_cli.db.get_connection", return_value=FakeConn()):
            ok = db.update_cron_job(7, None, "*/15 * * * *", None)

        self.assertTrue(ok)
        self.assertIn("next_run = %s", executed_params["query"])
        new_next_run = executed_params["params"][2]
        self.assertNotEqual(new_next_run, old_next)
        self.assertGreater(new_next_run, datetime.now() - timedelta(seconds=5))


class TestP1SecurityFixes(unittest.TestCase):
    def test_safe_command_whitelist_blocks_dangerous_commands_and_bypasses(self):
        with mock.patch("meu_agente_cli.security.get_safe_executables", return_value=security.SAFE_EXECUTABLES.copy()):
            self.assertTrue(security.is_command_safe("ls -la"))
            self.assertTrue(security.is_command_safe("df -h"))
            self.assertTrue(security.is_command_safe("pwd"))

            # Removidos da whitelist padrão
            self.assertFalse(security.is_command_safe("cat /app/.env"))
            self.assertFalse(security.is_command_safe("gcloud projects list"))

            # Spoofing de caminho e injeção de shell
            self.assertFalse(security.is_command_safe("/tmp/evil/ls"))
            self.assertFalse(security.is_command_safe("./ls"))
            self.assertFalse(security.is_command_safe("ls; rm -rf /"))
            self.assertFalse(security.is_command_safe("ls | grep secret"))
            self.assertFalse(security.is_command_safe("ls *.env"))
            self.assertFalse(security.is_command_safe("echo $(whoami)"))
            self.assertFalse(security.is_command_safe("ls ~"))

    def test_run_safe_command_rejects_unsafe_without_spawning_process(self):
        with mock.patch("meu_agente_cli.security.subprocess.run") as mock_run:
            code, out, err = security.run_safe_command("cat /etc/passwd")
            self.assertEqual(code, -1)
            self.assertIn("rejeitado", err)
            mock_run.assert_not_called()

    def test_password_hashing_uses_pbkdf2_and_upgrades_legacy(self):
        h1 = security.hash_password("MinhaSenhaForte!123")
        h2 = security.hash_password("MinhaSenhaForte!123")
        self.assertTrue(h1.startswith("pbkdf2_sha256$"))
        self.assertNotEqual(h1, h2)  # salt aleatório por hash

        class FakeCursor:
            def __init__(self, stored_ref):
                self.stored_ref = stored_ref

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def execute(self, sql_q, params=None):
                if sql_q.strip().upper().startswith("UPDATE"):
                    self.stored_ref["val"] = params[0]

            def fetchone(self):
                return (self.stored_ref["val"],)

        class FakeConn:
            def __init__(self, stored_ref):
                self.stored_ref = stored_ref

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def cursor(self):
                return FakeCursor(self.stored_ref)

            def commit(self):
                pass

        # Verifica PBKDF2
        ref_modern = {"val": h1}
        with mock.patch("meu_agente_cli.security.get_connection", side_effect=lambda: FakeConn(ref_modern)):
            self.assertTrue(security.verify_password("MinhaSenhaForte!123"))
            self.assertFalse(security.verify_password("SenhaErrada"))

        # Verifica compatibilidade legado + upgrade automático para PBKDF2
        ref_legacy = {"val": security._legacy_sha256_hash("SenhaAntiga")}
        with mock.patch("meu_agente_cli.security.get_connection", side_effect=lambda: FakeConn(ref_legacy)):
            self.assertTrue(security.verify_password("SenhaAntiga"))
        self.assertTrue(ref_legacy["val"].startswith("pbkdf2_sha256$"))

    def test_single_unsafe_command_keeps_safe_mode_enabled(self):
        console = Console(color_system=None, force_terminal=False)
        security.set_safe_mode(True)
        with mock.patch("meu_agente_cli.security.is_command_safe", return_value=False), \
             mock.patch("getpass.getpass", return_value="correta"), \
             mock.patch("meu_agente_cli.security.verify_password", return_value=True), \
             mock.patch("meu_agente_cli.agent.Confirm.ask", return_value=True), \
             mock.patch("meu_agente_cli.security.run_bash_command", return_value=(0, "ok", "")):
            res = agent.handle_cli_tool_execution("rm -f /tmp/foo", console)

        self.assertIn("Código de saída: 0", res)
        self.assertTrue(security.is_safe_mode())

    def test_calculator_tool_safe_ast_blocks_dos_and_code_execution(self):
        self.assertEqual(tools.calculator_tool(expression="(10 + 5) * 2"), "Resultado: 30")
        self.assertEqual(tools.calculator_tool(expression="10 / 0"), "Resultado: Erro: Divisão por zero.")
        self.assertIn("Erro:", tools.calculator_tool(expression="9**9**9**9"))
        self.assertIn("Erro:", tools.calculator_tool(expression="__import__('os').system('id')"))
        self.assertIn("Erro:", tools.calculator_tool(expression="1+" * 120 + "1"))

    def test_local_file_path_validation_blocks_sensitive_and_outside_paths(self):
        # Bloqueia .env mesmo com ALLOW_UNRESTRICTED_LOCAL_FILE_READ
        with mock.patch.dict(os.environ, {"ALLOW_UNRESTRICTED_LOCAL_FILE_READ": "true"}):
            path_obj, err = tools._validate_local_file_path(".env")
            self.assertIsNone(path_obj)
            self.assertIn("Acesso negado", err)

        # Bloqueia arquivo fora de uploads/ e docs/
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
            tmp_path = tmp.name
        try:
            with mock.patch.dict(os.environ, {"ALLOW_UNRESTRICTED_LOCAL_FILE_READ": "false"}):
                res = tools.extract_pdf_text(tmp_path)
                self.assertIn("Acesso negado", res)
        finally:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)

    def test_get_weather_uses_query_params_safely(self):
        fake_geo = mock.MagicMock(status_code=200)
        fake_geo.json.return_value = {"results": []}
        with mock.patch("httpx.get", return_value=fake_geo) as mock_get:
            res = tools.get_weather("São Paulo&evil=1")
        self.assertIn("não encontrada", res)
        _, kwargs = mock_get.call_args
        self.assertEqual(kwargs["params"]["name"], "São Paulo&evil=1")

    def test_telegram_blocks_interactive_slash_commands(self):
        from meu_agente_cli import telegram_app

        msg = mock.MagicMock()
        msg.chat.id = 12345
        msg.from_user.username = "tester"
        msg.text = "/unsafe"

        with mock.patch.object(telegram_app, "authorized_ids", [12345]), \
             mock.patch.object(telegram_app.bot, "send_chat_action"), \
             mock.patch.object(telegram_app.bot, "reply_to") as mock_reply, \
             mock.patch("meu_agente_cli.telegram_app.handle_slash_command") as mock_slash:
            telegram_app.handle_incoming_message(msg)

        mock_slash.assert_not_called()
        mock_reply.assert_called()
        self.assertIn("interativa", mock_reply.call_args[0][1])

    def test_telegram_document_upload_sanitizes_path_traversal_and_handles_csv(self):
        from meu_agente_cli import telegram_app

        msg = mock.MagicMock()
        msg.chat.id = 12345
        msg.document.file_size = 100
        msg.document.file_id = "fid1"
        msg.document.file_name = "../../evil_traversal.csv"
        msg.caption = "Resuma os dados"

        fake_file_info = mock.MagicMock(file_path="docs/file.csv")
        uploads_dir = Path(telegram_app.__file__).resolve().parent.parent.parent / "uploads"
        expected_file = uploads_dir / "evil_traversal.csv"

        try:
            with mock.patch.object(telegram_app, "authorized_ids", [12345]), \
                 mock.patch.object(telegram_app.bot, "send_chat_action"), \
                 mock.patch.object(telegram_app.bot, "get_file", return_value=fake_file_info), \
                 mock.patch.object(telegram_app.bot, "download_file", return_value=b"col1,col2\n1,2\n"), \
                 mock.patch.object(telegram_app.bot, "reply_to"), \
                 mock.patch("meu_agente_cli.telegram_app.handle_slash_command") as mock_slash, \
                 mock.patch("meu_agente_cli.telegram_app.reply_formatted"), \
                 mock.patch("meu_agente_cli.telegram_app.check_and_send_generated_audio"), \
                 mock.patch("meu_agente_cli.agent.process_agent_turn_silent", return_value="Resumo OK") as mock_agent:
                telegram_app.handle_document_upload(msg)

            # Não deve chamar /finance import legado e não deve gravar fora de uploads/
            mock_slash.assert_not_called()
            mock_agent.assert_called_once()
            self.assertTrue(expected_file.exists())
            self.assertFalse((uploads_dir.parent.parent / "evil_traversal.csv").exists())
        finally:
            if expected_file.exists():
                expected_file.unlink()


if __name__ == "__main__":
    unittest.main()
