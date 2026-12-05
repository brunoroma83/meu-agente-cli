import asyncio
import json
import os
import threading
import unittest
from datetime import datetime, timedelta
from unittest import mock

import psycopg
from fastapi.testclient import TestClient

from meu_agente_cli import agent, db, llm, mcp_client, scheduler, tts
from meu_agente_cli.web.server import app


class TestP2ConnectionPoolAndBatch(unittest.TestCase):
    def setUp(self):
        db.reset_pool()

    def tearDown(self):
        db.reset_pool()

    def test_connection_pool_reuses_and_rolls_back_dirty_connection(self):
        fake_raw = mock.MagicMock()
        fake_raw.closed = False
        fake_raw.broken = False
        fake_raw.autocommit = False
        fake_raw.info.transaction_status = psycopg.pq.TransactionStatus.INTRANS

        with mock.patch("meu_agente_cli.db._open_raw_connection", return_value=fake_raw) as mock_open:
            with db.get_connection() as c1:
                self.assertIs(c1._raw, fake_raw)
            # Ao devolver ao pool com transação aberta, deve dar rollback
            fake_raw.rollback.assert_called_once()

            # Segunda chamada deve reutilizar do pool sem abrir nova conexão
            fake_raw.info.transaction_status = psycopg.pq.TransactionStatus.IDLE
            with db.get_connection() as c2:
                self.assertIs(c2._raw, fake_raw)

            mock_open.assert_called_once()

    def test_get_backup_llm_config_uses_single_batch_query(self):
        rows = [
            ("backup_llm_enabled", "true"),
            ("backup_llm_provider", "cloudflare"),
            ("backup_active_model", "@cf/qwen/qwen3-30b-a3b-fp8"),
            ("backup_provider_api_key", "secret"),
            ("backup_provider_base_url", "acc-1"),
        ]

        class FakeCursor:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def execute(self, q, params=None):
                self.q = q

            def fetchall(self):
                return rows

        class FakeConn:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def cursor(self):
                return FakeCursor()

        with mock.patch("meu_agente_cli.db.get_connection", return_value=FakeConn()) as mock_conn:
            cfg = db.get_backup_llm_config()

        mock_conn.assert_called_once()
        self.assertTrue(cfg["enabled"])
        self.assertEqual(cfg["provider"], "cloudflare")
        self.assertEqual(cfg["model"], "@cf/qwen/qwen3-30b-a3b-fp8")


class TestP2ContextVarIsolation(unittest.TestCase):
    def test_llm_failover_callback_isolated_between_threads(self):
        results = {}
        barrier = threading.Barrier(2)

        def worker(name: str):
            calls = []
            tok = llm.set_failover_callback(lambda *args: calls.append(name))
            try:
                barrier.wait(timeout=3)
                llm.notify_failover("lm_studio", "m1", "gemini", "m2", "timeout")
                results[name] = calls
            finally:
                llm.reset_failover_callback(tok)

        t1 = threading.Thread(target=worker, args=("thread-A",))
        t2 = threading.Thread(target=worker, args=("thread-B",))
        t1.start()
        t2.start()
        t1.join(timeout=5)
        t2.join(timeout=5)

        self.assertEqual(results["thread-A"], ["thread-A"])
        self.assertEqual(results["thread-B"], ["thread-B"])

    def test_tts_last_generated_audio_isolated_between_threads(self):
        results = {}
        barrier = threading.Barrier(2)

        def worker(name: str, audio_path: str):
            tts.set_last_generated_audio(audio_path)
            barrier.wait(timeout=3)
            results[name] = tts.pop_last_generated_audio()

        t1 = threading.Thread(target=worker, args=("t1", "/tmp/a.mp3"))
        t2 = threading.Thread(target=worker, args=("t2", "/tmp/b.mp3"))
        t1.start()
        t2.start()
        t1.join(timeout=5)
        t2.join(timeout=5)

        self.assertEqual(results["t1"], "/tmp/a.mp3")
        self.assertEqual(results["t2"], "/tmp/b.mp3")


class TestP2AgentRunnerAndSSE(unittest.TestCase):
    def test_agent_runner_streams_tokens_and_handles_tool_calls(self):
        turn_responses = [
            iter(['{"tool": "calculator_tool", "args": {"expression": "6 * 7"}}']),
            iter(["O resultado ", "é **42**!"]),
        ]

        def fake_chat(model, messages, stream=True):
            return turn_responses.pop(0)

        with mock.patch("meu_agente_cli.db.get_setting", return_value="test-model"), \
             mock.patch("meu_agente_cli.db.get_chat_history_limit", return_value=4), \
             mock.patch("meu_agente_cli.db.get_chat_history", return_value=[]), \
             mock.patch("meu_agente_cli.db.save_chat_message"), \
             mock.patch("meu_agente_cli.agent.check_and_trigger_memory_extraction"), \
             mock.patch("meu_agente_cli.llm.build_system_prompt", return_value="sys"), \
             mock.patch("meu_agente_cli.llm.chat_completion", side_effect=fake_chat):
            runner = agent.AgentRunner(allow_interactive=False, save_history=True, max_turns=5)
            events = list(runner.run_stream("quanto é 6 vezes 7?"))

        types = [e["type"] for e in events]
        self.assertIn("tool_start", types)
        self.assertIn("tool_end", types)
        self.assertIn("token", types)
        self.assertIn("response", types)
        self.assertEqual(types[-1], "done")

        token_text = "".join(e["content"] for e in events if e["type"] == "token")
        self.assertEqual(token_text, "O resultado é **42**!")
        # Garante que o JSON bruto da tool não vazou como token
        self.assertNotIn("calculator_tool", token_text)

    def test_web_chat_stream_sse_emits_real_incremental_tokens(self):
        fake_events = [
            {"type": "status", "content": "Pensando..."},
            {"type": "token", "content": "Olá "},
            {"type": "token", "content": "mundo!"},
            {"type": "response", "content": "Olá mundo!", "streamed": True},
            {"type": "done"},
        ]

        with mock.patch.dict(os.environ, {"WEB_AUTH_TOKEN": "sse-token", "WEB_DISABLE_AUTH": "false"}), \
             mock.patch("meu_agente_cli.agent.process_agent_turn_events", return_value=iter(fake_events)):
            client = TestClient(app)
            res = client.post(
                "/api/chat/stream",
                json={"message": "oi"},
                headers={"Authorization": "Bearer sse-token"},
            )

        self.assertEqual(res.status_code, 200)
        parsed = []
        for line in res.text.splitlines():
            if line.startswith("data: "):
                parsed.append(json.loads(line[6:]))
        self.assertEqual([e["type"] for e in parsed], ["status", "token", "token", "response", "done"])
        self.assertEqual("".join(e["content"] for e in parsed if e["type"] == "token"), "Olá mundo!")


class TestP2SchedulerAndMCPDecoupling(unittest.TestCase):
    def test_scheduler_logs_to_cron_job_logs_not_user_notes(self):
        with mock.patch("meu_agente_cli.scheduler.run_subagent_loop", new=mock.AsyncMock(return_value="LOG OK")), \
             mock.patch("meu_agente_cli.db.add_cron_job_log", return_value=True) as mock_cron_log, \
             mock.patch("meu_agente_cli.db.add_user_note") as mock_user_note:
            asyncio.run(scheduler.run_and_log_job(5, "Relatório Diário", "faça relatório"))

        mock_cron_log.assert_called_once_with(5, "Relatório Diário", "LOG OK", "success")
        mock_user_note.assert_not_called()

    def test_api_cron_logs_endpoint(self):
        fake_logs = [
            {
                "id": 1,
                "job_id": 5,
                "job_name": "Relatório Diário",
                "status": "success",
                "output": "Tudo certo",
                "executed_at": datetime(2026, 12, 5, 11, 0, 0),
            }
        ]
        with mock.patch.dict(os.environ, {"WEB_AUTH_TOKEN": "cron-token", "WEB_DISABLE_AUTH": "false"}), \
             mock.patch("meu_agente_cli.db.list_cron_job_logs", return_value=fake_logs):
            client = TestClient(app)
            res = client.get("/api/cron/logs", headers={"Authorization": "Bearer cron-token"})

        self.assertEqual(res.status_code, 200)
        logs = res.json()["logs"]
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0]["job_name"], "Relatório Diário")
        self.assertEqual(logs[0]["executed_at"], "05/12/2026 11:00:00")

    def test_mcp_prompt_instructions_decoupled_from_crm_and_supports_prompt_hint(self):
        fake_servers = [
            {
                "name": "meu-financeiro",
                "url": "http://meu-financeiro:8000/sse",
                "is_active": True,
                "prompt_hint": "Sempre confirme o valor e a categoria antes de lançar despesas.",
            }
        ]
        fake_tools = [
            {
                "name": "registrar_despesa",
                "description": "Registra uma despesa pessoal",
                "input_schema": {"properties": {"valor": {"type": "number"}}, "required": ["valor"]},
            }
        ]
        with mock.patch("meu_agente_cli.db.list_mcp_servers", return_value=fake_servers), \
             mock.patch("meu_agente_cli.mcp_client.fetch_server_tools", return_value=fake_tools):
            blocks = mcp_client.get_mcp_prompt_instructions()

        joined = "\n".join(blocks)
        self.assertIn("mcp_meu-financeiro_registrar_despesa", joined)
        self.assertIn("Sempre confirme o valor e a categoria", joined)
        self.assertNotIn("list_tasks", joined)
        self.assertNotIn("contatos do CRM", joined)


if __name__ == "__main__":
    unittest.main()
