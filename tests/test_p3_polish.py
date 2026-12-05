import os
import re
import sys
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from meu_agente_cli import config, google_auth
from meu_agente_cli.web.server import app

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class TestP3DXAndPolish(unittest.TestCase):
    def test_google_auth_resolves_cross_platform_paths(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GOOGLE_DATA_DIR", None)
            data_dir = google_auth.resolve_google_data_dir()
            self.assertEqual(data_dir, (config.CONFIG_DIR / "google").resolve())

        with mock.patch.dict(os.environ, {"GOOGLE_DATA_DIR": str(PROJECT_ROOT / "tmp_google")}):
            self.assertEqual(google_auth.resolve_google_data_dir(), (PROJECT_ROOT / "tmp_google").resolve())

        custom_cred = PROJECT_ROOT / "custom_creds.json"
        with mock.patch.dict(os.environ, {"GOOGLE_CREDENTIALS_FILE": str(custom_cred)}):
            self.assertEqual(google_auth.resolve_credentials_file(), custom_cred.resolve())

    def test_api_config_requires_auth_and_exposes_no_secrets(self):
        with mock.patch.dict(os.environ, {"WEB_AUTH_TOKEN": "p3-token", "WEB_DISABLE_AUTH": "false"}):
            client = TestClient(app)
            unauth = client.get("/api/config")
            self.assertEqual(unauth.status_code, 401)

            with mock.patch("meu_agente_cli.db.get_setting", return_value="lm_studio"), \
                 mock.patch("meu_agente_cli.db.get_backup_llm_config", return_value={"enabled": True, "provider": "cloudflare", "model": "@cf/qwen", "api_key": "SUPERSECRET"}), \
                 mock.patch("meu_agente_cli.db.get_chat_history_limit", return_value=8), \
                 mock.patch("meu_agente_cli.db.get_active_agent_slug", return_value="geral"), \
                 mock.patch("meu_agente_cli.db.list_mcp_servers", return_value=[{"name": "crm"}]), \
                 mock.patch("meu_agente_cli.config.get_telegram_bot_token", return_value="123:SECRET_TG"), \
                 mock.patch("meu_agente_cli.config.get_telegram_authorized_user_ids", return_value=[111, 222]):
                res = client.get("/api/config", headers={"Authorization": "Bearer p3-token"})

            self.assertEqual(res.status_code, 200)
            body = res.text
            self.assertNotIn("SUPERSECRET", body)
            self.assertNotIn("SECRET_TG", body)
            data = res.json()
            self.assertEqual(data["active_mcp_servers"], 1)
            self.assertTrue(data["channels"]["telegram"]["configured"])
            self.assertEqual(data["channels"]["telegram"]["authorized_users"], 2)

    def test_all_sidebar_nav_views_exist_in_index_html(self):
        index_html = (PROJECT_ROOT / "src" / "meu_agente_cli" / "web" / "templates" / "index.html").read_text(encoding="utf-8")
        nav_views = set(re.findall(r'data-view="([^"]+)"', index_html))
        panel_ids = set(re.findall(r'<section\s+id="view-([^"]+)"', index_html))
        self.assertTrue(len(nav_views) >= 10)
        self.assertEqual(nav_views - panel_ids, set(), f"Views faltando no HTML: {nav_views - panel_ids}")

    def test_pyproject_dependencies_cleaned(self):
        with open(PROJECT_ROOT / "pyproject.toml", "rb") as f:
            data = tomllib.load(f)

        deps = [d.lower() for d in data["project"]["dependencies"]]
        self.assertFalse(any(d.startswith("pypdf2") for d in deps))
        self.assertFalse(any(d.startswith("dotenv") for d in deps))
        self.assertFalse(any(d.startswith("gradio") for d in deps))
        self.assertTrue(any(d.startswith("python-dotenv") for d in deps))
        self.assertTrue(any(d.startswith("pypdf") for d in deps))

        dev_deps = [d.lower() for d in data["dependency-groups"]["dev"]]
        self.assertFalse(any(d.startswith("torch") for d in dev_deps))
        self.assertTrue(any(d.startswith("pytest") for d in dev_deps))
        self.assertTrue(any(d.startswith("ruff") for d in dev_deps))

        ml_deps = [d.lower() for d in data["dependency-groups"]["ml"]]
        self.assertTrue(any(d.startswith("torch") for d in ml_deps))

    def test_gradio_app_imports_without_eager_gradio(self):
        with mock.patch.dict(sys.modules, {"gradio": None, "pandas": None}):
            sys.modules.pop("meu_agente_cli.gradio_app", None)
            import meu_agente_cli.gradio_app as gmod
            self.assertTrue(hasattr(gmod, "build_app"))


if __name__ == "__main__":
    unittest.main()
