import os
import math
import httpx
import json
import re
from contextvars import ContextVar
from typing import List, Dict, Any, Generator, Optional, Callable, Tuple
from meu_agente_cli.config import get_lm_studio_url, clean_string

from pathlib import Path

CURRENT_DIR = Path(__file__).parent.resolve()

# Timeout em segundos para chamadas de LLM (aumentado para processamento robusto de documentos e imagens)
LLM_TIMEOUT = 300.0

def build_system_prompt(agent_slug: Optional[str] = None) -> str:
    """Constrói dinamicamente o SYSTEM_PROMPT carregando dados do agente ativo do banco e ferramentas."""
    try:
        from meu_agente_cli import db

        if not agent_slug:
            agent_slug = db.get_active_agent_slug()

        agent_data = db.get_agent(agent_slug)
        if not agent_data:
            agent_data = db.get_agent("geral")

        config_path = CURRENT_DIR / "system_prompt_config.json"
        with open(config_path, "r", encoding="utf-8") as f:
            config_data = json.load(f)
            
        suffix = config_data.get("base_instruction_suffix", "")
        core_tools = config_data.get("core_tools", {})
        
        # 1. Identidade e Instruções do Agente Ativo
        prompt_parts = []
        
        # Injeção de Data e Hora Atual do Sistema para contextualizar cálculos de tempo
        from datetime import datetime, timezone, timedelta
        tz_br = timezone(timedelta(hours=-3))
        now = datetime.now(tz_br)
        dias_semana = ["Segunda-feira", "Terça-feira", "Quarta-feira", "Quinta-feira", "Sexta-feira", "Sábado", "Domingo"]
        dia_nome = dias_semana[now.weekday()]
        prompt_parts.append(f"📅 DATA E HORA ATUAL DO SISTEMA: {dia_nome}, {now.strftime('%d/%m/%Y, %H:%M')} (Horário de Brasília/Local). Utilize sempre esta data de referência ao calcular períodos, compromissos ou datas relativas (ex: hoje, amanhã, semana que vem).")
        prompt_parts.append("")

        if agent_data:
            agent_header = (
                f"=== IDENTIDADE DO AGENTE ATIVO: {agent_data['icon']} {agent_data['name']} (`{agent_data['slug']}`) ===\n"
                f"{agent_data['system_prompt']}\n"
                f"============================================================"
            )
            prompt_parts.append(agent_header)
        else:
            prefix = config_data.get("base_instruction_prefix", "")
            prompt_parts.append(prefix)

        prompt_parts.append("\nInstruções para chamadas de ferramentas:")
        prompt_parts.append("Se o usuário solicitar informações que requerem uma ferramenta, responda EXCLUSIVAMENTE com um único bloco JSON correspondente, sem qualquer outro texto de conversa.\nFormatos de JSON aceitos:\n")

        # 2. Filtragem de Ferramentas (se o agente possuir whitelist definida)
        allowed = agent_data.get("allowed_tools") if agent_data else None
        
        for tool_name, desc in core_tools.items():
            if allowed is None or tool_name in allowed:
                prompt_parts.append(desc)
                prompt_parts.append("") # Quebra de linha entre ferramentas
            
        # 3. Ferramentas Customizadas Dinâmicas (custom_tools.json)
        custom_config_path = CURRENT_DIR / "custom_tools" / "custom_tools.json"
        if custom_config_path.exists():
            try:
                with open(custom_config_path, "r", encoding="utf-8") as f_custom:
                    custom_data = json.load(f_custom)
                custom_tools = custom_data.get("tools", {})
                for c_tool_name, c_tool_info in custom_tools.items():
                    if allowed is None or c_tool_name in allowed:
                        instruction = c_tool_info.get("prompt_instruction", "")
                        if instruction:
                            prompt_parts.append(instruction)
                            prompt_parts.append("")
            except Exception as ex:
                print(f"[WARNING] Falha ao carregar ferramentas customizadas no prompt: {ex}")

        # 3.1. Ferramentas Dinâmicas de Servidores MCP (Model Context Protocol)
        try:
            from meu_agente_cli import mcp_client
            mcp_instructions = mcp_client.get_mcp_prompt_instructions()
            for instruction in mcp_instructions:
                prompt_parts.append(instruction)
        except Exception as ex:
            print(f"[WARNING] Falha ao carregar ferramentas MCP no prompt: {ex}")

        # 4. Inserção de Informações de Perfil do Usuário
        try:
            logged_user = db.get_logged_in_user()
            if logged_user:
                profile_data = db.get_user_profile(user_name=logged_user)
                if profile_data:
                    profile_section = [
                        f"\n=== PERFIL DO USUÁRIO ({logged_user}) ===",
                        "Use as informações abaixo para personalizar suas respostas, adaptando-as às preferências, rotina, estudos e contexto do usuário:"
                    ]
                    for cat, content in profile_data.items():
                        profile_section.append(f"- {cat.capitalize()}: {content}")
                    profile_section.append("=========================\n")
                    prompt_parts.append("\n".join(profile_section))
        except Exception as ex:
            print(f"[WARNING] Falha ao carregar perfil do usuário no prompt: {ex}")

        prompt_parts.append(suffix)
        return "\n".join(prompt_parts)
    except Exception as e:
        print(f"[ERROR] Erro ao carregar configurações de prompt dinâmico: {e}")
        return "Você é o 'Meu Agente'. Ajude o usuário de forma concisa."

def __getattr__(name: str) -> Any:
    if name == "SYSTEM_PROMPT":
        return build_system_prompt()
    raise AttributeError(f"module {__name__} has no attribute {name}")

class LLMProviderError(Exception):
    """Exceção levantada quando uma chamada a um provedor de LLM falha."""
    def __init__(self, message: str, status_code: Optional[int] = None):
        super().__init__(message)
        self.status_code = status_code

_failover_callback_var: ContextVar[Optional[Callable]] = ContextVar("llm_failover_callback", default=None)
_usage_source_var: ContextVar[str] = ContextVar("llm_usage_source", default="chat")
_usage_callback_var: ContextVar[Optional[Callable]] = ContextVar("llm_usage_callback", default=None)
_current_call_meta_var: ContextVar[Optional[Dict[str, Any]]] = ContextVar("llm_current_call_meta", default=None)

def set_failover_callback(cb):
    """Define um callback isolado por contexto/thread chamado quando ocorre failover: cb(primary_prov, primary_model, backup_prov, backup_model, error_reason)."""
    return _failover_callback_var.set(cb)

def reset_failover_callback(token=None):
    """Restaura o callback de failover para o valor anterior do contexto."""
    if token is not None:
        _failover_callback_var.reset(token)
    else:
        _failover_callback_var.set(None)

def set_usage_context(source: str = "chat", callback: Optional[Callable] = None):
    """Define origem (web/cli/telegram/cron/memory) e callback opcional de uso de tokens para o contexto atual."""
    src_tok = _usage_source_var.set(source or "chat")
    cb_tok = _usage_callback_var.set(callback)
    return (src_tok, cb_tok)

def reset_usage_context(tokens=None):
    """Restaura os ContextVars de telemetria de tokens."""
    if tokens is not None:
        src_tok, cb_tok = tokens
        _usage_source_var.reset(src_tok)
        _usage_callback_var.reset(cb_tok)
    else:
        _usage_source_var.set("chat")
        _usage_callback_var.set(None)

def _estimate_tokens_from_text(text: str) -> int:
    if not text:
        return 0
    return max(1, math.ceil(len(text) / 4))

def _estimate_tokens_from_messages(payload_messages: List[Dict[str, Any]]) -> int:
    total = 0
    for m in payload_messages:
        content = m.get("content", "")
        total += 4  # overhead aproximado de role/delimitadores
        if isinstance(content, list):
            for item in content:
                if isinstance(item, dict):
                    if item.get("type") == "text":
                        total += _estimate_tokens_from_text(str(item.get("text", "")))
                    elif item.get("type") in ("image_url", "image"):
                        total += 256  # estimativa conservadora por imagem (sem contar base64 bruto)
                else:
                    total += _estimate_tokens_from_text(str(item))
        else:
            total += _estimate_tokens_from_text(str(content))
    return max(1, total) if payload_messages else 0

def _record_usage_metrics(
    provider: str,
    model: str,
    payload_messages: List[Dict[str, Any]],
    output_text: str,
    input_tokens: Optional[int],
    output_tokens: Optional[int],
) -> None:
    """Registra consumo de tokens (exato da API ou estimativa fallback) no banco e notifica callback do contexto."""
    is_estimated = False
    if input_tokens is None or output_tokens is None:
        is_estimated = True
        if input_tokens is None:
            input_tokens = _estimate_tokens_from_messages(payload_messages)
        if output_tokens is None:
            output_tokens = _estimate_tokens_from_text(output_text)

    in_tok = max(0, int(input_tokens))
    out_tok = max(0, int(output_tokens))
    meta = _current_call_meta_var.get() or {}
    llm_config_id = meta.get("llm_config_id")
    llm_name = meta.get("llm_name") or f"{provider.upper()} ({model})"
    is_failover = bool(meta.get("is_failover", False))
    source = _usage_source_var.get() or "chat"

    try:
        from meu_agente_cli import db
        db.record_llm_token_usage(
            llm_config_id=llm_config_id,
            llm_name=llm_name,
            provider=provider,
            model=model,
            input_tokens=in_tok,
            output_tokens=out_tok,
            is_estimated=is_estimated,
            source=source,
            is_failover=is_failover,
        )
    except Exception:
        pass

    cb = _usage_callback_var.get()
    if cb:
        try:
            cb({
                "llm_config_id": llm_config_id,
                "llm_name": llm_name,
                "provider": provider,
                "model": model,
                "input_tokens": in_tok,
                "output_tokens": out_tok,
                "total_tokens": in_tok + out_tok,
                "is_estimated": is_estimated,
                "source": source,
                "is_failover": is_failover,
            })
        except Exception:
            pass

def notify_failover(p_prov: str, p_mod: str, b_prov: str, b_mod: str, reason: str):
    """Notifica nos logs e via callback de contexto sobre o failover acionado."""
    import logging
    logging.warning("⚠️ Failover de LLM acionado! Principal (%s - %s) falhou: %s. Alternando para Backup (%s - %s).",
                    p_prov, p_mod, reason, b_prov, b_mod)
    cb = _failover_callback_var.get()
    if cb:
        try:
            cb(p_prov, p_mod, b_prov, b_mod, reason)
        except Exception:
            pass

def _resolve_provider_target(provider: str, api_key: str, base_url: str):
    """Retorna (provider, url, headers, is_claude) para o provedor dado."""
    headers = {"Content-Type": "application/json"}
    is_claude = False
    clean_base = base_url.strip().rstrip('/') if base_url else ""
    
    if provider == "openai":
        url = clean_base or "https://api.openai.com/v1"
        headers["Authorization"] = f"Bearer {api_key}"
    elif provider == "gemini":
        url = clean_base or "https://generativelanguage.googleapis.com/v1beta/openai"
        headers["Authorization"] = f"Bearer {api_key}"
    elif provider == "deepseek":
        url = clean_base or "https://api.deepseek.com/v1"
        headers["Authorization"] = f"Bearer {api_key}"
    elif provider == "qwen":
        url = clean_base or "https://dashscope.aliyuncs.com/compatible-mode/v1"
        headers["Authorization"] = f"Bearer {api_key}"
    elif provider == "kimi":
        url = clean_base or "https://api.moonshot.cn/v1"
        headers["Authorization"] = f"Bearer {api_key}"
    elif provider == "custom":
        url = clean_base
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
    elif provider == "claude":
        url = clean_base or "https://api.anthropic.com/v1"
        headers["x-api-key"] = api_key
        headers["anthropic-version"] = "2023-06-01"
        is_claude = True
    elif provider == "cloudflare":
        api_key = api_key or os.environ.get("CLOUDFLARE_API_TOKEN", "")
        account_id = clean_base or os.environ.get("CLOUDFLARE_ACCOUNT_ID", "")
        url = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run"
        headers["Authorization"] = f"Bearer {api_key}"
    else:
        # Fallback para LM Studio (aceita base_url customizada se configurada)
        url = clean_base or get_lm_studio_url()
        provider = "lm_studio"
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        
    return provider, url, headers, is_claude

def test_llm_config_connection(
    provider: str,
    model: str = "",
    api_key: str = "",
    base_url: str = "",
) -> Tuple[bool, str]:
    """Testa conectividade com qualquer configuração de LLM (provedor, modelo, api_key, base_url)."""
    llm_provider = (provider or "lm_studio").strip().lower()
    active_model = (model or "").strip()
    clean_base = (base_url or "").strip().rstrip("/")

    if llm_provider == "lm_studio":
        url = clean_base or get_lm_studio_url()
        try:
            res = httpx.get(f"{url}/v1/models", timeout=5.0)
            if res.status_code == 200:
                return True, f"LM Studio acessível em {url}."
            return False, f"LM Studio retornou HTTP {res.status_code}."
        except Exception as e:
            return False, f"Falha ao conectar ao LM Studio ({url}): {e}"

    prov, resolved_url, headers, is_claude = _resolve_provider_target(llm_provider, api_key, clean_base)
    if prov == "custom" and not resolved_url:
        return False, "Base URL é obrigatória para provedor customizado."
    if prov == "cloudflare":
        effective_key = api_key or os.environ.get("CLOUDFLARE_API_TOKEN", "")
        account_id = clean_base or os.environ.get("CLOUDFLARE_ACCOUNT_ID", "")
        if not account_id or not effective_key:
            return False, "Account ID e API Token do Cloudflare são obrigatórios."
        model_name = active_model or "@cf/qwen/qwen3-30b-a3b-fp8"
        target_url = f"{resolved_url}/{model_name}"
        payload = {"messages": [{"role": "user", "content": "ping"}], "max_tokens": 1}
    elif is_claude:
        target_url = f"{resolved_url}/messages"
        payload = {"model": active_model or "claude-3-5-sonnet-latest", "messages": [{"role": "user", "content": "ping"}], "max_tokens": 1}
    else:
        default_models = {
            "openai": "gpt-4o-mini",
            "gemini": "gemini-2.5-flash",
            "deepseek": "deepseek-chat",
            "qwen": "qwen-plus",
            "kimi": "moonshot-v1-8k",
        }
        target_url = f"{resolved_url}/chat/completions"
        payload = {"model": active_model or default_models.get(prov, ""), "messages": [{"role": "user", "content": "ping"}], "max_tokens": 1}

    try:
        res = httpx.post(target_url, json=payload, headers=headers, timeout=8.0)
        if res.status_code == 200:
            return True, f"Conexão com {prov.upper()} ({payload.get('model') or active_model}) estabelecida com sucesso."
        return False, f"Provedor {prov.upper()} retornou HTTP {res.status_code}: {res.text[:200]}"
    except Exception as e:
        return False, f"Erro de conexão com {prov.upper()}: {e}"

def test_provider_connection(target: str = "primary") -> bool:
    """
    Testa a conexão com o provedor de LLM configurado ('primary' ou 'backup').
    """
    from meu_agente_cli import db
    if target == "backup":
        cfg = db.get_backup_llm_config()
        llm_provider = cfg.get("provider", "")
        active_model = cfg.get("model", "")
        api_key = cfg.get("api_key", "")
        base_url = cfg.get("base_url", "")
        if not llm_provider:
            return False
    else:
        llm_provider = db.get_setting("llm_provider", "lm_studio")
        active_model = db.get_setting("active_model", "")
        api_key = db.get_setting("provider_api_key", "")
        base_url = db.get_setting("provider_base_url", "")

    ok, _ = test_llm_config_connection(llm_provider, active_model, api_key, base_url)
    return ok

def test_backup_provider_connection() -> bool:
    """Testa a conexão com o provedor de LLM configurado como backup."""
    return test_provider_connection(target="backup")

def test_lm_studio_connection() -> bool:
    """Mantido por compatibilidade legado, delega ao novo test_provider_connection."""
    return test_provider_connection()

def get_available_models() -> List[str]:
    """Retorna os IDs de modelos carregados no LM Studio."""
    url = get_lm_studio_url()
    try:
        res = httpx.get(f"{url}/v1/models", timeout=5.0)
        if res.status_code == 200:
            data = res.json()
            return [model["id"] for model in data.get("data", [])]
    except Exception:
        pass
    return []

def _prepare_payload_messages(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    has_system = any(m.get("role") == "system" for m in messages)
    payload_messages = []
    for m in messages:
        content = m.get("content", "")
        if isinstance(content, list):
            cleaned_content = []
            for item in content:
                if isinstance(item, dict):
                    cleaned_item = item.copy()
                    if "text" in cleaned_item:
                        cleaned_item["text"] = clean_string(cleaned_item["text"])
                    cleaned_content.append(cleaned_item)
                else:
                    cleaned_content.append(item)
            content = cleaned_content
        else:
            content = clean_string(content)
        payload_messages.append({"role": m.get("role", "user"), "content": content})
    if not has_system:
        payload_messages.insert(0, {"role": "system", "content": build_system_prompt()})
    return payload_messages

def _execute_single_provider(
    provider: str,
    model: str,
    api_key: str,
    base_url: str,
    payload_messages: List[Dict[str, Any]],
    stream: bool
) -> Generator[str, None, None] | str:
    prov, url, headers, is_claude = _resolve_provider_target(provider, api_key, base_url)
    
    if is_claude:
        system_content = ""
        user_assistant_messages = []
        for m in payload_messages:
            if m["role"] == "system":
                system_content = m["content"]
            else:
                role = m["role"]
                if role not in ["user", "assistant"]:
                    role = "user"
                user_assistant_messages.append({"role": role, "content": m["content"]})
        payload = {
            "model": model,
            "messages": user_assistant_messages,
            "max_tokens": 4000,
            "temperature": 0.3,
        }
        if system_content:
            payload["system"] = system_content
        target_url = f"{url}/messages"
    elif prov == "cloudflare":
        payload = {
            "messages": payload_messages,
            "temperature": 0.3,
        }
        target_url = f"{url}/{model}"
    else:
        payload = {
            "model": model,
            "messages": payload_messages,
            "temperature": 0.3,
        }
        target_url = f"{url}/chat/completions" if prov != "lm_studio" else f"{url}/v1/chat/completions"

    if stream:
        payload["stream"] = True
        if not is_claude and prov != "cloudflare":
            payload["stream_options"] = {"include_usage": True}
        
        def stream_generator():
            client = httpx.Client(timeout=LLM_TIMEOUT)
            in_tokens: Optional[int] = None
            out_tokens: Optional[int] = None
            emitted_parts: List[str] = []
            completed_ok = False
            try:
                request = client.build_request("POST", target_url, json=payload, headers=headers)
                response = client.send(request, stream=True)

                # Fallback automático caso servidor OpenAI-compatible antigo rejeite stream_options
                if response.status_code == 400 and "stream_options" in payload:
                    try:
                        err_body_400 = response.read().decode("utf-8", errors="ignore")
                    except Exception:
                        err_body_400 = ""
                    if "stream_options" in err_body_400.lower():
                        response.close()
                        retry_payload = dict(payload)
                        retry_payload.pop("stream_options", None)
                        request = client.build_request("POST", target_url, json=retry_payload, headers=headers)
                        response = client.send(request, stream=True)
                    else:
                        response.close()
                        client.close()
                        raise LLMProviderError(f"Provedor {prov} retornou status 400. Detalhes: {err_body_400}", status_code=400)

                if response.status_code != 200:
                    try:
                        err_body = response.read().decode('utf-8', errors='ignore')
                    except Exception:
                        err_body = ""
                    response.close()
                    client.close()
                    raise LLMProviderError(f"Provedor {prov} retornou status {response.status_code}. Detalhes: {err_body}", status_code=response.status_code)
                    
                for line in response.iter_lines():
                    if line.startswith("data: "):
                        data_str = line[6:].strip()
                        if data_str == "[DONE]":
                            break
                        try:
                            data = json.loads(data_str)
                            if is_claude:
                                evt_type = data.get("type")
                                if evt_type == "message_start":
                                    u = (data.get("message") or {}).get("usage") or {}
                                    if "input_tokens" in u:
                                        in_tokens = int(u["input_tokens"])
                                elif evt_type == "message_delta":
                                    u = data.get("usage") or {}
                                    if "output_tokens" in u:
                                        out_tokens = int(u["output_tokens"])
                                elif evt_type == "content_block_delta":
                                    content = data["delta"].get("text", "")
                                    if content:
                                        cleaned = clean_string(content)
                                        emitted_parts.append(cleaned)
                                        yield cleaned
                            elif prov == "cloudflare":
                                u = data.get("usage") or {}
                                if isinstance(u, dict):
                                    if "prompt_tokens" in u:
                                        in_tokens = int(u["prompt_tokens"])
                                    if "completion_tokens" in u:
                                        out_tokens = int(u["completion_tokens"])
                                c = ""
                                if "response" in data and isinstance(data["response"], str) and data["response"]:
                                    c = data["response"]
                                elif "choices" in data and len(data["choices"]) > 0:
                                    c = data["choices"][0].get("delta", {}).get("content", "")
                                if c:
                                    cleaned = clean_string(c)
                                    emitted_parts.append(cleaned)
                                    yield cleaned
                            else:
                                u = data.get("usage")
                                if isinstance(u, dict):
                                    if u.get("prompt_tokens") is not None:
                                        in_tokens = int(u["prompt_tokens"])
                                    if u.get("completion_tokens") is not None:
                                        out_tokens = int(u["completion_tokens"])
                                choices = data.get("choices") or []
                                if choices:
                                    content = (choices[0].get("delta") or {}).get("content") or ""
                                    if content:
                                        cleaned = clean_string(content)
                                        emitted_parts.append(cleaned)
                                        yield cleaned
                        except Exception:
                            pass
                response.close()
                completed_ok = True
            except Exception as e:
                client.close()
                if isinstance(e, LLMProviderError):
                    raise
                raise LLMProviderError(f"Falha na conexão com {prov}: {e}")
            finally:
                client.close()
                if completed_ok or emitted_parts:
                    _record_usage_metrics(
                        prov,
                        model,
                        payload_messages,
                        "".join(emitted_parts),
                        in_tokens,
                        out_tokens,
                    )

        return stream_generator()
    else:
        payload["stream"] = False
        try:
            res = httpx.post(target_url, json=payload, headers=headers, timeout=LLM_TIMEOUT)
            if res.status_code == 200:
                data = res.json()
                in_tokens: Optional[int] = None
                out_tokens: Optional[int] = None
                if is_claude:
                    raw_content = data["content"][0].get("text", "")
                    u = data.get("usage") or {}
                    if isinstance(u, dict):
                        if u.get("input_tokens") is not None:
                            in_tokens = int(u["input_tokens"])
                        if u.get("output_tokens") is not None:
                            out_tokens = int(u["output_tokens"])
                elif prov == "cloudflare":
                    result = data.get("result", {})
                    if isinstance(result, dict):
                        u = result.get("usage") or data.get("usage") or {}
                        if isinstance(u, dict):
                            if u.get("prompt_tokens") is not None:
                                in_tokens = int(u["prompt_tokens"])
                            if u.get("completion_tokens") is not None:
                                out_tokens = int(u["completion_tokens"])
                        if "choices" in result and len(result["choices"]) > 0:
                            raw_content = result["choices"][0].get("message", {}).get("content", "")
                        elif "response" in result:
                            raw_content = result["response"]
                        else:
                            raw_content = str(result)
                    elif isinstance(result, str):
                        raw_content = result
                    else:
                        raw_content = data.get("response", "")
                else:
                    raw_content = data["choices"][0]["message"].get("content", "")
                    u = data.get("usage") or {}
                    if isinstance(u, dict):
                        if u.get("prompt_tokens") is not None:
                            in_tokens = int(u["prompt_tokens"])
                        if u.get("completion_tokens") is not None:
                            out_tokens = int(u["completion_tokens"])
                cleaned_out = clean_string(raw_content)
                _record_usage_metrics(prov, model, payload_messages, cleaned_out, in_tokens, out_tokens)
                return cleaned_out
            try:
                err_detail = res.json()
            except Exception:
                err_detail = res.text
            raise LLMProviderError(f"Status {res.status_code}. Detalhes: {err_detail}", status_code=res.status_code)
        except Exception as e:
            if isinstance(e, LLMProviderError):
                raise
            raise LLMProviderError(f"Falha na conexão com {prov}: {e}")

def _resolve_active_llm_configs(requested_model: str):
    """Resolve metadados (id, name, provider, model, api_key, base_url) para principal e backup."""
    from meu_agente_cli import db
    primary_provider = db.get_setting("llm_provider", "lm_studio")
    primary_key = db.get_setting("provider_api_key", "")
    primary_url = db.get_setting("provider_base_url", "")
    primary_model = requested_model or db.get_setting("active_model", "google/gemma-4-31b-qat")
    primary_id = None
    primary_name = f"{primary_provider.upper()} ({primary_model})"

    try:
        p_entry = db.get_primary_llm_config()
        if p_entry and p_entry["provider"] == primary_provider and (not requested_model or requested_model == p_entry["model"]):
            primary_id = p_entry["id"]
            primary_name = p_entry["name"]
            primary_model = p_entry["model"]
            primary_key = p_entry.get("api_key") or primary_key
            primary_url = p_entry.get("base_url") or primary_url
    except Exception:
        pass

    backup_cfg = db.get_backup_llm_config()
    b_id = None
    b_name = ""
    try:
        b_entry = db.get_backup_llm_config_entry()
        if b_entry and backup_cfg.get("enabled") and b_entry["provider"] == backup_cfg.get("provider"):
            b_id = b_entry["id"]
            b_name = b_entry["name"]
    except Exception:
        pass

    primary_meta = {
        "llm_config_id": primary_id,
        "llm_name": primary_name,
        "provider": primary_provider,
        "model": primary_model,
        "api_key": primary_key,
        "base_url": primary_url,
        "is_failover": False,
    }
    backup_meta = {
        "enabled": bool(backup_cfg.get("enabled") and backup_cfg.get("provider")),
        "llm_config_id": b_id,
        "llm_name": b_name or f"{(backup_cfg.get('provider') or '').upper()} ({backup_cfg.get('model') or 'default'})",
        "provider": backup_cfg.get("provider") or "",
        "model": backup_cfg.get("model") or "default",
        "api_key": backup_cfg.get("api_key") or "",
        "base_url": backup_cfg.get("base_url") or "",
        "is_failover": True,
    }
    return primary_meta, backup_meta

def chat_completion(
    model: str, 
    messages: List[Dict[str, str]], 
    stream: bool = True
) -> Generator[str, None, None] | str:
    """
    Executa a chamada ao provedor de LLM configurado.
    Caso o provedor principal falhe e um LLM de backup esteja habilitado,
    emite aviso transparente e executa automaticamente no modelo alternativo.
    Contabiliza tokens de entrada e saída em llm_token_usage.
    """
    primary_meta, backup_meta = _resolve_active_llm_configs(model)
    primary_provider = primary_meta["provider"]
    primary_model = primary_meta["model"]
    primary_key = primary_meta["api_key"]
    primary_url = primary_meta["base_url"]
    
    payload_messages = _prepare_payload_messages(messages)
    
    if stream:
        def stream_failover_wrapper():
            has_backup = backup_meta["enabled"]
            
            # Tenta executar no provedor principal
            meta_tok = _current_call_meta_var.set(primary_meta)
            try:
                primary_gen = _execute_single_provider(
                    primary_provider, primary_model, primary_key, primary_url, payload_messages, stream=True
                )
                first_chunk = next(primary_gen, None)
                if first_chunk is not None:
                    yield first_chunk
                for chunk in primary_gen:
                    yield chunk
                return
            except Exception as err_primary:
                err_reason = str(err_primary)
                if not has_backup:
                    yield clean_string(f"[ERROR: Provedor {primary_provider} falhou: {err_reason}]")
                    return
                
                # Failover acionado
                b_prov = backup_meta["provider"]
                b_mod = backup_meta["model"]
                b_key = backup_meta["api_key"]
                b_url = backup_meta["base_url"]
                notify_failover(primary_provider, primary_model, b_prov, b_mod, err_reason)
                
                # Avisa o usuário de forma visível
                banner = f"\n⚠️ [AVISO: LLM Principal ({primary_provider.upper()} - {primary_model}) falhou: {err_reason}. Alternando para LLM de Backup: {b_prov.upper()} - {b_mod}...]\n\n"
                yield clean_string(banner)
                
                # Executa no backup
                b_tok = _current_call_meta_var.set(backup_meta)
                try:
                    backup_gen = _execute_single_provider(
                        b_prov, b_mod, b_key, b_url, payload_messages, stream=True
                    )
                    for chunk in backup_gen:
                        yield chunk
                except Exception as err_backup:
                    yield clean_string(f"\n[ERROR: Falha também no LLM de Backup ({b_prov}): {err_backup}]")
                finally:
                    _current_call_meta_var.reset(b_tok)
            finally:
                _current_call_meta_var.reset(meta_tok)

        return stream_failover_wrapper()
    else:
        has_backup = backup_meta["enabled"]
        
        meta_tok = _current_call_meta_var.set(primary_meta)
        try:
            return _execute_single_provider(
                primary_provider, primary_model, primary_key, primary_url, payload_messages, stream=False
            )
        except Exception as err_primary:
            err_reason = str(err_primary)
            if not has_backup:
                return clean_string(f"Erro ao chamar LLM ({primary_provider}): {err_reason}")
                
            b_prov = backup_meta["provider"]
            b_mod = backup_meta["model"]
            b_key = backup_meta["api_key"]
            b_url = backup_meta["base_url"]
            notify_failover(primary_provider, primary_model, b_prov, b_mod, err_reason)
            
            banner = f"⚠️ [AVISO: LLM Principal ({primary_provider.upper()} - {primary_model}) falhou: {err_reason}. Alternando para LLM de Backup: {b_prov.upper()} - {b_mod}...]\n\n"
            b_tok = _current_call_meta_var.set(backup_meta)
            try:
                res_backup = _execute_single_provider(
                    b_prov, b_mod, b_key, b_url, payload_messages, stream=False
                )
                return banner + res_backup
            except Exception as err_backup:
                return clean_string(f"Falha tanto no LLM Principal ({primary_provider}: {err_reason}) quanto no Backup ({b_prov}: {err_backup})")
            finally:
                _current_call_meta_var.reset(b_tok)
        finally:
            _current_call_meta_var.reset(meta_tok)


def extract_json_object(text: str) -> Optional[str]:
    """Encontra o primeiro '{' e procura a correspondente chave '}' de fechamento, lidando com strings e escapes."""
    start_idx = text.find('{')
    if start_idx == -1:
        return None
        
    brace_count = 0
    in_string = False
    escape = False
    
    for idx in range(start_idx, len(text)):
        char = text[idx]
        
        if escape:
            escape = False
            continue
            
        if char == '\\':
            escape = True
            continue
            
        if char == '"':
            in_string = not in_string
            continue
            
        if not in_string:
            if char == '{':
                brace_count += 1
            elif char == '}':
                brace_count -= 1
                if brace_count == 0:
                    return text[start_idx:idx+1]
                    
    return None

def _parse_args_lenient(raw_args: str) -> Dict[str, Any]:
    """Interpreta argumentos de ferramentas de forma tolerante a JSON relaxado, Python dict ou pares chave: valor."""
    raw_args = raw_args.strip()
    if not raw_args or raw_args in ("{}", "()"):
        return {}
        
    try:
        parsed = json.loads(raw_args, strict=False)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass

    # 1. Converte chaves sem aspas para aspas: {chave: "valor", outro: 123} -> {"chave": "valor", "outro": 123}
    try:
        quoted = re.sub(r'([{,]\s*)([a-zA-Z_][a-zA-Z0-9_\-]*)\s*:', r'\1"\2":', raw_args)
        parsed = json.loads(quoted, strict=False)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass

    # 2. Tenta com ast.literal_eval (Python dict literal)
    try:
        import ast
        res = ast.literal_eval(raw_args)
        if isinstance(res, dict):
            return res
    except Exception:
        pass

    # 3. Fallback: regex de pares chave: valor
    pairs = re.findall(r"""([a-zA-Z0-9_\-]+)\s*:\s*(?:"([^"]*)"|'([^']*)'|([^\s,}]+))""", raw_args)
    res = {}
    for k, v1, v2, v3 in pairs:
        val = v1 if v1 != "" else (v2 if v2 != "" else v3)
        if val is not None:
            if val.lower() == "true":
                res[k] = True
            elif val.lower() == "false":
                res[k] = False
            elif val.isdigit():
                res[k] = int(val)
            else:
                res[k] = val
    return res

def parse_tool_call(response_text: str) -> Optional[Dict[str, Any]]:
    """
    Analisa se a resposta do LLM contém uma chamada de ferramenta.
    Suporta múltiplos formatos de modelos:
    1. Formato nativo Gemma / Qwen:
       <tool_call>call:nome_da_tool{arg: "val"}<tool_call>
       call:nome_da_tool{arg: "val"}
    2. Formato Hermes / ChatML com JSON interno:
       <tool_call>{"name": "...", "arguments": {...}}</tool_call>
    3. Formato Function Call:
       <function=nome_da_tool>{...}</function>
    4. Formato JSON puro ou em markdown:
       {"tool": "nome_da_tool", "args": {...}}
       {"name": "nome_da_tool", "arguments": {...}}
    """
    text = response_text.strip()
    if not text:
        return None

    # 1. Formato Gemma / Qwen / ChatML:
    # <|tool_call>call:tool_name{args}<tool_call|> ou call:tool_name{args}
    call_match = re.search(r'(?:<\|?tool_call\|?>\s*)?call:([^{]+?)\s*(\{)', text, re.DOTALL)
    if call_match:
        tool_name = call_match.group(1).strip()
        start_brace = call_match.start(2)
        raw_args = extract_json_object(text[start_brace:])
        if raw_args is not None:
            args = _parse_args_lenient(raw_args)
            return {"tool": tool_name, "args": args}

    # 2. Formato com tag <tool_call> ou <|tool_call> contendo JSON interno (Hermes / ChatML)
    hermes_match = re.search(r'<\|?tool_call\|?>\s*(\{)', text, re.DOTALL)
    if hermes_match:
        start_brace = hermes_match.start(1)
        raw_args = extract_json_object(text[start_brace:])
        if raw_args is not None:
            args = _parse_args_lenient(raw_args)
            t_name = args.get("tool") or args.get("name")
            if t_name:
                t_args = args.get("args") or args.get("arguments") or args.get("parameters") or {}
                return {"tool": t_name, "args": t_args}

    # 3. Formato Function Call: <function=tool_name>{args}</function>
    func_match = re.search(r'<function=([^>]+)>\s*(\{)', text, re.DOTALL)
    if func_match:
        tool_name = func_match.group(1).strip()
        start_brace = func_match.start(2)
        raw_args = extract_json_object(text[start_brace:])
        if raw_args is not None:
            args = _parse_args_lenient(raw_args)
            return {"tool": tool_name, "args": args}

    # 4. Tenta extrair usando o extrator robusto de chaves casadas para JSON puro
    raw_json = extract_json_object(text)
    if raw_json:
        try:
            parsed = json.loads(raw_json, strict=False)
            if isinstance(parsed, dict):
                if "tool" in parsed:
                    return parsed
                if "name" in parsed and ("args" in parsed or "arguments" in parsed or "parameters" in parsed):
                    return {
                        "tool": parsed["name"],
                        "args": parsed.get("args") or parsed.get("arguments") or parsed.get("parameters") or {}
                    }
        except Exception:
            pass

    # 5. Fallback markdown ou JSON regex
    match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if not match:
        match = re.search(r"(\{.*\})", text, re.DOTALL)
        
    if match:
        raw_json = match.group(1).strip()
        try:
            parsed = json.loads(raw_json, strict=False)
            if isinstance(parsed, dict):
                if "tool" in parsed:
                    return parsed
                if "name" in parsed and ("args" in parsed or "arguments" in parsed or "parameters" in parsed):
                    return {
                        "tool": parsed["name"],
                        "args": parsed.get("args") or parsed.get("arguments") or parsed.get("parameters") or {}
                    }
        except Exception:
            # Fallback robusto se a LLM gerou JSON com aspas internas não escapadas ou quebras de linha cruas
            try:
                tool_match = re.search(r'"tool"\s*:\s*"([^"]+)"', raw_json)
                if not tool_match:
                    tool_match = re.search(r'"name"\s*:\s*"([^"]+)"', raw_json)
                if tool_match:
                    tool_name = tool_match.group(1)
                    args = {}
                    
                    if tool_name == "execute_cli_command":
                        cmd_match = re.search(r'"command"\s*:\s*"(.*)"', raw_json, re.DOTALL)
                        if cmd_match:
                            cmd_val = cmd_match.group(1).strip()
                            for suffix in ['"} }', '"} \n}', '"}', '}']:
                                if cmd_val.endswith(suffix):
                                    cmd_val = cmd_val[:-len(suffix)].strip()
                                    break
                            if cmd_val.endswith('"') and not cmd_val.endswith('\\"'):
                                cmd_val = cmd_val[:-1]
                            cmd_val = cmd_val.replace(r'\n', '\n').replace(r'\"', '"')
                            args["command"] = cmd_val
                    elif tool_name == "tts_tool":
                        # Captura "text" parando antes de campos irmãos (voice/title/rate/output_path) ou fechamento do objeto
                        text_match = re.search(
                            r'"text"\s*:\s*"(.*?)"\s*,\s*"(?:voice|title|rate|output_path)"\s*:',
                            raw_json,
                            re.DOTALL,
                        )
                        if not text_match:
                            text_match = re.search(
                                r'"text"\s*:\s*"(.*)"\s*\}',
                                raw_json,
                                re.DOTALL,
                            )
                        if text_match:
                            text_val = text_match.group(1).strip()
                            for suffix in ['"} }', '"} \n}', '"}', '}']:
                                if text_val.endswith(suffix):
                                    text_val = text_val[:-len(suffix)].strip()
                                    break
                            if text_val.endswith('"') and not text_val.endswith('\\"'):
                                text_val = text_val[:-1]
                            text_val = text_val.replace(r'\n', '\n').replace(r'\"', '"')
                            args["text"] = text_val
                        voice_match = re.search(r'"voice"\s*:\s*"([^"]+)"', raw_json)
                        if voice_match:
                            args["voice"] = voice_match.group(1)
                        title_match = re.search(r'"title"\s*:\s*"([^"]+)"', raw_json)
                        if title_match:
                            args["title"] = title_match.group(1)
                            
                    return {"tool": tool_name, "args": args}
            except Exception:
                pass
                
    return None
