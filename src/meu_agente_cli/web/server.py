"""
Servidor Web Ultraleve (FastAPI) para o Meu Agente CLI.
Substitui o Gradio fornecendo uma interface terminal fluida, inspirada no BROMA Agent.
"""

import os
import sys
import json
import hmac
import time
import base64
import hashlib
import secrets
import asyncio
import logging
import ipaddress
from contextlib import asynccontextmanager
from pathlib import Path
from datetime import datetime
from typing import Optional, List, Dict, Any
from urllib.parse import urlparse

from fastapi import FastAPI, Request, Response, HTTPException, Query, Depends
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import meu_agente_cli.db as db
import meu_agente_cli.agent as agent
import meu_agente_cli.llm as llm
import meu_agente_cli.tools as tools
import meu_agente_cli.security as security
import meu_agente_cli.config as app_config
import meu_agente_cli.logger as agent_logger
from meu_agente_cli.config import CONFIG_DIR

logger = logging.getLogger(__name__)

# Diretórios base
BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
TEMPLATES_DIR = BASE_DIR / "templates"

# Segredo efêmero por processo para assinar cookies de sessão (ou derivado de WEB_AUTH_TOKEN)
_PROCESS_SESSION_SECRET = secrets.token_hex(32)
_SESSION_COOKIE_NAME = "broma_session"
_SESSION_TTL_SECONDS = 60 * 60 * 12  # 12 horas

# IPs/hosts bloqueados para mitigar SSRF (metadados de nuvem)
_BLOCKED_SSRF_HOSTS = {
    "169.254.169.254",
    "169.254.170.2",
    "metadata.google.internal",
    "metadata",
    "metadata.goog",
    "fd00:ec2::254",
}

def _get_session_secret() -> bytes:
    token = os.environ.get("WEB_AUTH_TOKEN", "").strip()
    base = token if token else _PROCESS_SESSION_SECRET
    return hashlib.sha256(f"broma-session:{base}".encode("utf-8")).digest()

def _create_session_cookie_value(subject: str = "admin") -> str:
    exp = int(time.time()) + _SESSION_TTL_SECONDS
    payload = f"{subject}:{exp}"
    sig = hmac.new(_get_session_secret(), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}:{sig}"

def _verify_session_cookie(cookie_val: Optional[str]) -> bool:
    if not cookie_val:
        return False
    parts = cookie_val.split(":")
    if len(parts) != 3:
        return False
    subject, exp_str, sig = parts
    try:
        exp = int(exp_str)
    except ValueError:
        return False
    if exp < int(time.time()):
        return False
    payload = f"{subject}:{exp_str}"
    expected_sig = hmac.new(_get_session_secret(), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, expected_sig)

def _is_auth_disabled() -> bool:
    return os.environ.get("WEB_DISABLE_AUTH", "").strip().lower() in ("1", "true", "yes")

def _verify_secret_value(candidate: str) -> bool:
    """Valida um token/senha contra WEB_AUTH_TOKEN, SECURITY_PASSWORD (env) ou senha do banco."""
    if not candidate:
        return False
    env_token = os.environ.get("WEB_AUTH_TOKEN", "").strip()
    if env_token and hmac.compare_digest(candidate, env_token):
        return True
    env_sec_pwd = os.environ.get("SECURITY_PASSWORD", "").strip()
    if env_sec_pwd and hmac.compare_digest(candidate, env_sec_pwd):
        return True
    try:
        if security.verify_password(candidate):
            return True
    except Exception:
        pass
    return False

def require_auth(request: Request) -> str:
    """Dependência de autenticação para todas as rotas /api/* protegidas."""
    if _is_auth_disabled():
        return "local-unauthenticated"

    # 1. Cookie de sessão assinado (HttpOnly)
    if _verify_session_cookie(request.cookies.get(_SESSION_COOKIE_NAME)):
        return "session"

    # 2. Header X-API-Key
    api_key_hdr = request.headers.get("x-api-key", "").strip()
    if api_key_hdr and _verify_secret_value(api_key_hdr):
        return "api-key"

    # 3. Header Authorization (Bearer ou Basic)
    auth_hdr = request.headers.get("authorization", "").strip()
    if auth_hdr.lower().startswith("bearer "):
        token = auth_hdr[7:].strip()
        if _verify_secret_value(token):
            return "bearer"
    elif auth_hdr.lower().startswith("basic "):
        try:
            decoded = base64.b64decode(auth_hdr[6:].strip()).decode("utf-8", errors="ignore")
            _, _, pwd = decoded.partition(":")
            if _verify_secret_value(pwd):
                return "basic"
        except Exception:
            pass

    raise HTTPException(
        status_code=401,
        detail="Autenticação necessária. Faça login ou informe Authorization: Bearer <WEB_AUTH_TOKEN>.",
        headers={"WWW-Authenticate": "Bearer"},
    )

def _validate_http_url(
    url: str,
    *,
    label: str = "URL",
    allowed_hosts_env_var: Optional[str] = None,
) -> str:
    """Valida URL HTTP/HTTPS contra esquemas inválidos, credenciais embutidas e SSRF."""
    clean = (url or "").strip()
    if not clean or any(c in clean for c in ("\r", "\n", "\x00")):
        raise HTTPException(status_code=400, detail=f"{label} inválida.")

    parsed = urlparse(clean)
    if parsed.scheme not in ("http", "https"):
        raise HTTPException(status_code=400, detail=f"{label} deve utilizar esquema http:// ou https://.")
    if not parsed.hostname:
        raise HTTPException(status_code=400, detail=f"{label} sem hostname válido.")
    if parsed.username or parsed.password:
        raise HTTPException(status_code=400, detail=f"{label} não deve conter credenciais embutidas na URL.")

    host_lower = parsed.hostname.lower().strip("[]")
    if host_lower in _BLOCKED_SSRF_HOSTS:
        raise HTTPException(status_code=400, detail="Host de destino bloqueado por política anti-SSRF.")

    try:
        ip_obj = ipaddress.ip_address(host_lower)
        if ip_obj.is_link_local or ip_obj.is_multicast or ip_obj.is_unspecified:
            raise HTTPException(status_code=400, detail="Endereço IP de destino bloqueado por política anti-SSRF.")
    except ValueError:
        pass

    if allowed_hosts_env_var:
        allowed_hosts_env = os.environ.get(allowed_hosts_env_var, "").strip()
        if allowed_hosts_env:
            allowed_set = {h.strip().lower() for h in allowed_hosts_env.split(",") if h.strip()}
            if host_lower not in allowed_set:
                raise HTTPException(
                    status_code=403,
                    detail=f"Host '{host_lower}' não está na lista {allowed_hosts_env_var}.",
                )

    return clean

def validate_mcp_url(url: str) -> str:
    """Valida URL de endpoint MCP para evitar esquemas inválidos e SSRF em metadados de nuvem."""
    return _validate_http_url(url, label="URL MCP", allowed_hosts_env_var="MCP_ALLOWED_HOSTS")

def _sanitize_mcp_server_for_api(server: Dict[str, Any]) -> Dict[str, Any]:
    """Remove segredos (api_key) antes de expor metadados de servidor MCP na API HTTP."""
    safe = dict(server)
    raw_key = safe.pop("api_key", None)
    safe["has_api_key"] = bool(raw_key and str(raw_key).strip())
    return safe

def _validate_optional_llm_base_url(provider: str, base_url: Optional[str]) -> str:
    """Valida base_url opcional de LLMs (exceto cloudflare onde base_url guarda Account ID)."""
    clean = (base_url or "").strip()
    if not clean:
        return ""
    if (provider or "").strip().lower() == "cloudflare":
        if any(c in clean for c in ("\r", "\n", "\x00", " ", "/")):
            raise HTTPException(status_code=400, detail="Account ID do Cloudflare inválido.")
        return clean
    return _validate_http_url(clean, label="Base URL do LLM", allowed_hosts_env_var="LLM_ALLOWED_HOSTS")

def _sanitize_llm_config_for_api(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Remove api_key em texto puro e formata datas antes de expor configuração LLM na API."""
    safe = dict(cfg)
    raw_key = safe.pop("api_key", None)
    safe["has_api_key"] = bool(raw_key and str(raw_key).strip())
    for dt_col in ("created_at", "updated_at"):
        val = safe.get(dt_col)
        if hasattr(val, "strftime"):
            safe[dt_col] = val.strftime("%d/%m/%Y %H:%M")
    return safe

@asynccontextmanager
async def lifespan(app_instance: FastAPI):
    """Inicializa banco de dados e logs no ciclo de vida da aplicação."""
    try:
        agent_logger.setup_logging()
        db.init_database()
        if _is_auth_disabled():
            logger.warning("⚠️ WEB_DISABLE_AUTH está ativado! A API web está rodando SEM autenticação.")
        logger.info("Servidor Web BROMA Agent Terminal iniciado com sucesso.")
    except Exception as e:
        logger.error(f"Falha na inicialização do servidor web: {e}")
    yield

app = FastAPI(
    title="BROMA Agent - Terminal Web",
    description="Interface terminal inspirada no BROMA Agent",
    version="2.1.0",
    lifespan=lifespan,
)

# Monta arquivos estáticos
STATIC_DIR.mkdir(parents=True, exist_ok=True)
(STATIC_DIR / "css").mkdir(parents=True, exist_ok=True)
(STATIC_DIR / "js").mkdir(parents=True, exist_ok=True)
TEMPLATES_DIR.mkdir(parents=True, exist_ok=True)

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

@app.middleware("http")
async def add_no_cache_headers(request: Request, call_next):
    """Evita cache agressivo do navegador para HTML e assets estáticos do Terminal Web."""
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache, must-revalidate"
    return response

# =====================================================================
# MODELOS DE DADOS (PYDANTIC)
# =====================================================================

class LoginRequest(BaseModel):
    secret: str

class ChatRequest(BaseModel):
    message: str
    session_id: Optional[str] = "default"

class NoteCreateRequest(BaseModel):
    content: str

class MCPServerRequest(BaseModel):
    name: str
    url: str
    api_key: Optional[str] = None
    transport: Optional[str] = "sse"

class MCPTestRequest(BaseModel):
    url: str
    api_key: Optional[str] = None
    transport: Optional[str] = "sse"

class CronJobRequest(BaseModel):
    name: str
    cron_expression: str
    task_prompt: str

class AgentActivateRequest(BaseModel):
    slug: str

class LLMConfigCreateRequest(BaseModel):
    name: str
    provider: str
    model: str
    api_key: Optional[str] = ""
    base_url: Optional[str] = ""
    is_active: bool = True
    is_primary: bool = False
    is_backup: bool = False

class LLMConfigUpdateRequest(BaseModel):
    name: Optional[str] = None
    provider: Optional[str] = None
    model: Optional[str] = None
    api_key: Optional[str] = None
    base_url: Optional[str] = None
    is_active: Optional[bool] = None
    is_primary: Optional[bool] = None
    is_backup: Optional[bool] = None

class LLMBackupToggleRequest(BaseModel):
    enabled: Optional[bool] = None

# =====================================================================
# APIS DE AUTENTICAÇÃO
# =====================================================================

@app.get("/api/auth/status")
async def auth_status(request: Request):
    """Retorna se a sessão atual está autenticada."""
    if _is_auth_disabled():
        return {"authenticated": True, "auth_required": False}
    try:
        require_auth(request)
        return {"authenticated": True, "auth_required": True}
    except HTTPException:
        return {"authenticated": False, "auth_required": True}

@app.post("/api/auth/login")
async def auth_login(req: LoginRequest, response: Response):
    """Autentica via WEB_AUTH_TOKEN ou Senha de Segurança e emite cookie HttpOnly."""
    if _is_auth_disabled():
        return {"success": True, "message": "Autenticação desabilitada neste ambiente."}
    if not _verify_secret_value((req.secret or "").strip()):
        raise HTTPException(status_code=401, detail="Token ou senha de segurança inválidos.")
    cookie_val = _create_session_cookie_value("admin")
    response.set_cookie(
        key=_SESSION_COOKIE_NAME,
        value=cookie_val,
        max_age=_SESSION_TTL_SECONDS,
        httponly=True,
        samesite="lax",
    )
    return {"success": True, "message": "Autenticado com sucesso."}

@app.post("/api/auth/logout")
async def auth_logout(response: Response):
    """Encerra a sessão web removendo o cookie de autenticação."""
    response.delete_cookie(key=_SESSION_COOKIE_NAME, samesite="lax")
    return {"success": True, "message": "Sessão encerrada."}

# =====================================================================
# ROTAS DE PÁGINA (HTML)
# =====================================================================

@app.get("/", response_class=HTMLResponse)
async def serve_index():
    """Serve a página principal com a interface estilo BROMA Agent."""
    index_file = TEMPLATES_DIR / "index.html"
    if not index_file.exists():
        return HTMLResponse(
            "<h1>Template index.html não encontrado</h1><p>Aguardando criação dos arquivos de template.</p>",
            status_code=500
        )
    return HTMLResponse(content=index_file.read_text(encoding="utf-8"))

# =====================================================================
# APIS DE STATUS & METADADOS
# =====================================================================

@app.get("/api/status")
async def get_system_status(_auth: str = Depends(require_auth)):
    """Retorna o status geral do agente, modelo ativo e contadores."""
    try:
        active_slug = db.get_active_agent_slug()
        active_agent = db.get_agent(active_slug) if active_slug else None
        active_provider = db.get_setting("llm_provider", "lm_studio")
        active_model = db.get_setting("active_model", "google/gemma-4-31b-qat")
        backup_cfg = db.get_backup_llm_config()
        history_limit = db.get_chat_history_limit()
        history = db.get_chat_history(limit=100)
        
        # Teste rápido de conectividade do LLM fora do event loop (respeitando retorno booleano)
        try:
            llm_connected = bool(await asyncio.to_thread(llm.test_provider_connection, "primary"))
        except Exception:
            llm_connected = False
            
        try:
            today_usage = db.get_llm_token_usage_summary("today").get("totals", {})
        except Exception:
            today_usage = {"requests": 0, "input_tokens": 0, "output_tokens": 0, "total_tokens": 0}

        return {
            "gateway_status": "Running",
            "active_agent": {
                "slug": active_slug or "geral",
                "name": active_agent.get("name", "Geral") if active_agent else "Geral",
                "icon": active_agent.get("icon", "🤖") if active_agent else "🤖"
            },
            "llm_provider": active_provider,
            "active_model": active_model,
            "llm_connected": llm_connected,
            "backup_llm": {
                "enabled": bool(backup_cfg.get("enabled")),
                "provider": backup_cfg.get("provider") or "",
                "model": backup_cfg.get("model") or "",
            },
            "today_tokens": today_usage,
            "safe_mode": security.is_safe_mode(),
            "history_limit": history_limit,
            "telegram_configured": bool(app_config.get_telegram_bot_token()),
            "auth_required": not _is_auth_disabled(),
            "total_messages": len(history),
            "workspace": "/app",
            "version": "v2.2.0"
        }
    except Exception as e:
        logger.exception("Erro ao obter status do sistema")
        return {
            "gateway_status": "Degraded",
            "error": str(e),
            "active_model": "Unknown",
            "llm_connected": False,
            "version": "v2.1.0"
        }

@app.get("/api/config")
async def get_runtime_config(_auth: str = Depends(require_auth)):
    """Retorna um resumo seguro (sem segredos) das configurações de runtime e canais."""
    try:
        backup_cfg = db.get_backup_llm_config()
        active_servers = db.list_mcp_servers(only_active=True)
        return {
            "llm_provider": db.get_setting("llm_provider", "lm_studio"),
            "active_model": db.get_setting("active_model", "google/gemma-4-31b-qat"),
            "backup_llm": {
                "enabled": bool(backup_cfg.get("enabled")),
                "provider": backup_cfg.get("provider") or "Nenhum",
                "model": backup_cfg.get("model") or "Nenhum",
            },
            "safe_mode": security.is_safe_mode(),
            "history_limit": db.get_chat_history_limit(),
            "active_agent": db.get_active_agent_slug(),
            "active_mcp_servers": len(active_servers),
            "auth_required": not _is_auth_disabled(),
            "channels": {
                "web": {"active": True, "streaming": "SSE (real-time tokens)"},
                "telegram": {
                    "configured": bool(app_config.get_telegram_bot_token()),
                    "authorized_users": len(app_config.get_telegram_authorized_user_ids()),
                },
                "cli": {"active": True, "safe_mode": security.is_safe_mode()},
            },
        }
    except Exception as e:
        logger.exception("Erro ao obter configurações de runtime")
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/tools")
async def get_available_tools(_auth: str = Depends(require_auth)):
    """Lista as ferramentas nativas e MCP disponíveis."""
    native_tools = [
        {"name": "weather", "desc": "Previsão do tempo atual e clima"},
        {"name": "finance", "desc": "Cotações do mercado financeiro e ações"},
        {"name": "news", "desc": "Notícias RSS em tempo real"},
        {"name": "notes", "desc": "Memória e notas persistentes no PostgreSQL"},
        {"name": "calculator", "desc": "Cálculos matemáticos e expressões em lote"},
        {"name": "pdf_reader", "desc": "Extração e leitura de documentos PDF"},
        {"name": "tts_audio", "desc": "Síntese de voz com Edge-TTS"},
        {"name": "mcp_client", "desc": "Model Context Protocol (conexões externas)"},
        {"name": "bash_cli", "desc": "Execução segura de comandos no console"}
    ]
    
    mcp_tools_list = []
    try:
        mcp_servers = db.list_mcp_servers(only_active=True)
        for s in mcp_servers:
            mcp_tools_list.append({
                "server": s.get("name"),
                "url": s.get("url"),
                "transport": s.get("transport", "sse")
            })
    except Exception as e:
        logger.warning(f"Erro ao listar ferramentas MCP: {e}")
        
    return {
        "native_tools": native_tools,
        "mcp_tools": mcp_tools_list,
        "total": len(native_tools) + len(mcp_tools_list)
    }

# =====================================================================
# APIS DE CHAT & SESSÕES
# =====================================================================

@app.get("/api/chat/history")
async def get_chat_history(_auth: str = Depends(require_auth)):
    """Retorna o histórico de mensagens recente."""
    try:
        limit = db.get_chat_history_limit() or 40
        rows = db.get_chat_history(limit=limit)
        messages = []
        for sender, content in rows:
            messages.append({
                "role": sender,
                "content": content
            })
        return {"messages": messages}
    except Exception as e:
        logger.exception("Erro ao buscar histórico de chat")
        return {"messages": [], "error": str(e)}

@app.post("/api/chat")
async def send_chat_message(req: ChatRequest, _auth: str = Depends(require_auth)):
    """Envia uma mensagem ao agente e retorna a resposta de forma assíncrona."""
    if not req.message or not req.message.strip():
        raise HTTPException(status_code=400, detail="A mensagem não pode ser vazia.")
    
    msg = req.message.strip()
    try:
        # Executa em thread pool para não bloquear o event loop do FastAPI
        response = await asyncio.to_thread(agent.process_agent_turn_silent, msg, True, True, "web")
        return {
            "success": True,
            "response": response,
            "session_id": req.session_id or "default"
        }
    except Exception as e:
        logger.exception("Erro no processamento da mensagem do agente")
        return {
            "success": False,
            "response": f"⚠️ Erro ao processar mensagem: {str(e)}",
            "session_id": req.session_id or "default"
        }

@app.post("/api/chat/stream")
async def send_chat_message_stream(req: ChatRequest, _auth: str = Depends(require_auth)):
    """
    Streaming real de resposta via Server-Sent Events (SSE).
    Encaminha eventos incrementais do AgentRunner (status, tool_start, tool_end, token, failover, response, done).
    """
    if not req.message or not req.message.strip():
        raise HTTPException(status_code=400, detail="A mensagem não pode ser vazia.")

    msg = req.message.strip()

    async def event_generator():
        loop = asyncio.get_running_loop()
        event_queue: asyncio.Queue = asyncio.Queue()
        sentinel = object()

        def _worker():
            try:
                for evt in agent.process_agent_turn_events(msg):
                    loop.call_soon_threadsafe(event_queue.put_nowait, evt)
            except Exception as e:
                logger.exception("Erro no streaming do agente")
                loop.call_soon_threadsafe(
                    event_queue.put_nowait,
                    {"type": "error", "content": f"⚠️ Erro durante o processamento: {str(e)}"},
                )
                loop.call_soon_threadsafe(event_queue.put_nowait, {"type": "done"})
            finally:
                loop.call_soon_threadsafe(event_queue.put_nowait, sentinel)

        worker_task = asyncio.create_task(asyncio.to_thread(_worker))
        try:
            while True:
                item = await event_queue.get()
                if item is sentinel:
                    break
                yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"
        finally:
            await worker_task

    return StreamingResponse(event_generator(), media_type="text/event-stream")

@app.post("/api/chat/clear")
async def clear_chat(_auth: str = Depends(require_auth)):
    """Limpa o histórico de chat atual."""
    try:
        success = db.clear_chat_history()
        return {"success": success, "message": "Histórico de conversa limpo."}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/sessions")
async def list_sessions(_auth: str = Depends(require_auth)):
    """Retorna lista de sessões recentes com contadores."""
    try:
        history = db.get_chat_history(limit=50)
        # Gera entrada para a sessão atual ativa
        active_session = {
            "id": "default",
            "name": "Sessão Atual (Ativa)",
            "message_count": len(history),
            "updated_at": "Agora",
            "is_active": True
        }
        return {"sessions": [active_session]}
    except Exception as e:
        logger.error(f"Erro ao listar sessões: {e}")
        return {"sessions": []}

# =====================================================================
# APIS DE MEMÓRIA & NOTAS
# =====================================================================

@app.get("/api/notes")
async def get_notes(q: Optional[str] = Query(None), _auth: str = Depends(require_auth)):
    """Busca ou lista todas as anotações persistentes."""
    try:
        if q and q.strip():
            notes = db.search_user_notes(q.strip())
        else:
            notes = db.list_all_user_notes()
            
        data = []
        for nid, content, created_at in notes:
            data.append({
                "id": nid,
                "created_at": created_at.strftime("%d/%m/%Y %H:%M") if hasattr(created_at, "strftime") else str(created_at),
                "content": content
            })
        return {"notes": data}
    except Exception as e:
        logger.error(f"Erro ao obter notas: {e}")
        return {"notes": [], "error": str(e)}

@app.post("/api/notes")
async def create_note(req: NoteCreateRequest, _auth: str = Depends(require_auth)):
    """Cria uma nova anotação persistente."""
    if not req.content or not req.content.strip():
        raise HTTPException(status_code=400, detail="Conteúdo da nota não pode ser vazio.")
    try:
        success = db.add_user_note(req.content.strip())
        return {"success": success, "message": "Nota salva na memória do agente."}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.delete("/api/notes/{note_id}")
async def delete_note(note_id: int, _auth: str = Depends(require_auth)):
    """Exclui uma anotação pelo ID."""
    try:
        success = db.delete_user_note(note_id)
        if not success:
            raise HTTPException(status_code=404, detail="Nota não encontrada.")
        return {"success": True, "message": f"Nota #{note_id} removida com sucesso."}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# =====================================================================
# =====================================================================
# APIS DE SERVIDORES MCP
# =====================================================================

@app.get("/api/mcp/servers")
async def get_mcp_servers(_auth: str = Depends(require_auth)):
    """Lista todos os servidores MCP configurados (sem expor chaves de API)."""
    try:
        servers = db.list_mcp_servers()
        sanitized = [_sanitize_mcp_server_for_api(s) for s in servers]
        return {"servers": sanitized}
    except Exception as e:
        logger.error(f"Erro ao listar servidores MCP: {e}")
        return {"servers": [], "error": str(e)}

@app.post("/api/mcp/servers")
async def save_mcp_server(req: MCPServerRequest, _auth: str = Depends(require_auth)):
    """Cadastra ou atualiza um servidor MCP."""
    name_clean = (req.name or "").strip()
    url_clean = validate_mcp_url(req.url)
    if not name_clean:
        raise HTTPException(status_code=400, detail="O nome do servidor MCP é obrigatório.")

    try:
        api_key_clean = req.api_key.strip() if req.api_key and req.api_key.strip() else None
        transport_clean = (req.transport or "sse").strip().lower()

        success = db.save_mcp_server(
            name=name_clean,
            url=url_clean,
            api_key=api_key_clean,
            transport=transport_clean
        )
        if not success:
            raise HTTPException(status_code=400, detail=f"Falha ao persistir servidor MCP '{name_clean}' no banco de dados.")

        # Teste rápido não-bloqueante de conectividade
        test_info = ""
        tools_count = 0
        try:
            from meu_agente_cli import mcp_client
            ok, test_msg, discovered_tools = await asyncio.to_thread(
                mcp_client.test_mcp_connection,
                url_clean,
                api_key_clean,
                transport_clean,
            )
            if ok:
                tools_count = len(discovered_tools)
                test_info = f" Conexão estabelecida ({tools_count} ferramentas encontradas)."
            else:
                test_info = f" (Aviso de conexão: {test_msg})"
        except Exception as _test_err:
            test_info = f" (Aviso ao testar: {_test_err})"

        return {
            "success": True,
            "message": f"Servidor MCP '{name_clean}' salvo com sucesso!{test_info}",
            "tools_count": tools_count
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Erro ao salvar servidor MCP: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/mcp/servers/{name}/test")
async def test_saved_mcp_server(name: str, _auth: str = Depends(require_auth)):
    """Testa um servidor MCP salvo usando sua URL e api_key armazenadas no banco."""
    server_data = db.get_mcp_server(name)
    if not server_data:
        raise HTTPException(status_code=404, detail=f"Servidor MCP '{name}' não encontrado.")

    url_clean = validate_mcp_url(server_data["url"])
    try:
        from meu_agente_cli import mcp_client
        ok, msg, server_tools = await asyncio.to_thread(
            mcp_client.test_mcp_connection,
            url_clean,
            server_data.get("api_key"),
            server_data.get("transport", "sse"),
            server_data.get("headers"),
        )
        return {
            "success": ok,
            "message": msg,
            "tools": server_tools,
            "count": len(server_tools) if server_tools else 0
        }
    except Exception as e:
        logger.error(f"Erro ao testar servidor MCP '{name}': {e}")
        return {"success": False, "message": str(e), "tools": [], "count": 0}

@app.post("/api/mcp/test")
async def test_mcp_endpoint(req: MCPTestRequest, _auth: str = Depends(require_auth)):
    """Testa a conectividade com um servidor MCP e lista suas ferramentas."""
    url_clean = validate_mcp_url(req.url)

    try:
        from meu_agente_cli import mcp_client
        api_key_clean = req.api_key.strip() if req.api_key and req.api_key.strip() else None
        transport_clean = (req.transport or "sse").strip().lower()

        ok, msg, server_tools = await asyncio.to_thread(
            mcp_client.test_mcp_connection,
            url_clean,
            api_key_clean,
            transport_clean,
        )
        return {
            "success": ok,
            "message": msg,
            "tools": server_tools,
            "count": len(server_tools) if server_tools else 0
        }
    except Exception as e:
        logger.error(f"Erro ao testar endpoint MCP: {e}")
        return {"success": False, "message": str(e), "tools": [], "count": 0}

@app.patch("/api/mcp/servers/{name}/toggle")
async def toggle_mcp_server(name: str, _auth: str = Depends(require_auth)):
    """Ativa ou desativa um servidor MCP."""
    try:
        updated = db.toggle_mcp_server(name)
        if not updated:
            raise HTTPException(status_code=404, detail=f"Servidor MCP '{name}' não encontrado.")
        server = db.get_mcp_server(name)
        is_active = server.get("is_active", True) if server else True
        status_label = "ativo" if is_active else "inativo"
        return {
            "success": True,
            "is_active": is_active,
            "message": f"Servidor MCP '{name}' agora está {status_label}."
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Erro ao alternar status do servidor MCP: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.delete("/api/mcp/servers/{name}")
async def delete_mcp_server(name: str, _auth: str = Depends(require_auth)):
    """Remove um servidor MCP cadastrado."""
    try:
        success = db.delete_mcp_server(name)
        return {"success": success, "message": f"Servidor MCP '{name}' removido com sucesso."}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/mcp/tools")
async def list_mcp_tools(server: Optional[str] = Query(None), _auth: str = Depends(require_auth)):
    """Lista as ferramentas descobertas de um servidor MCP ou de todos."""
    try:
        if server and server.strip():
            result = await asyncio.to_thread(tools.manage_mcp_tool, action="list_tools", name=server.strip())
        else:
            result = await asyncio.to_thread(tools.manage_mcp_tool, action="list_tools")
        return {"result": result}
    except Exception as e:
        return {"result": f"Erro ao consultar ferramentas MCP: {str(e)}"}

# =====================================================================
# APIS DE CRON JOBS
# =====================================================================

@app.get("/api/cron/jobs")
async def get_cron_jobs(_auth: str = Depends(require_auth)):
    """Lista as tarefas agendadas ativas."""
    try:
        jobs = db.get_active_cron_jobs()
        data = []
        for j in jobs:
            data.append({
                "id": j.get("id"),
                "name": j.get("name", ""),
                "cron": j.get("cron_expression", ""),
                "next_run": str(j.get("next_run", ""))[:19],
                "last_run": str(j.get("last_run", "Nunca"))[:19] if j.get("last_run") else "Nunca",
                "prompt": j.get("task_prompt", "")
            })
        return {"jobs": data}
    except Exception as e:
        logger.error(f"Erro ao listar cron jobs: {e}")
        return {"jobs": [], "error": str(e)}

@app.post("/api/cron/jobs")
async def create_cron_job(req: CronJobRequest, _auth: str = Depends(require_auth)):
    """Cadastra um novo agendamento cron."""
    try:
        success = db.add_cron_job(
            name=req.name.strip(),
            cron_expression=req.cron_expression.strip(),
            task_prompt=req.task_prompt.strip()
        )
        return {"success": success, "message": f"Cron job '{req.name}' agendado com sucesso."}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.delete("/api/cron/jobs/{job_id}")
async def delete_cron_job(job_id: int, _auth: str = Depends(require_auth)):
    """Exclui uma tarefa cron."""
    try:
        success = db.delete_cron_job(job_id)
        return {"success": success, "message": f"Cron job #{job_id} excluído."}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/cron/logs")
async def get_cron_job_logs(job_id: Optional[int] = Query(None), limit: int = Query(20, ge=1, le=200), _auth: str = Depends(require_auth)):
    """Retorna os logs de execução dos cron jobs a partir da tabela dedicada cron_job_logs."""
    try:
        logs = db.list_cron_job_logs(job_id=job_id, limit=limit)
        data = [
            {
                "id": l["id"],
                "job_id": l["job_id"],
                "job_name": l["job_name"],
                "status": l["status"],
                "output": l["output"],
                "executed_at": l["executed_at"].strftime("%d/%m/%Y %H:%M:%S")
                if hasattr(l["executed_at"], "strftime")
                else str(l["executed_at"]),
            }
            for l in logs
        ]
        return {"logs": data}
    except Exception as e:
        logger.error(f"Erro ao listar logs de cron jobs: {e}")
        return {"logs": [], "error": str(e)}

# =====================================================================
# APIS DE AGENTES ESPECIALISTAS (AGENT HUB)
# =====================================================================

@app.get("/api/agents")
async def get_agents(_auth: str = Depends(require_auth)):
    """Lista os agentes cadastrados no Agent Hub e identifica o ativo."""
    try:
        agents_list = db.list_agents()
        active_slug = db.get_active_agent_slug()
        return {
            "agents": agents_list,
            "active_slug": active_slug
        }
    except Exception as e:
        logger.error(f"Erro ao listar agentes: {e}")
        return {"agents": [], "active_slug": "geral", "error": str(e)}

@app.post("/api/agents/activate")
async def activate_agent(req: AgentActivateRequest, _auth: str = Depends(require_auth)):
    """Altera o agente especialista ativo."""
    try:
        success = db.set_active_agent_slug(req.slug.strip())
        if success:
            return {"success": True, "message": f"Agente '{req.slug}' ativado com sucesso!"}
        raise HTTPException(status_code=404, detail=f"Agente '{req.slug}' não encontrado.")
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# =====================================================================
# APIS DE GERENCIAMENTO DE LLMs & CONSUMO DE TOKENS
# =====================================================================

@app.get("/api/llms")
async def get_llm_configs_api(only_active: bool = Query(False), _auth: str = Depends(require_auth)):
    """Lista todas as configurações de LLM cadastradas (sem expor api_key) + consumo acumulado."""
    try:
        configs = db.list_llm_configs(only_active=only_active)
        usage_all = db.get_llm_token_usage_summary("all")
        usage_by_id = {
            row["llm_config_id"]: row
            for row in usage_all.get("by_llm", [])
            if row.get("llm_config_id") is not None
        }
        items = []
        for cfg in configs:
            safe = _sanitize_llm_config_for_api(cfg)
            u = usage_by_id.get(cfg["id"])
            safe["usage"] = {
                "requests": u["requests"] if u else 0,
                "input_tokens": u["input_tokens"] if u else 0,
                "output_tokens": u["output_tokens"] if u else 0,
                "total_tokens": u["total_tokens"] if u else 0,
            }
            items.append(safe)
        return {
            "llms": items,
            "active_count": sum(1 for c in items if c.get("is_active")),
            "total": len(items),
        }
    except Exception as e:
        logger.error(f"Erro ao listar configurações de LLM: {e}")
        return {"llms": [], "active_count": 0, "total": 0, "error": str(e)}

@app.post("/api/llms")
async def create_llm_config_api(req: LLMConfigCreateRequest, _auth: str = Depends(require_auth)):
    """Cadastra um novo modelo/provedor de LLM."""
    base_url_clean = _validate_optional_llm_base_url(req.provider, req.base_url)
    created, err = db.create_llm_config(
        name=req.name,
        provider=req.provider,
        model=req.model,
        api_key=req.api_key or "",
        base_url=base_url_clean,
        is_active=req.is_active,
        is_primary=req.is_primary,
        is_backup=req.is_backup,
    )
    if err:
        raise HTTPException(status_code=400, detail=err)
    return {
        "success": True,
        "message": f"LLM '{created['name']}' cadastrado com sucesso!",
        "llm": _sanitize_llm_config_for_api(created),
    }

@app.get("/api/llms/usage")
async def get_llm_usage_api(
    period: str = Query("all", pattern="^(today|7d|30d|all)$"),
    limit: int = Query(30, ge=1, le=200),
    llm_config_id: Optional[int] = Query(None),
    _auth: str = Depends(require_auth),
):
    """Retorna totais de tokens (entrada, saída e total) consolidados por LLM e histórico recente."""
    try:
        summary = db.get_llm_token_usage_summary(period=period)
        recent = db.list_recent_token_usage(limit=limit, llm_config_id=llm_config_id, period=period)
        return {
            "period": period,
            "totals": summary.get("totals", {}),
            "by_llm": summary.get("by_llm", []),
            "recent": recent,
        }
    except Exception as e:
        logger.error(f"Erro ao consultar consumo de tokens: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.delete("/api/llms/usage")
async def clear_llm_usage_api(
    llm_config_id: Optional[int] = Query(None),
    _auth: str = Depends(require_auth),
):
    """Limpa registros de consumo de tokens (global ou de um LLM específico)."""
    deleted = db.clear_llm_token_usage(llm_config_id=llm_config_id)
    return {
        "success": True,
        "deleted": deleted,
        "message": f"{deleted} registro(s) de consumo de tokens removidos.",
    }

@app.put("/api/llms/{llm_id}")
async def update_llm_config_api(llm_id: int, req: LLMConfigUpdateRequest, _auth: str = Depends(require_auth)):
    """Atualiza uma configuração de LLM (mantém api_key existente se omitida ou vazia)."""
    existing = db.get_llm_config(llm_id)
    if not existing:
        raise HTTPException(status_code=404, detail=f"LLM #{llm_id} não encontrado.")

    target_prov = req.provider if req.provider is not None else existing["provider"]
    base_url_clean = _validate_optional_llm_base_url(target_prov, req.base_url) if req.base_url is not None else None

    updated, err = db.update_llm_config(
        config_id=llm_id,
        name=req.name,
        provider=req.provider,
        model=req.model,
        api_key=req.api_key,
        base_url=base_url_clean,
        is_active=req.is_active,
        is_primary=req.is_primary,
        is_backup=req.is_backup,
    )
    if err:
        raise HTTPException(status_code=400, detail=err)
    return {
        "success": True,
        "message": f"LLM '{updated['name']}' atualizado com sucesso!",
        "llm": _sanitize_llm_config_for_api(updated),
    }

@app.patch("/api/llms/{llm_id}/toggle")
async def toggle_llm_config_api(llm_id: int, _auth: str = Depends(require_auth)):
    """Ativa ou desativa um modelo LLM (impede desativar o LLM Principal atual)."""
    updated, err = db.toggle_llm_config(llm_id)
    if err:
        status_code = 404 if "não encontrada" in err else 400
        raise HTTPException(status_code=status_code, detail=err)
    label = "ativado" if updated["is_active"] else "desativado"
    return {
        "success": True,
        "is_active": updated["is_active"],
        "message": f"LLM '{updated['name']}' {label} com sucesso.",
        "llm": _sanitize_llm_config_for_api(updated),
    }

@app.post("/api/llms/{llm_id}/activate")
async def activate_llm_config_api(llm_id: int, _auth: str = Depends(require_auth)):
    """Define o LLM selecionado como Principal (requer que esteja ativo)."""
    updated, err = db.set_primary_llm_config(llm_id)
    if err:
        status_code = 404 if "não encontrada" in err else 400
        raise HTTPException(status_code=status_code, detail=err)
    return {
        "success": True,
        "message": f"LLM Principal alterado para '{updated['name']}' ({updated['provider'].upper()} · {updated['model']}).",
        "llm": _sanitize_llm_config_for_api(updated),
    }

@app.post("/api/llms/{llm_id}/set-backup")
async def set_backup_llm_config_api(
    llm_id: int,
    req: Optional[LLMBackupToggleRequest] = None,
    _auth: str = Depends(require_auth),
):
    """Define ou remove o LLM selecionado como Backup de Failover."""
    enabled = req.enabled if req is not None else None
    updated, err = db.set_backup_llm_config_entry(llm_id, enabled=enabled)
    if err:
        status_code = 404 if "não encontrada" in err else 400
        raise HTTPException(status_code=status_code, detail=err)
    msg = (
        f"LLM '{updated['name']}' definido como Backup de Failover."
        if updated["is_backup"]
        else f"LLM '{updated['name']}' removido como Backup de Failover."
    )
    return {
        "success": True,
        "is_backup": updated["is_backup"],
        "message": msg,
        "llm": _sanitize_llm_config_for_api(updated),
    }

@app.post("/api/llms/{llm_id}/test")
async def test_llm_config_api(llm_id: int, _auth: str = Depends(require_auth)):
    """Testa conectividade com um LLM salvo usando suas credenciais armazenadas no backend."""
    cfg = db.get_llm_config(llm_id)
    if not cfg:
        raise HTTPException(status_code=404, detail=f"LLM #{llm_id} não encontrado.")
    if cfg.get("base_url"):
        _validate_optional_llm_base_url(cfg["provider"], cfg["base_url"])
    ok, msg = await asyncio.to_thread(
        llm.test_llm_config_connection,
        cfg["provider"],
        cfg["model"],
        cfg.get("api_key", ""),
        cfg.get("base_url", ""),
    )
    return {"success": ok, "message": msg}

@app.delete("/api/llms/{llm_id}")
async def delete_llm_config_api(llm_id: int, _auth: str = Depends(require_auth)):
    """Exclui uma configuração de LLM (bloqueado se for o Principal atual)."""
    deleted, err = db.delete_llm_config(llm_id)
    if err:
        status_code = 404 if "não encontrada" in err else 400
        raise HTTPException(status_code=status_code, detail=err)
    return {"success": deleted, "message": f"LLM #{llm_id} removido com sucesso."}

# =====================================================================
# APIS DE LOGS DO SISTEMA
# =====================================================================

@app.get("/api/logs")
async def get_system_logs(lines: int = Query(80, ge=10, le=500), _auth: str = Depends(require_auth)):
    """Retorna as últimas linhas do arquivo de log do agente."""
    log_file = CONFIG_DIR / "agent.log"
    if not log_file.exists():
        return {"logs": ["Arquivo de log ainda não criado. Inicie uma interação para gerar logs."]}
    
    try:
        with open(log_file, "r", encoding="utf-8", errors="replace") as f:
            all_lines = f.readlines()
            recent_lines = all_lines[-lines:] if len(all_lines) > lines else all_lines
            return {"logs": [l.rstrip("\r\n") for l in recent_lines]}
    except Exception as e:
        return {"logs": [f"Erro ao ler arquivo de log: {str(e)}"]}

# =====================================================================
# EXECUÇÃO DO SERVIDOR UVICORN
# =====================================================================

def run_server():
    """Função de entrada para executar com Uvicorn."""
    import uvicorn
    port = int(os.environ.get("WEB_PORT", os.environ.get("GRADIO_SERVER_PORT", 7860)))
    host = os.environ.get("WEB_HOST", os.environ.get("GRADIO_SERVER_NAME", "0.0.0.0"))
    logger.info(f"Iniciando BROMA Agent Web Terminal em http://{host}:{port}...")
    uvicorn.run("meu_agente_cli.web.server:app", host=host, port=port, reload=False, log_level="info")

if __name__ == "__main__":
    run_server()
