import getpass
import json
from typing import Any
from rich.console import Console, Group
from rich.panel import Panel
from rich.markdown import Markdown
from rich.live import Live
from rich.text import Text
from rich.prompt import Confirm, Prompt
import meu_agente_cli.db as db
import meu_agente_cli.llm as llm
import meu_agente_cli.tools as tools
import meu_agente_cli.security as security
import logging

def render_agent_response(content: str) -> Group:
    """Combina o cabeçalho com nome e ícone do agente ativo com o conteúdo em Markdown."""
    try:
        active_slug = db.get_active_agent_slug()
        agent_data = db.get_agent(active_slug)
        if agent_data:
            prefix = Text(f"{agent_data['name']}: {agent_data['icon']}\n", style="bold blue")
        else:
            prefix = Text("Agente IA: 🤖\n", style="bold blue")
    except Exception:
        prefix = Text("Agente IA: 🤖\n", style="bold blue")
    return Group(prefix, Markdown(content))

def process_stream_speculative(stream_generator, console: Console):
    """
    Consome o gerador de streaming de forma especulativa.
    - Se a resposta começar com padrão de chamada de ferramenta (JSON, tags, call:),
      assume que é uma chamada de ferramenta e consome todo o fluxo silenciosamente para processá-la.
    - Caso contrário, faz o streaming do texto normal renderizando em Markdown no terminal via Live display.
    Retorna (is_tool_call, full_content).
    """
    buffer = ""
    is_tool = False
    
    TOOL_PREFIXES = ("{", "```", "<tool_call", "<|tool_call", "call:", "<function", "[TOOL_CALL", "[call:")
    
    # Consome pequenos pedaços para inspecionar o início da resposta
    for chunk in stream_generator:
        buffer += chunk
        stripped = buffer.lstrip()
        
        # Se já confirmou um prefixo completo de ferramenta
        if stripped.startswith(TOOL_PREFIXES):
            is_tool = True
            for rest in stream_generator:
                buffer += rest
            break
            
        # Se ainda pode ser o início de algum prefixo de ferramenta (ex: '<', '<tool', 'cal', '['),
        # continua acumulando até acumular caracteres suficientes para ter certeza
        is_candidate_prefix = any(prefix.startswith(stripped) for prefix in TOOL_PREFIXES)
        if is_candidate_prefix and len(stripped) < 15:
            continue
            
        # Se acumulou o suficiente ou não bate com nenhum prefixo de ferramenta, é texto normal
        if len(stripped) >= 3:
            buffer_released = buffer
            break
    else:
        # O fluxo terminou antes de decidir no loop
        stripped = buffer.lstrip()
        if stripped.startswith(TOOL_PREFIXES) or llm.parse_tool_call(buffer):
            is_tool = True
            
    if is_tool:
        return True, buffer
    else:
        # Streaming normal do restante do fluxo usando Live Markdown Rendering
        full_content = buffer_released if 'buffer_released' in locals() else buffer
        
        with Live(render_agent_response(full_content), console=console, refresh_per_second=8, auto_refresh=False) as live:
            # Primeiro atualiza o display com o buffer inicial
            live.update(render_agent_response(full_content))
            live.refresh()
            
            for chunk in stream_generator:
                full_content += chunk
                live.update(render_agent_response(full_content))
                live.refresh()
                
        return False, full_content

def handle_cli_tool_execution(command: str, console: Console) -> str:
    """
    Trata a execução de um comando do sistema, lidando com confirmações
    e transição para o modo não-seguro com verificação de senha.
    """
    # Verifica a segurança do comando
    if security.is_command_safe(command):
        console.print(f"[bold green][Seguro][/bold green] Executando comando: [cyan]{command}[/cyan]")
        code, out, err = security.run_safe_command(command)
        return f"Código de saída: {code}\nStdout: {out}\nStderr: {err}"
        
    # Se for comando inseguro
    console.print(Panel(
        f"[bold yellow]AVISO DE SEGURANÇA:[/bold yellow]\n"
        f"O LLM solicitou a execução de um comando não listado como seguro:\n"
        f"[cyan]{command}[/cyan]",
        title="Verificação de Comando",
        border_style="yellow"
    ))
    
    # Se está em Modo Seguro, exige senha apenas para autorizar este comando (sem desativar o Modo Seguro globalmente)
    if security.is_safe_mode():
        console.print("[yellow]O agente está em Modo Seguro. Digite a senha de segurança para autorizar este comando.[/yellow]")
        password = getpass.getpass("Senha de Segurança: ")
        if not security.verify_password(password):
            console.print("[red]Erro: Senha incorreta! Execução bloqueada.[/red]")
            return "Erro: Senha de segurança incorreta. O comando foi bloqueado."
            
        console.print("[green]Senha validada para execução pontual (o Modo Seguro permanecerá ativo).[/green]")
        
    # Pergunta pela confirmação final do comando
    confirm = Confirm.ask(f"Deseja realmente executar o comando '[cyan]{command}[/cyan]'?", default=False)
    if not confirm:
        console.print("[red]Execução cancelada pelo usuário.[/red]")
        return "Erro: O usuário cancelou a execução do comando."
        
    # Executa o comando
    console.print(f"[bold red][Não-Seguro][/bold red] Executando: [cyan]{command}[/cyan]")
    code, out, err = security.run_bash_command(command)
    return f"Código de saída: {code}\nStdout: {out}\nStderr: {err}"


def _format_user_input_for_db(user_input: Any) -> str:
    """Extrai texto limpo de mensagens multimodais para salvar no histórico do banco."""
    if isinstance(user_input, list):
        texts = [i.get("text", "") for i in user_input if isinstance(i, dict) and i.get("type") == "text"]
        clean = " ".join(texts).strip()
        # Remove eventuais instruções de sistema anexadas
        if "\n\n[INSTRUÇÃO CONTEXTUAL:" in clean:
            clean = clean.split("\n\n[INSTRUÇÃO CONTEXTUAL:")[0].strip()
        return clean or "[Imagem / Mídia enviada]"
    return str(user_input)

def process_agent_turn(user_input: str, console: Console) -> None:
    """
    Executa um turno completo de pensamento do agente.
    Monta histórico, interage com LLM, trata ferramentas e exibe streaming.
    """
    def on_failover(p_prov, p_mod, b_prov, b_mod, reason):
        console.print(Panel(
            f"[bold yellow]⚠️ FALHA NO LLM PRINCIPAL:[/bold yellow]\n"
            f"O provedor [bold cyan]{p_prov.upper()}[/bold cyan] ({p_mod}) falhou:\n[red]{reason}[/red]\n\n"
            f"🔄 [bold green]Acionando LLM de Backup:[/bold green] [bold cyan]{b_prov.upper()}[/bold cyan] ({b_mod})...",
            title="Failover Automático de LLM",
            border_style="yellow"
        ))
    llm.set_failover_callback(on_failover)

    model = db.get_setting("active_model", "google/gemma-4-31b-qat")
    
    # Carrega histórico recente usando o limite configurado (padrão: 4)
    history_limit = db.get_chat_history_limit()
    history = db.get_chat_history(limit=history_limit)
    
    # Monta a estrutura de mensagens para o LLM
    messages = []
    messages.append({"role": "system", "content": llm.SYSTEM_PROMPT})
    for sender, msg in history:
        messages.append({"role": sender, "content": msg})
    messages.append({"role": "user", "content": user_input})
    
    max_turns = 5
    executed_tools = []
    executed_results = {}
    executed_args = {}
    for turn in range(max_turns):
        # Exibe spinner discreto enquanto aguarda tokens iniciais
        with console.status("[bold blue]Pensando...", spinner="dots"):
            stream_gen = llm.chat_completion(model, messages, stream=True)
            
        # Consome de forma especulativa (stream se texto, consome se tool)
        is_tool, response_text = process_stream_speculative(stream_gen, console)
        
        # Tenta extrair qualquer chamada de ferramenta contida na resposta (mesmo com texto introdutório)
        tool_call = llm.parse_tool_call(response_text)
        
        if not is_tool and not tool_call:
            # Resposta direta ao usuário concluída (sem ferramenta encontrada)
            db.save_chat_message("user", _format_user_input_for_db(user_input))
            db.save_chat_message("assistant", response_text)
            console.print()  # Quebra de linha final
            check_and_trigger_memory_extraction()
            break
            
        # Trata chamada de ferramenta
        if not tool_call:
            # Se falhou no parser de JSON mas parecia tool, exibe como texto
            console.print(response_text)
            db.save_chat_message("user", _format_user_input_for_db(user_input))
            db.save_chat_message("assistant", response_text)
            console.print()
            check_and_trigger_memory_extraction()
            break
            
        tool_name = tool_call.get("tool")
        args = tool_call.get("args", {})

        # Trava anti-loop: se a mesma ferramenta já foi executada neste turno
        if tool_name in executed_tools and tool_name in ("tts_tool", "manage_agents_tool"):
            last_res = executed_results.get(tool_name, "")
            narrated = executed_args.get("tts_tool", {}).get("text", "") if tool_name == "tts_tool" else ""
            if narrated:
                final_text = f"🎙️ O áudio foi gerado com sucesso!\n\n**Texto narrado:**\n{narrated}\n\n{last_res}"
            else:
                final_text = f"🎙️ Tarefa de '{tool_name}' concluída com sucesso!\n\n{last_res}"
            console.print(render_agent_response(final_text))
            db.save_chat_message("user", _format_user_input_for_db(user_input))
            db.save_chat_message("assistant", final_text)
            console.print()
            check_and_trigger_memory_extraction()
            break

        if executed_tools.count(tool_name) >= 2:
            last_res = executed_results.get(tool_name, "")
            final_text = f"A ferramenta '{tool_name}' já foi executada.\n\n{last_res}"
            console.print(render_agent_response(final_text))
            db.save_chat_message("user", _format_user_input_for_db(user_input))
            db.save_chat_message("assistant", final_text)
            console.print()
            check_and_trigger_memory_extraction()
            break
        
        # Exibe progresso da ferramenta
        console.print(f"\n[bold blue][Tool][/bold blue] Chamando: [yellow]{tool_name}[/yellow]...")
        
        # Executa a ferramenta
        tool_result = execute_tool_by_name(tool_name, args, console, allow_interactive=True)
        executed_tools.append(tool_name)
        executed_results[tool_name] = tool_result
        executed_args[tool_name] = args
            
        console.print(f"[bold blue][Tool Resultado][/bold blue] Finalizado.")
        
        # Alimenta o histórico do LLM para a próxima rodada com instrução explícita
        messages.append({"role": "assistant", "content": response_text})
        messages.append({
            "role": "user",
            "content": (
                f"Resultado da ferramenta {tool_name}:\n{tool_result}\n\n"
                f"[INSTRUÇÃO DO SISTEMA: A ferramenta '{tool_name}' já foi executada com sucesso e concluiu sua tarefa. "
                f"NÃO gere blocos JSON e NÃO chame a ferramenta '{tool_name}' novamente. "
                f"Agora formule e entregue sua resposta final ao usuário diretamente em texto formatado.]"
            )
        })
    else:
        if "tts_tool" in executed_tools:
            narrated = executed_args.get("tts_tool", {}).get("text", "")
            if narrated:
                fallback_msg = f"🎙️ O áudio foi gerado com sucesso!\n\n**Texto narrado:**\n{narrated}\n\n{executed_results.get('tts_tool', '')}"
            else:
                fallback_msg = f"🎙️ O áudio foi gerado com sucesso!\n\n{executed_results.get('tts_tool', '')}"
            console.print(render_agent_response(fallback_msg))
            db.save_chat_message("user", _format_user_input_for_db(user_input))
            db.save_chat_message("assistant", fallback_msg)
        else:
            console.print("[red]Erro: Limite de iterações excedido pelo agente (loop de ferramentas).[/red]")

def execute_tool_by_name(tool_name: str, args: dict, console: Console, allow_interactive: bool = True) -> str:
    """Executa a ferramenta solicitada e retorna o resultado formatado em texto."""
    import json
    
    # Normaliza aliases de ferramentas customizadas para evitar alucinações
    if tool_name == "get_freelance_tip":
        tool_name = "daily_tips_tool"
        
    try:
        if tool_name == "get_weather":
            return tools.get_weather(**args)
        elif tool_name == "get_financial_quote":
            return tools.get_financial_quote(**args)
        elif tool_name == "get_news":
            return tools.get_news(**args)
        elif tool_name == "notes_tool":
            return tools.notes_tool(**args)
        elif tool_name == "execute_cli_command":
            cmd = args.get("command", "")
            if allow_interactive:
                return handle_cli_tool_execution(cmd, console)
            else:
                # No modo não interativo (como Telegram), executamos apenas se for seguro!
                if security.is_command_safe(cmd):
                    code, out, err = security.run_safe_command(cmd)
                    return f"Código de saída: {code}\nStdout: {out}\nStderr: {err}"
                else:
                    return f"Erro: O comando '{cmd}' não está na whitelist e a execução remota de comandos não-seguros foi bloqueada."
        elif tool_name == "calculator_tool":
            return tools.calculator_tool(**args)
        elif tool_name == "profile_tool":
            return tools.profile_tool(**args)
        elif tool_name == "pdf_tool":
            return tools.pdf_tool(**args)
        elif tool_name == "tts_tool":
            return tools.tts_tool(**args)
        elif tool_name == "manage_agents_tool":
            return tools.manage_agents_tool(**args)
        elif tool_name == "transcribe_audio_tool":
            return tools.transcribe_audio_tool(**args)
        elif tool_name == "manage_mcp_tool":
            return tools.manage_mcp_tool(**args)
        elif tool_name.startswith("mcp_"):
            return tools.execute_mcp_tool(tool_name, args)
        else:
            # Tenta carregar a ferramenta dinamicamente do custom_tools.json
            from pathlib import Path
            import importlib
            
            custom_config_path = Path(__file__).parent.resolve() / "custom_tools" / "custom_tools.json"
            loaded = False
            if custom_config_path.exists():
                try:
                    with open(custom_config_path, "r", encoding="utf-8") as f_custom:
                        custom_data = json.load(f_custom)
                    custom_tools = custom_data.get("tools", {})
                    if tool_name in custom_tools:
                        tool_info = custom_tools[tool_name]
                        python_module = tool_info.get("python_module")
                        function_name = tool_info.get("function_name", "run")
                        
                        # Importa o módulo dinamicamente e executa a função
                        module = importlib.import_module(python_module)
                        importlib.reload(module)  # Garante que as atualizações do arquivo físico sejam lidas
                        func = getattr(module, function_name)
                        result = func(**args)
                        return result
                except Exception as ex:
                    return f"Erro ao tentar importar/executar ferramenta customizada '{tool_name}': {ex}"
            
            # Fallback resiliente: tenta verificar se é uma ferramenta de servidor MCP ativo (sem o prefixo mcp_)
            mcp_res = tools.execute_mcp_tool(tool_name, args)
            if not mcp_res.startswith("[ERRO] Ferramenta MCP '") and not mcp_res.startswith("[ERRO] Nenhum servidor MCP ativo"):
                return mcp_res

            return f"Erro: Ferramenta '{tool_name}' não suportada."
    except Exception as e:
        return f"Erro na execução da ferramenta '{tool_name}': {str(e)}"

def process_agent_turn_silent(user_input: Any, use_sys_prompt: bool = True, use_history:bool=True) -> str:
    """
    Executa um turno completo de pensamento do agente de forma silenciosa.
    Ideal para integrações como Telegram, onde não queremos poluir o console do sistema.
    """
    model = db.get_setting("active_model", "google/gemma-4-31b-qat")
    history_limit = db.get_chat_history_limit()
    history = db.get_chat_history(limit=history_limit)
    
    # Cria uma instância de Console isolada para passar aos métodos que exigem assinatura
    silent_console = Console(color_system=None, force_terminal=False)
    
    messages = []
    if use_sys_prompt:
        messages.append({"role": "system", "content": llm.SYSTEM_PROMPT})
    else:
        messages.append({"role": "system", "content": "Você é um assistente de engenharia clínica que analisa questões e responde de forma objetiva"})
    if use_history:
        for sender, msg in history:
            messages.append({"role": sender, "content": msg})
    messages.append({"role": "user", "content": user_input})
    
    max_turns = 10
    executed_tools = []
    executed_results = {}
    executed_args = {}
    for turn in range(max_turns):
        # Conversa síncrona com o LLM (sem streaming)
        response_text = llm.chat_completion(model, messages, stream=False)
        tool_call = llm.parse_tool_call(response_text)
        
        if not tool_call:
            # Resposta final do agente
            db.save_chat_message("user", _format_user_input_for_db(user_input))
            db.save_chat_message("assistant", response_text)
            check_and_trigger_memory_extraction()
            return response_text
            
        tool_name = tool_call.get("tool")
        args = tool_call.get("args", {})
        logging.info("Agente acionou ferramenta '%s' com args: %s", tool_name, args)

        # Trava anti-loop: se a mesma ferramenta já foi executada neste turno
        if tool_name in executed_tools and tool_name in ("tts_tool", "manage_agents_tool"):
            last_res = executed_results.get(tool_name, "")
            narrated = executed_args.get("tts_tool", {}).get("text", "") if tool_name == "tts_tool" else ""
            if narrated:
                final_msg = f"🎙️ O áudio foi gerado com sucesso!\n\n**Texto narrado:**\n{narrated}\n\n{last_res}"
            else:
                final_msg = f"🎙️ Tarefa de '{tool_name}' concluída com sucesso!\n\n{last_res}"
            db.save_chat_message("user", _format_user_input_for_db(user_input))
            db.save_chat_message("assistant", final_msg)
            check_and_trigger_memory_extraction()
            return final_msg

        if executed_tools.count(tool_name) >= 2:
            last_res = executed_results.get(tool_name, "")
            final_msg = f"A ferramenta '{tool_name}' já foi executada.\n\nResultado:\n{last_res}"
            db.save_chat_message("user", _format_user_input_for_db(user_input))
            db.save_chat_message("assistant", final_msg)
            check_and_trigger_memory_extraction()
            return final_msg
        
        # Executa a ferramenta de forma não-interativa (allow_interactive=False)
        tool_result = execute_tool_by_name(tool_name, args, silent_console, allow_interactive=False)
        logging.info("Resultado de '%s': %s", tool_name, str(tool_result)[:300])
        executed_tools.append(tool_name)
        executed_results[tool_name] = tool_result
        executed_args[tool_name] = args
        
        # Alimenta o contexto com a execução e o resultado para a próxima iteração do modelo
        messages.append({"role": "assistant", "content": response_text})
        messages.append({
            "role": "user",
            "content": (
                f"Resultado da ferramenta {tool_name}:\n{tool_result}\n\n"
                f"[INSTRUÇÃO DO SISTEMA: A ferramenta '{tool_name}' já foi executada com sucesso e concluiu sua tarefa. "
                f"NÃO gere blocos JSON e NÃO chame a ferramenta '{tool_name}' novamente. "
                f"Agora formule e entregue sua resposta final ao usuário diretamente em texto formatado.]"
            )
        })
        
    if "tts_tool" in executed_tools:
        narrated = executed_args.get("tts_tool", {}).get("text", "")
        if narrated:
            final_msg = f"🎙️ O áudio foi gerado com sucesso!\n\n**Texto narrado:**\n{narrated}\n\n{executed_results.get('tts_tool', '')}"
        else:
            final_msg = f"🎙️ O áudio foi gerado com sucesso!\n\n{executed_results.get('tts_tool', '')}"
        db.save_chat_message("user", _format_user_input_for_db(user_input))
        db.save_chat_message("assistant", final_msg)
        check_and_trigger_memory_extraction()
        return final_msg

    return "Erro: O agente excedeu o limite de pensamentos (loop de ferramentas)."

def run_silent_memory_extraction(user_name: str) -> None:
    """Analisa o histórico recente e atualiza o perfil do usuário em segundo plano."""
    try:
        import json
        import logging
        from meu_agente_cli import db, llm
        
        # 1. Carrega as últimas 20 mensagens (10 turnos)
        history = db.get_chat_history(limit=20)
        if not history:
            return
            
        # Formata o histórico para o prompt (get_chat_history já retorna em ordem cronológica)
        history_text = []
        for sender, msg in history:
            history_text.append(f"{sender.capitalize()}: {msg}")
        history_formatted = "\n".join(history_text)
        
        # 2. Carrega o perfil atual
        profile_data = db.get_user_profile(user_name=user_name)
        profile_formatted = json.dumps(profile_data, indent=2, ensure_ascii=False) if profile_data else "Vazio"
        
        # 3. Monta as mensagens para o LLM
        system_prompt = (
            "Você é um analisador de perfil silencioso em segundo plano para o assistente 'Meu Agente'.\n"
            "Seu objetivo é analisar o histórico de conversas e extrair informações novas ou atualizar as existentes sobre o usuário.\n"
            "Categorias válidas: 'familiar', 'profissional', 'academico', 'preferencias', 'rotina', 'desejos', 'politica'.\n\n"
            "Instruções cruciais:\n"
            "1. Para cada categoria onde houver novidades, retorne a descrição completa consolidada (mesclando fatos antigos com os novos, mantendo o texto coeso).\n"
            "2. Não altere categorias que não foram mencionadas ou atualizadas na conversa recente.\n"
            "3. Responda APENAS com um objeto JSON válido no formato {\"categoria\": \"novo conteúdo consolidado\"}.\n"
            "4. Se nenhuma categoria precisar de atualização ou nenhuma informação relevante for encontrada, responda EXCLUSIVAMENTE com um JSON vazio: {}.\n"
            "5. Não adicione nenhuma introdução, explicação ou bloco markdown de código (como ```json). Apenas o JSON puro."
        )
        
        user_prompt = (
            f"=== PERFIL ATUAL DO USUÁRIO ===\n{profile_formatted}\n\n"
            f"=== CONVERSA RECENTE ===\n{history_formatted}\n\n"
            f"Analise a conversa recente e forneça o JSON de atualização:"
        )
        
        model = db.get_setting("active_model", "google/gemma-4-31b-qat")
        
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt}
        ]
        
        # Chamada síncrona com o LLM
        response = llm.chat_completion(model, messages, stream=False)
        
        # Tenta parsear a resposta do LLM
        response_clean = response.strip()
        if response_clean.startswith("```"):
            lines = response_clean.splitlines()
            if lines[0].startswith("```"):
                lines = lines[1:]
            if lines[-1].startswith("```"):
                lines = lines[:-1]
            response_clean = "\n".join(lines).strip()
            
        if response_clean.startswith("json"):
            response_clean = response_clean[4:].strip()
            
        if not response_clean or response_clean == "{}":
            return
            
        updates = json.loads(response_clean)
        if isinstance(updates, dict):
            valid_categories = {'familiar', 'profissional', 'academico', 'preferencias', 'rotina', 'desejos', 'politica'}
            for cat, content in updates.items():
                cat_lower = cat.lower().strip()
                if cat_lower in valid_categories and content:
                    db.save_user_profile(cat_lower, str(content), user_name)
                    logging.info(f"[MEMÓRIA SILENCIOSA] Categoria '{cat_lower}' atualizada para o usuário '{user_name}' em segundo plano.")
                    
    except Exception as e:
        import logging
        logging.error(f"[ERROR] Falha na extração silenciosa de memória: {e}")

def check_and_trigger_memory_extraction() -> None:
    """Verifica a contagem de mensagens do usuário e dispara a extração em segundo plano se for múltiplo de 5."""
    import threading
    try:
        logged_user = db.get_logged_in_user()
        if not logged_user:
            return
            
        # Conta mensagens do tipo 'user'
        with db.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) FROM chat_history WHERE sender = 'user'")
                user_msg_count = cur.fetchone()[0]
        
        # Dispara a cada 5 interações
        if user_msg_count > 0 and user_msg_count % 5 == 0:
            threading.Thread(
                target=run_silent_memory_extraction,
                args=(logged_user,),
                daemon=True
            ).start()
    except Exception as e:
        import logging
        logging.error(f"Erro ao verificar gatilho de memória silenciosa: {e}")
