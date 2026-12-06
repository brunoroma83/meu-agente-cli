import json
import os
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from meu_agente_cli import db, llm
from meu_agente_cli.web.server import app


class _FakeStreamResponse:
    def __init__(self, status_code: int, lines=None, body: str = ""):
        self.status_code = status_code
        self._lines = lines or []
        self._body = body
        self.closed = False

    def iter_lines(self):
        for ln in self._lines:
            yield ln

    def read(self):
        return self._body.encode("utf-8")

    def close(self):
        self.closed = True


class TestLLMTokenTracking(unittest.TestCase):
    def test_openai_compat_non_stream_records_exact_tokens(self):
        fake_res = mock.MagicMock(status_code=200)
        fake_res.json.return_value = {
            "choices": [{"message": {"content": "Olá do Gemini!"}}],
            "usage": {"prompt_tokens": 120, "completion_tokens": 35, "total_tokens": 155},
        }
        recorded = []

        def fake_record(**kwargs):
            recorded.append(kwargs)
            return True

        tok = llm.set_usage_context(source="web")
        meta_tok = llm._current_call_meta_var.set({"llm_config_id": 3, "llm_name": "Gemini Flash", "is_failover": False})
        try:
            with mock.patch("httpx.post", return_value=fake_res), \
                 mock.patch("meu_agente_cli.db.record_llm_token_usage", side_effect=fake_record):
                out = llm._execute_single_provider(
                    "gemini",
                    "gemini-2.5-flash",
                    "fake-key",
                    "",
                    [{"role": "user", "content": "oi"}],
                    stream=False,
                )
        finally:
            llm._current_call_meta_var.reset(meta_tok)
            llm.reset_usage_context(tok)

        self.assertEqual(out, "Olá do Gemini!")
        self.assertEqual(len(recorded), 1)
        self.assertEqual(recorded[0]["llm_config_id"], 3)
        self.assertEqual(recorded[0]["llm_name"], "Gemini Flash")
        self.assertEqual(recorded[0]["input_tokens"], 120)
        self.assertEqual(recorded[0]["output_tokens"], 35)
        self.assertFalse(recorded[0]["is_estimated"])
        self.assertEqual(recorded[0]["source"], "web")

    def test_openai_compat_stream_records_exact_usage_chunk_with_empty_choices(self):
        sse_lines = [
            'data: {"choices": [{"delta": {"content": "Olá "}}]}',
            'data: {"choices": [{"delta": {"content": "Qwen!"}}]}',
            'data: {"choices": [], "usage": {"prompt_tokens": 200, "completion_tokens": 45}}',
            "data: [DONE]",
        ]
        fake_resp = _FakeStreamResponse(200, lines=sse_lines)
        fake_client = mock.MagicMock()
        fake_client.send.return_value = fake_resp
        recorded = []

        with mock.patch("httpx.Client", return_value=fake_client), \
             mock.patch("meu_agente_cli.db.record_llm_token_usage", side_effect=lambda **kw: recorded.append(kw) or True):
            gen = llm._execute_single_provider(
                "qwen", "qwen-plus", "k", "", [{"role": "user", "content": "teste"}], stream=True
            )
            text = "".join(list(gen))

        self.assertEqual(text, "Olá Qwen!")
        self.assertEqual(len(recorded), 1)
        self.assertEqual(recorded[0]["input_tokens"], 200)
        self.assertEqual(recorded[0]["output_tokens"], 45)
        self.assertFalse(recorded[0]["is_estimated"])

    def test_openai_stream_retries_without_stream_options_on_400(self):
        resp_400 = _FakeStreamResponse(400, body='{"error": "Unknown field stream_options"}')
        resp_ok = _FakeStreamResponse(
            200,
            lines=['data: {"choices": [{"delta": {"content": "Resposta local"}}]}', "data: [DONE]"],
        )
        fake_client = mock.MagicMock()
        fake_client.send.side_effect = [resp_400, resp_ok]
        recorded = []

        with mock.patch("httpx.Client", return_value=fake_client), \
             mock.patch("meu_agente_cli.db.record_llm_token_usage", side_effect=lambda **kw: recorded.append(kw) or True):
            gen = llm._execute_single_provider(
                "lm_studio", "local-model", "", "http://localhost:1234", [{"role": "user", "content": "olá"}], stream=True
            )
            text = "".join(list(gen))

        self.assertEqual(text, "Resposta local")
        self.assertEqual(fake_client.send.call_count, 2)
        self.assertEqual(len(recorded), 1)
        self.assertTrue(recorded[0]["is_estimated"])
        self.assertGreater(recorded[0]["input_tokens"], 0)
        self.assertGreater(recorded[0]["output_tokens"], 0)

    def test_claude_stream_extracts_input_and_output_tokens(self):
        sse_lines = [
            'data: {"type": "message_start", "message": {"usage": {"input_tokens": 88}}}',
            'data: {"type": "content_block_delta", "delta": {"text": "Oi Claude"}}',
            'data: {"type": "message_delta", "usage": {"output_tokens": 19}}',
        ]
        fake_resp = _FakeStreamResponse(200, lines=sse_lines)
        fake_client = mock.MagicMock()
        fake_client.send.return_value = fake_resp
        recorded = []

        with mock.patch("httpx.Client", return_value=fake_client), \
             mock.patch("meu_agente_cli.db.record_llm_token_usage", side_effect=lambda **kw: recorded.append(kw) or True):
            gen = llm._execute_single_provider(
                "claude", "claude-3-5-sonnet-latest", "ckey", "", [{"role": "user", "content": "oi"}], stream=True
            )
            text = "".join(list(gen))

        self.assertEqual(text, "Oi Claude")
        self.assertEqual(recorded[0]["input_tokens"], 88)
        self.assertEqual(recorded[0]["output_tokens"], 19)
        self.assertFalse(recorded[0]["is_estimated"])

    def test_multimodal_token_estimate_does_not_count_raw_base64(self):
        huge_b64 = "A" * 100_000
        msgs = [{
            "role": "user",
            "content": [
                {"type": "text", "text": "Leia este cupom"},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{huge_b64}"}},
            ],
        }]
        est = llm._estimate_tokens_from_messages(msgs)
        self.assertLess(est, 500)

    def test_resolve_provider_target_honors_custom_base_url(self):
        prov, url, _, _ = llm._resolve_provider_target("lm_studio", "", "http://192.168.1.99:1234/")
        self.assertEqual(prov, "lm_studio")
        self.assertEqual(url, "http://192.168.1.99:1234")

        prov2, url2, _, _ = llm._resolve_provider_target("qwen", "k", "https://proxy.meu.dev/v1/")
        self.assertEqual(prov2, "qwen")
        self.assertEqual(url2, "https://proxy.meu.dev/v1")


class TestLLMDbRules(unittest.TestCase):
    def test_toggle_blocks_disabling_primary_llm(self):
        primary_cfg = {
            "id": 1, "name": "Gemini", "provider": "gemini", "model": "gemini-2.5-flash",
            "api_key": "k", "base_url": "", "is_active": True, "is_primary": True, "is_backup": False,
        }
        with mock.patch("meu_agente_cli.db.get_llm_config", return_value=primary_cfg):
            updated, err = db.toggle_llm_config(1)
        self.assertIsNone(updated)
        self.assertIn("Principal", err)

    def test_set_primary_blocks_inactive_llm(self):
        inactive_cfg = {
            "id": 2, "name": "Qwen", "provider": "qwen", "model": "qwen-plus",
            "api_key": "k", "base_url": "", "is_active": False, "is_primary": False, "is_backup": False,
        }
        with mock.patch("meu_agente_cli.db.get_llm_config", return_value=inactive_cfg):
            updated, err = db.set_primary_llm_config(2)
        self.assertIsNone(updated)
        self.assertIn("desativado", err)

    def test_delete_blocks_deleting_primary_llm(self):
        primary_cfg = {
            "id": 1, "name": "LM Studio", "provider": "lm_studio", "model": "gemma",
            "api_key": "", "base_url": "", "is_active": True, "is_primary": True, "is_backup": False,
        }
        with mock.patch("meu_agente_cli.db.get_llm_config", return_value=primary_cfg):
            deleted, err = db.delete_llm_config(1)
        self.assertFalse(deleted)
        self.assertIn("Principal", err)


class TestLLMWebApiEndpoints(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.env_patcher = mock.patch.dict(
            os.environ,
            {"WEB_AUTH_TOKEN": "llm-api-token", "WEB_DISABLE_AUTH": "false"},
        )
        cls.env_patcher.start()
        cls.client = TestClient(app)
        cls.headers = {"Authorization": "Bearer llm-api-token"}

    @classmethod
    def tearDownClass(cls):
        cls.env_patcher.stop()

    def test_llms_endpoints_require_auth(self):
        self.assertEqual(self.client.get("/api/llms").status_code, 401)
        self.assertEqual(self.client.get("/api/llms/usage").status_code, 401)

    def test_get_llms_masks_api_key_and_includes_usage(self):
        fake_configs = [
            {
                "id": 10, "name": "Gemini Flash", "provider": "gemini", "model": "gemini-2.5-flash",
                "api_key": "SECRET-GEMINI-KEY", "base_url": "", "is_active": True, "is_primary": True, "is_backup": False,
                "created_at": "05/12/2026", "updated_at": "05/12/2026",
            }
        ]
        fake_usage = {
            "period": "all",
            "totals": {"requests": 4, "input_tokens": 500, "output_tokens": 200, "total_tokens": 700, "estimated_requests": 0},
            "by_llm": [{"llm_config_id": 10, "requests": 4, "input_tokens": 500, "output_tokens": 200, "total_tokens": 700}],
        }
        with mock.patch("meu_agente_cli.db.list_llm_configs", return_value=fake_configs), \
             mock.patch("meu_agente_cli.db.get_llm_token_usage_summary", return_value=fake_usage):
            res = self.client.get("/api/llms", headers=self.headers)

        self.assertEqual(res.status_code, 200)
        self.assertNotIn("SECRET-GEMINI-KEY", res.text)
        item = res.json()["llms"][0]
        self.assertNotIn("api_key", item)
        self.assertTrue(item["has_api_key"])
        self.assertEqual(item["usage"]["total_tokens"], 700)

    def test_create_llm_blocks_ssrf_base_url_and_allows_cloudflare_account_id(self):
        r_ssrf = self.client.post(
            "/api/llms",
            json={
                "name": "Evil", "provider": "custom", "model": "m",
                "base_url": "http://169.254.169.254/latest/meta-data",
            },
            headers=self.headers,
        )
        self.assertEqual(r_ssrf.status_code, 400)

        created_cf = {
            "id": 11, "name": "CF Qwen", "provider": "cloudflare", "model": "@cf/qwen/qwen3-30b-a3b-fp8",
            "api_key": "cf-tok", "base_url": "acct123456", "is_active": True, "is_primary": False, "is_backup": True,
            "created_at": None, "updated_at": None,
        }
        with mock.patch("meu_agente_cli.db.create_llm_config", return_value=(created_cf, None)):
            r_cf = self.client.post(
                "/api/llms",
                json={
                    "name": "CF Qwen", "provider": "cloudflare", "model": "@cf/qwen/qwen3-30b-a3b-fp8",
                    "api_key": "cf-tok", "base_url": "acct123456", "is_backup": True,
                },
                headers=self.headers,
            )
        self.assertEqual(r_cf.status_code, 200)
        self.assertNotIn("cf-tok", r_cf.text)
        self.assertTrue(r_cf.json()["llm"]["has_api_key"])

    def test_create_llm_ignores_mcp_allowed_hosts_for_external_base_url(self):
        created_qwen = {
            "id": 12, "name": "Qwen 3.8-Flash", "provider": "qwen", "model": "qwen3.8-flash",
            "api_key": "sk-qwen", "base_url": "https://ws-0y8jq1w0zd9pd1km.ap-southeast-1.maas.aliyuncs.com/compatible-mode/v1",
            "is_active": True, "is_primary": False, "is_backup": True,
            "created_at": None, "updated_at": None,
        }
        with mock.patch.dict(os.environ, {"MCP_ALLOWED_HOSTS": "meu-financeiro-service,crm_app"}), \
             mock.patch("meu_agente_cli.db.create_llm_config", return_value=(created_qwen, None)):
            r_qwen = self.client.post(
                "/api/llms",
                json={
                    "name": "Qwen 3.8-Flash",
                    "provider": "qwen",
                    "model": "qwen3.8-flash",
                    "api_key": "sk-qwen",
                    "base_url": "https://ws-0y8jq1w0zd9pd1km.ap-southeast-1.maas.aliyuncs.com/compatible-mode/v1",
                    "is_backup": True,
                },
                headers=self.headers,
            )
        self.assertEqual(r_qwen.status_code, 200)
        self.assertTrue(r_qwen.json()["success"])

    def test_llm_usage_and_test_endpoint(self):
        fake_summary = {
            "period": "today",
            "totals": {"requests": 2, "input_tokens": 300, "output_tokens": 150, "total_tokens": 450, "estimated_requests": 0},
            "by_llm": [],
        }
        with mock.patch("meu_agente_cli.db.get_llm_token_usage_summary", return_value=fake_summary), \
             mock.patch("meu_agente_cli.db.list_recent_token_usage", return_value=[]):
            r = self.client.get("/api/llms/usage?period=today", headers=self.headers)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["totals"]["total_tokens"], 450)

        fake_cfg = {
            "id": 5, "name": "OpenAI", "provider": "openai", "model": "gpt-4o-mini",
            "api_key": "sk-stored", "base_url": "", "is_active": True, "is_primary": False, "is_backup": False,
        }
        with mock.patch("meu_agente_cli.db.get_llm_config", return_value=fake_cfg), \
             mock.patch("meu_agente_cli.llm.test_llm_config_connection", return_value=(True, "OK")) as mock_test:
            r_test = self.client.post("/api/llms/5/test", headers=self.headers)
        self.assertEqual(r_test.status_code, 200)
        self.assertTrue(r_test.json()["success"])
        mock_test.assert_called_once_with("openai", "gpt-4o-mini", "sk-stored", "")


if __name__ == "__main__":
    unittest.main()
