import asyncio
import logging
import threading
import sys
import meu_agente_cli.db as db
import meu_agente_cli.llm as llm

# Controle de ciclo de vida do agendador (thread-safe)
_scheduler_running = False
_scheduler_lock = threading.Lock()
_scheduler_thread = None


def _run_subagent_loop_sync(task_prompt: str) -> str:
    """
    Executa um subagente de forma síncrona e não-interativa (headless).
    Executado via asyncio.to_thread para não bloquear o event loop do agendador.
    """
    model = db.get_setting("active_model", "google/gemma-4-31b-qat")
    messages = [
        {"role": "system", "content": llm.SYSTEM_PROMPT},
        {"role": "user", "content": task_prompt}
    ]

    log_output = [f"--- Início da execução do subagente ({db.now_brt().strftime('%Y-%m-%d %H:%M:%S')} BRT) ---"]
    log_output.append(f"Prompt da Tarefa: {task_prompt}")

    usage_tokens = llm.set_usage_context(source="cron")
    try:
        for iteration in range(5):
            response = llm.chat_completion(model, messages, stream=False)
            log_output.append(f"[LLM Pensamento {iteration + 1}]: {response}")

            tool_call = llm.parse_tool_call(response)
            if not tool_call:
                log_output.append(f"[Resposta Final do Subagente]: {response}")
                break

            tool_name = tool_call.get("tool")
            args = tool_call.get("args", {})
            log_output.append(f"[Executando Ferramenta]: {tool_name} com args {args}")

            try:
                from meu_agente_cli.agent import execute_tool_by_name
                from rich.console import Console
                dummy_console = Console(color_system=None, force_terminal=False)
                result = execute_tool_by_name(tool_name, args, dummy_console, allow_interactive=False)
            except Exception as e:
                result = f"Erro na execução da ferramenta '{tool_name}': {str(e)}"

            log_output.append(f"[Resultado da Ferramenta]: {result}")
            messages.append({"role": "assistant", "content": response})
            messages.append({"role": "user", "content": f"Resultado da ferramenta {tool_name}: {result}"})
    finally:
        llm.reset_usage_context(usage_tokens)

    log_output.append(f"--- Fim da execução ({db.now_brt().strftime('%Y-%m-%d %H:%M:%S')} BRT) ---")
    return "\n".join(log_output)


async def run_subagent_loop(task_prompt: str) -> str:
    """Wrapper assíncrono não-bloqueante para o loop de subagente."""
    return await asyncio.to_thread(_run_subagent_loop_sync, task_prompt)


async def check_and_run_jobs():
    """
    Reivindica atomicamente cron jobs vencidos no banco (FOR UPDATE SKIP LOCKED)
    em horário de Brasília e agenda sua execução sem bloquear o loop principal.
    """
    now = db.now_brt()
    due_jobs = await asyncio.to_thread(db.claim_due_cron_jobs, now)

    for job in due_jobs:
        asyncio.create_task(run_and_log_job(job["id"], job["name"], job["task_prompt"]))


async def run_and_log_job(job_id: int, name: str, prompt: str):
    """
    Executa a tarefa do subagente e grava o resultado na tabela dedicada `cron_job_logs`
    (sem poluir as notas pessoais do usuário).
    """
    logging.info("Cron: Iniciando execução do subagente '%s' (ID Cron: %s)", name, job_id)
    try:
        log = await run_subagent_loop(prompt)
        await asyncio.to_thread(db.add_cron_job_log, job_id, name, log, "success")
        logging.info("Cron: Subagente '%s' (ID Cron: %s) executado com sucesso.", name, job_id)
        print(f"\n[CRON] Subagente '{name}' executado com sucesso! Log salvo em cron_job_logs.\n> ", end="", file=sys.stderr)
    except Exception as e:
        await asyncio.to_thread(db.add_cron_job_log, job_id, name, str(e), "error")
        logging.exception("Cron: Subagente '%s' (ID Cron: %s) falhou", name, job_id)
        print(f"\n[CRON ERROR] Subagente '{name}' falhou: {e}\n> ", end="", file=sys.stderr)


async def scheduler_loop():
    """Loop principal do agendador rodando a cada 10 segundos."""
    global _scheduler_running
    _scheduler_running = True
    while _scheduler_running:
        try:
            await check_and_run_jobs()
        except Exception as e:
            logging.exception("Cron: Erro fatal no loop de agendamento")
            print(f"[CRON FATAL] Erro no loop de agendamento: {e}", file=sys.stderr)
        await asyncio.sleep(10)


def start_scheduler():
    """Inicia o agendador em uma thread dedicada com seu próprio event loop (idempotente)."""
    global _scheduler_thread
    with _scheduler_lock:
        if _scheduler_thread is not None and _scheduler_thread.is_alive():
            return
        logging.info("Cron: Iniciando o agendador de tarefas em segundo plano...")

        def run_in_thread():
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            try:
                loop.run_until_complete(scheduler_loop())
            finally:
                loop.close()

        _scheduler_thread = threading.Thread(target=run_in_thread, daemon=True, name="AgenteCronScheduler")
        _scheduler_thread.start()


def stop_scheduler():
    global _scheduler_running
    _scheduler_running = False
