import os
import unittest
from unittest import mock
from fastapi.testclient import TestClient

from meu_agente_cli.web.server import app


class TestBromaWebServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.env_patcher = mock.patch.dict(
            os.environ,
            {"WEB_AUTH_TOKEN": "test-secret-token-123", "WEB_DISABLE_AUTH": "false"},
        )
        cls.env_patcher.start()
        cls.client = TestClient(app)
        cls.auth_headers = {"Authorization": "Bearer test-secret-token-123"}

    @classmethod
    def tearDownClass(cls):
        cls.env_patcher.stop()

    def test_serve_index_html(self):
        """Verifica se a rota GET / entrega o template HTML do BROMA Terminal."""
        res = self.client.get("/")
        self.assertEqual(res.status_code, 200)
        self.assertIn("BROMA Agent", res.text)
        self.assertIn("terminal-canvas", res.text)
        self.assertIn("pixel-logo", res.text)
        self.assertIn("auth-modal", res.text)

    def test_mobile_responsive_markup_and_css(self):
        """Garante que o template e o CSS incluem controles e media queries de responsividade mobile."""
        html_res = self.client.get("/")
        self.assertEqual(html_res.status_code, 200)
        html = html_res.text
        for token in (
            "viewport-fit=cover",
            'id="drawer-backdrop"',
            'id="btn-mobile-menu"',
            'id="btn-mobile-panel"',
            'id="btn-close-left"',
            'id="btn-close-right"',
            'class="mobile-brand-banner"',
        ):
            self.assertIn(token, html)

        # Todas as tabelas .terminal-table devem estar dentro de .table-responsive
        table_count = html.count('class="terminal-table"')
        responsive_wrapper_count = html.count('class="table-responsive"')
        self.assertGreaterEqual(table_count, 5)
        self.assertGreaterEqual(responsive_wrapper_count, table_count)

        css_res = self.client.get("/static/css/terminal.css")
        self.assertEqual(css_res.status_code, 200)
        css = css_res.text
        for rule in (
            "100dvh",
            "@media (max-width: 1024px)",
            "@media (max-width: 768px)",
            "@media (max-width: 480px)",
            ".drawer-open",
            "safe-area-inset-bottom",
            "font-size: 16px",
        ):
            self.assertIn(rule, css)

    def test_api_requires_authentication(self):
        """Garante que endpoints /api/* rejeitam acesso não autenticado com 401."""
        res = self.client.get("/api/status")
        self.assertEqual(res.status_code, 401)

        res_mcp = self.client.get("/api/mcp/servers")
        self.assertEqual(res_mcp.status_code, 401)

    def test_auth_login_cookie_flow(self):
        """Valida login via /api/auth/login com cookie HttpOnly e logout."""
        bad = self.client.post("/api/auth/login", json={"secret": "senha-errada"})
        self.assertEqual(bad.status_code, 401)

        with TestClient(app) as session_client:
            ok = session_client.post("/api/auth/login", json={"secret": "test-secret-token-123"})
            self.assertEqual(ok.status_code, 200)
            self.assertTrue(ok.json().get("success"))

            st = session_client.get("/api/auth/status")
            self.assertTrue(st.json().get("authenticated"))

            tools_res = session_client.get("/api/tools")
            self.assertEqual(tools_res.status_code, 200)

            out = session_client.post("/api/auth/logout")
            self.assertEqual(out.status_code, 200)

            st_after = session_client.get("/api/auth/status")
            self.assertFalse(st_after.json().get("authenticated"))

    @mock.patch("meu_agente_cli.llm.test_provider_connection", return_value=False)
    @mock.patch("meu_agente_cli.db.get_chat_history", return_value=[])
    @mock.patch("meu_agente_cli.db.get_setting", return_value="test-model")
    @mock.patch("meu_agente_cli.db.get_agent", return_value={"name": "Geral", "icon": "🤖"})
    @mock.patch("meu_agente_cli.db.get_active_agent_slug", return_value="geral")
    def test_api_status_reflects_llm_disconnected(self, *_mocks):
        """Verifica se /api/status respeita o retorno booleano False do teste de conexão LLM."""
        res = self.client.get("/api/status", headers=self.auth_headers)
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["gateway_status"], "Running")
        self.assertFalse(data["llm_connected"])

    def test_api_tools(self):
        """Verifica se a rota /api/tools retorna o catálogo de ferramentas nativas."""
        with mock.patch("meu_agente_cli.db.list_mcp_servers", return_value=[]):
            res = self.client.get("/api/tools", headers=self.auth_headers)
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertIn("native_tools", data)
        self.assertTrue(len(data["native_tools"]) > 0)

    @mock.patch("meu_agente_cli.agent.process_agent_turn_silent", return_value="Resposta do teste unitário")
    def test_api_chat(self, mock_turn):
        """Verifica o envio de mensagem para o chat."""
        res = self.client.post("/api/chat", json={"message": "Olá agente"}, headers=self.auth_headers)
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertTrue(data.get("success"))
        self.assertEqual(data.get("response"), "Resposta do teste unitário")

    def test_api_chat_empty_message(self):
        """Verifica validação de mensagem vazia."""
        res = self.client.post("/api/chat", json={"message": "   "}, headers=self.auth_headers)
        self.assertEqual(res.status_code, 400)

    @mock.patch("meu_agente_cli.db.list_all_user_notes", return_value=[(1, "Nota de teste", "2026-10-19")])
    def test_api_notes_list(self, mock_notes):
        """Verifica se /api/notes lista anotações."""
        res = self.client.get("/api/notes", headers=self.auth_headers)
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertIn("notes", data)
        self.assertEqual(len(data["notes"]), 1)
        self.assertEqual(data["notes"][0]["content"], "Nota de teste")

    @mock.patch(
        "meu_agente_cli.db.list_mcp_servers",
        return_value=[
            {
                "id": 1,
                "name": "crm",
                "url": "https://crm.example.com/sse",
                "api_key": "super-secret-api-key",
                "transport": "sse",
                "is_active": True,
            }
        ],
    )
    def test_api_mcp_servers_masks_api_key(self, _mock_list):
        """Garante que GET /api/mcp/servers nunca expõe api_key em texto puro."""
        res = self.client.get("/api/mcp/servers", headers=self.auth_headers)
        self.assertEqual(res.status_code, 200)
        servers = res.json()["servers"]
        self.assertEqual(len(servers), 1)
        self.assertNotIn("api_key", servers[0])
        self.assertTrue(servers[0]["has_api_key"])

    def test_api_mcp_test_blocks_ssrf_and_bad_schemes(self):
        """Garante proteção anti-SSRF (metadata cloud e esquemas não HTTP/HTTPS)."""
        r1 = self.client.post(
            "/api/mcp/test",
            json={"url": "http://169.254.169.254/latest/meta-data/"},
            headers=self.auth_headers,
        )
        self.assertEqual(r1.status_code, 400)

        r2 = self.client.post(
            "/api/mcp/test",
            json={"url": "file:///etc/passwd"},
            headers=self.auth_headers,
        )
        self.assertEqual(r2.status_code, 400)

    @mock.patch("meu_agente_cli.mcp_client.test_mcp_connection", return_value=(True, "OK", [{"name": "ping"}]))
    @mock.patch(
        "meu_agente_cli.db.get_mcp_server",
        return_value={
            "name": "crm",
            "url": "https://crm.example.com/sse",
            "api_key": "stored-secret",
            "transport": "sse",
            "headers": {},
        },
    )
    def test_api_mcp_test_saved_server_uses_stored_key(self, _mock_get, mock_test):
        """Garante que /api/mcp/servers/{name}/test utiliza a api_key armazenada no backend."""
        res = self.client.post("/api/mcp/servers/crm/test", headers=self.auth_headers)
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.json()["success"])
        mock_test.assert_called_once_with("https://crm.example.com/sse", "stored-secret", "sse", {})


if __name__ == "__main__":
    unittest.main()
