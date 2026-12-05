import sys
import logging
import os
import re
import time
import json
from datetime import datetime
from typing import Optional, List, Dict, Any
import subprocess
import telebot
from rich.console import Console
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton

# Adiciona o diretório raiz ao path para importação
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from meu_agente_cli import config, db, agent, tools
from meu_agente_cli.main import handle_slash_command, initialize_components

# Carrega credenciais do Telegram (não requer banco de dados durante a importação)
token = config.get_telegram_bot_token()
authorized_ids = config.get_telegram_authorized_user_ids()

if not token:
    if __name__ == "__main__":
        print("[ERRO] Token do Telegram não encontrado! Configure a variável TELEGRAM_BOT_TOKEN no .env ou config.json.")
        sys.exit(1)
    token = "123456:dummy_token_for_import_validation"

bot = telebot.TeleBot(token)

pending_transcriptions = {}  # {chat_id: {"text": str, "audio_path": str}}
user_states = {}  # {chat_id: str}

TELEGRAM_INSTRUCTION = (
    "\n\n[INSTRUÇÃO DO SISTEMA: Você está respondendo via Telegram. Se for responder diretamente "
    "ao usuário em texto, formate com listas limpas, quebras de linhas duplas e emojis, sem tabelas ASCII "
    "ou caixas unicode complexas. Se você precisar acionar uma ferramenta (como google_calendar_tool, gmail_tool, mcp_crm_list_tasks, mcp_crm_list_clients, tts_tool, etc.), "
    "responda EXCLUSIVAMENTE com o bloco JSON da ferramenta, sem texto adicional de conversa. "
    "NUNCA invente, presuma ou responda sobre compromissos ou eventos da agenda sem antes ter acionado o JSON da google_calendar_tool e analisado os dados reais retornados! "
    "NUNCA invente, presuma ou responda sobre e-mails sem antes ter acionado o JSON da gmail_tool! "
    "NUNCA invente, presuma ou liste tarefas, clientes ou dados do CRM em texto sem antes ter acionado a respectiva ferramenta MCP (ex: mcp_crm_list_tasks)! "
    "NUNCA simule em texto mensagens que afirmam que um áudio foi gerado sem ter acionado o JSON da tts_tool! "
)


def is_authorized(message) -> bool:
    """Verifica se o chat ID remetente está na lista de usuários autorizados."""
    if not authorized_ids:
        # Por padrão de segurança reforçada, se a lista estiver vazia, bloqueia tudo
        return False
    return message.chat.id in authorized_ids

def is_logged_in(message=None) -> bool:
    """Compatibilidade: autenticação gerida por Chat ID e usuário padrão."""
    return True

def strip_ansi(text: str) -> str:
    """Remove códigos de cores ANSI do console do Rich."""
    ansi_escape = re.compile(r'\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])')
    return ansi_escape.sub('', text)

def format_help_telegram() -> str:
    return (
        "🛡️ *Meu Agente CLI - Comandos Disponíveis:*\n\n"
        "• `/help` - Mostra esta lista de ajuda.\n"
        "• `/agent` - Gerencia e alterna agentes especialistas (ex: `/agent estudo`, `/agent geral`).\n"
        "• `/mcp` - Lista servidores MCP conectados (ex: CRM, Finanças).\n"
        "• `/status` - Mostra conexões e estado atual de segurança.\n"
        "• `/clear` - Limpa o histórico de conversa com o agente.\n"
        "• `/history <limite>` - Exibe ou altera o tamanho do histórico.\n"
        "• `/models` - Lista e altera os modelos de LLM (locais ou externos).\n"
        "• `/safe` - Ativa o Modo Seguro.\n"
        "• `/notes` - Lista todas as anotações salvas.\n"
        "• `/cron` - Lista tarefas agendadas em segundo plano.\n"
        "• `/reunioes` - Lista reuniões e transcrições de áudio salvas.\n"
        "  └─ _Visualizar:_ `/reunioes <id>` para ver os detalhes completos.\n"
        "• `/transcrever` - Lista arquivos de áudio em `uploads/` para transcrição.\n"
        "  └─ _Transcrever:_ `/transcrever <nome_do_arquivo>` para iniciar.\n"
        "• `/backup <senha>` - Cria uma cópia de segurança criptografada do banco.\n\n"
        "💡 *Recursos Inteligentes do Bot:*\n"
        "• 🎙️ *Áudios de Voz:* Envie áudios para transcrição automática e processamento pelo agente.\n"
        "• 📸 *Fotos e Comprovantes:* Envie imagens para leitura multimodal e registro via ferramentas MCP.\n"
        "• 📄 *Documentos:* Envie PDF, DOCX, XLSX, CSV ou TXT para análise inteligente.\n"
    )

def format_notes_telegram() -> str:
    notes = db.list_all_user_notes()
    if not notes:
        return "📝 *Memória de Longo Prazo*\n\nNenhuma anotação salva."
        
    linhas = ["📝 *Suas Notas Salvas (Memória de Longo Prazo):*\n"]
    for nid, content, dt in notes:
        dt_str = dt.strftime("%d/%m/%Y %H:%M")
        display_content = content[:200] + "..." if len(content) > 200 else content
        linhas.append(f"• *#{nid}* ({dt_str}):\n  _{display_content}_")
        
    linhas.append("\n_Use o chat normal para fazer perguntas sobre suas notas ou pesquisar por elas._")
    return "\n".join(linhas)

def format_cron_telegram() -> str:
    jobs = db.get_active_cron_jobs()
    if not jobs:
        return "🤖 *Subagentes Agendados (Cron Jobs)*\n\nNenhuma tarefa agendada ativa."
        
    linhas = ["🤖 *Subagentes Agendados (Cron Jobs):*\n"]
    for j in jobs:
        last_str = j["last_run"].strftime("%d/%m/%Y %H:%M") if j["last_run"] else "Nunca"
        next_str = j["next_run"].strftime("%d/%m/%Y %H:%M") if j["next_run"] else "N/A"
        p_desc = j["task_prompt"][:100] + "..." if len(j["task_prompt"]) > 100 else j["task_prompt"]
        
        linhas.append(
            f"• *#{j['id']} - {j['name']}*\n"
            f"  📅 *Cron:* `{j['cron_expression']}`\n"
            f"  🔔 *Próximo Disparo:* `{next_str}` | *Último:* `{last_str}`\n"
            f"  💬 *Prompt:* _{p_desc}_"
        )
        
    return "\n\n".join(linhas)

def format_markdown_for_telegram(text: str) -> str:
    """
    Converte markdown padrão da LLM para o formato aceito pelo Telegram Markdown (v1).
    - Substitui '**' por '*' para negrito, preservando blocos de código.
    """
    if not text:
        return text
        
    code_blocks = []
    def replace_code_block(match):
        code_blocks.append(match.group(0))
        return f"__CODE_BLOCK_{len(code_blocks)-1}__"
        
    # Regex para capturar blocos de código ```...``` e `...`
    text_temp = re.sub(r'```[\s\S]*?```|`.*?`', replace_code_block, text)
    
    # Converte negrito de '**' para '*'
    text_temp = text_temp.replace('**', '*')
    
    # Restaura blocos de código
    for i, block in enumerate(code_blocks):
        text_temp = text_temp.replace(f"__CODE_BLOCK_{i}__", block)
        
    return text_temp

def send_telegram_chunk(chat_id: int, chunk: str, reply_to_message_id: Optional[int] = None):
    """Envia um bloco de mensagem para o Telegram, tentando markdown primeiro e caindo para texto puro se falhar."""
    try:
        formatted_text = format_markdown_for_telegram(chunk)
        bot.send_message(chat_id, formatted_text, parse_mode="Markdown", reply_to_message_id=reply_to_message_id)
    except Exception as e:
        logging.warning("Falha ao renderizar Markdown no Telegram: %s", e)
        try:
            bot.send_message(chat_id, chunk, reply_to_message_id=reply_to_message_id)
        except Exception as e_fallback:
            logging.error("Falha crítica ao enviar mensagem: %s", e_fallback)

def reply_formatted(message, text: str):
    """
    Envia a resposta para o Telegram.
    Divide o texto em blocos de até 3900 caracteres para respeitar o limite de 4096 da API do Telegram.
    """
    if not text:
        return
    try:
        from telebot.util import smart_split
        chunks = smart_split(text, chars_per_string=3900)
    except Exception:
        chunks = [text[i:i+3900] for i in range(0, len(text), 3900)]

    for i, chunk in enumerate(chunks):
        reply_id = message.message_id if i == 0 else None
        send_telegram_chunk(message.chat.id, chunk, reply_to_message_id=reply_id)

@bot.message_handler(func=lambda msg: True)
def handle_incoming_message(message):
    sender_username = message.from_user.username or "SemUsername"
    logging.info("Mensagem recebida de @%s (ID: %s): '%s'", sender_username, message.chat.id, message.text)
    
    if not is_authorized(message):
        logging.warning("Tentativa de acesso não autorizada de Chat ID: %s (@%s)", message.chat.id, sender_username)
        bot.reply_to(message, "Acesso negado. Este bot do agente é privado.")
        return
        
    text = message.text.strip()
    if not text:
        return
        
    # Verifica se o usuário estava aguardando enviar instrução personalizada para áudio
    if user_states.get(message.chat.id) == "waiting_for_custom_instruction":
        process_custom_audio_instruction(message, text)
        return
        
    # Tratamento de Comandos Especiais com Barra
    if text.startswith("/"):
        if text in ["/exit", "/quit"]:
            bot.reply_to(message, "Comandos de finalização (/exit, /quit) são desativados via chat remoto.")
            return
            
        parts = text.split()
        cmd = parts[0].lower()
        
        bot.send_chat_action(message.chat.id, 'typing')
        
        # Filtros e roteamentos personalizados para exibir layouts bonitos no celular
        try:
            if cmd == "/help" or cmd == "/start":
                bot.reply_to(message, format_help_telegram(), parse_mode="Markdown")
                return
            elif cmd == "/notes":
                bot.reply_to(message, format_notes_telegram(), parse_mode="Markdown")
                return
            elif cmd == "/cron" and len(parts) == 1:
                bot.reply_to(message, format_cron_telegram(), parse_mode="Markdown")
                return
            elif cmd == "/reunioes":
                handle_reunioes_command(message, parts)
                return
            elif cmd == "/transcrever":
                handle_transcrever_command(message, parts)
                return
            elif cmd == "/models":
                handle_models_command(message, parts)
                return
            elif cmd == "/agent":
                handle_agent_command_telegram(message, parts)
                return

            # Bloqueia comandos interativos de console (getpass/Prompt.ask) para não travar a thread do bot
            interactive_blocked = (
                cmd in ("/unsafe", "/restore", "/web", "/dashboard", "/broma", "/hermes")
                or (cmd == "/backup" and len(parts) < 2)
                or (cmd == "/cron" and len(parts) > 1 and parts[1].lower() in ("add", "delete"))
                or (cmd == "/mcp" and len(parts) > 1 and parts[1].lower() in ("delete", "del", "remove"))
                or (cmd == "/mcp" and len(parts) > 1 and parts[1].lower() in ("add", "save", "set") and len(parts) < 4)
            )
            if interactive_blocked:
                bot.reply_to(
                    message,
                    "⚠️ Este comando requer confirmação interativa no terminal local ou parâmetros completos.\n"
                    "Exemplos remotos suportados:\n"
                    "• `/backup <senha>`\n"
                    "• `/mcp add <nome> <url> [api_key]`\n"
                    "• Ou peça em linguagem natural ao agente (ex: _agende uma tarefa cron..._).",
                    parse_mode="Markdown"
                )
                return

            # Caso contrário, cai no fallback de capturar o console Rich do terminal
            from meu_agente_cli.main import console
            
            with console.capture() as capture:
                handle_slash_command(text)
                
            output = capture.get()
            clean_output = strip_ansi(output).strip()
            
            if not clean_output:
                clean_output = "Comando executado sem retorno textual."
                
            # Formata tabelas ou desenhos unicode em monospace no Telegram
            if any(char in clean_output for char in ["┏", "┃", "─", "┼", "│", "┌", "╭", "╰"]):
                if len(clean_output) > 4000:
                    clean_output = clean_output[:3900] + "\n... (saída longa truncada)"
                bot.reply_to(message, f"```\n{clean_output}\n```", parse_mode="Markdown")
            else:
                if len(clean_output) > 4000:
                    clean_output = clean_output[:3900] + "\n... (saída longa truncada)"
                bot.reply_to(message, clean_output)
        except Exception as e:
            logging.exception("Erro ao executar comando: %s", text)
            bot.reply_to(message, f"Erro ao executar comando: {e}")
            
    else:
        # Conversa normal com o Agente (Pensamento + Execução Silenciosa de Ferramentas)
        bot.send_chat_action(message.chat.id, 'typing')
        

        try:
            telegram_prompt = f"{text}{TELEGRAM_INSTRUCTION}"
            response = agent.process_agent_turn_silent(telegram_prompt)
            reply_formatted(message, response)
            
            # Envia áudio sintetizado se tiver sido gerado nesta rodada
            check_and_send_generated_audio(message, response)
        except Exception as e:
            logging.exception("Erro no processamento da conversa para a mensagem: %s", text)
            bot.reply_to(message, f"Erro no processamento da conversa: {e}")

def handle_agent_command_telegram(message, parts: list):
    """Trata o comando /agent com exibição formatada e botões inline para troca rápida."""
    if len(parts) == 1 or (len(parts) > 1 and parts[1].lower() in ["list", "ls"]):
        agents = db.list_agents()
        active_slug = db.get_active_agent_slug()
        lines = ["🤖 *Central de Agentes Especialistas:*\n"]
        markup = InlineKeyboardMarkup()
        
        for a in agents:
            is_active = a["slug"] == active_slug
            status_tag = " `[ATIVO ⭐]`" if is_active else ""
            lines.append(f"• {a['icon']} *{a['name']}* (`{a['slug']}`){status_tag}\n  _{a['description']}_\n")
            btn_text = f"{'⭐ ' if is_active else ''}{a['icon']} Ativar {a['name']}"
            markup.add(InlineKeyboardButton(btn_text, callback_data=f"agent_switch:{a['slug']}"))
            
        lines.append("Toque no botão do agente desejado ou digite `/agent use <slug>`.")
        bot.reply_to(message, "\n".join(lines), parse_mode="Markdown", reply_markup=markup)
        return

    # /agent use <slug> ou /agent <slug>
    target_slug = parts[2].lower().strip() if parts[1].lower() in ["use", "switch"] and len(parts) > 2 else parts[1].lower().strip()
    target_agent = db.get_agent(target_slug)
    if not target_agent:
        bot.reply_to(message, f"❌ Agente `{target_slug}` não encontrado. Use `/agent` para listar.")
        return

    if db.set_active_agent_slug(target_slug):
        bot.reply_to(
            message,
            f"✅ *Agente ativo alterado com sucesso!*\n\n"
            f"• *Nome:* {target_agent['icon']} *{target_agent['name']}*\n"
            f"• *Identificador:* `{target_agent['slug']}`\n"
            f"• *Descrição:* _{target_agent['description']}_\n\n"
            f"_Suas próximas mensagens serão processadas pelas diretrizes deste agente._",
            parse_mode="Markdown"
        )
    else:
        bot.reply_to(message, "❌ Erro ao trocar de agente no banco de dados.")

def check_and_send_generated_audio(message, response_text: str):
    """Detecta áudio gerado recentemente por TTS ou menções a arquivos .mp3 e envia diretamente no Telegram."""
    try:
        from meu_agente_cli import tts
        last_audio = tts.pop_last_generated_audio()
        if last_audio and os.path.exists(last_audio):
            try:
                bot.send_chat_action(message.chat.id, 'upload_audio')
                with open(last_audio, "rb") as f_audio:
                    bot.send_audio(
                        message.chat.id,
                        f_audio,
                        caption=f"🎙️ *Áudio narrado:* `{os.path.basename(last_audio)}`",
                        parse_mode="Markdown"
                    )
                return
            except Exception as ex:
                logging.error("Erro ao enviar áudio pelo Telegram: %s", ex)
    except Exception as e_tts:
        logging.error("Erro ao obter pop_last_generated_audio: %s", e_tts)

    if not response_text:
        return
    import re
    from pathlib import Path
    matches = re.findall(r'(/[^\s\'"<>]+?\.mp3|[A-Za-z]:\\[^\s\'"<>]+?\.mp3|uploads[^\s\'"<>]+?\.mp3)', response_text)
    for match in matches:
        clean_match = match.strip().rstrip(".,;:")
        p = Path(clean_match)
        if not p.is_file():
            # Tenta resolver relativo ao container /app ou raiz do projeto
            p_alt = Path("/app") / clean_match.lstrip("/")
            if p_alt.is_file():
                p = p_alt
        if p.is_file():
            try:
                bot.send_chat_action(message.chat.id, 'upload_audio')
                with open(p, "rb") as f_audio:
                    bot.send_audio(
                        message.chat.id,
                        f_audio,
                        caption=f"🎙️ *Áudio sintetizado:* `{p.name}`",
                        parse_mode="Markdown"
                    )
            except Exception as ex:
                logging.error("Erro ao enviar arquivo MP3 pelo Telegram: %s", ex)

@bot.callback_query_handler(func=lambda call: call.data.startswith("agent_switch:"))
def handle_agent_switch_callback(call):
    slug = call.data.split(":", 1)[1]
    target_agent = db.get_agent(slug)
    if target_agent and db.set_active_agent_slug(slug):
        bot.answer_callback_query(call.id, f"Agente alterado para {target_agent['name']}!")
        bot.send_message(
            call.message.chat.id,
            f"✅ Agente ativo alterado para {target_agent['icon']} *{target_agent['name']}* (`{slug}`)",
            parse_mode="Markdown"
        )
    else:
        bot.answer_callback_query(call.id, "Erro ao alternar agente.")

def escape_markdown(text: str) -> str:
    """Escapa caracteres especiais do Markdown V1 do Telegram para evitar quebras de parser."""
    if not text:
        return text
    for char in ['_', '*', '`']:
        text = text.replace(char, f"\\{char}")
    return text

# Helper functions for Audio processing & History
def process_custom_audio_instruction(message, instruction):
    chat_id = message.chat.id
    user_states.pop(chat_id, None)  # Limpa o estado
    
    trans_data = pending_transcriptions.get(chat_id)
    if not trans_data:
        bot.reply_to(message, "⚠️ Nenhuma transcrição ativa encontrada. Envie o áudio novamente.")
        return
        
    transcription = trans_data["text"]
    audio_path = trans_data["audio_path"]
    
    bot.send_chat_action(chat_id, 'typing')
    bot.reply_to(message, "✍️ Processando transcrição com sua instrução personalizada...")
    
    try:
        prompt = (
            f"Processar a seguinte transcrição de áudio seguindo a instrução: {instruction}\n\n"
            f"Transcrição:\n{transcription}"
            f"{TELEGRAM_INSTRUCTION}"
        )
        response = agent.process_agent_turn_silent(prompt)
        
        # Salva permanentemente no banco
        db.save_audio_transcription(chat_id, audio_path, transcription, f"Instrução personalizada: {instruction}", response)
        
        reply_formatted(message, response)
        check_and_send_generated_audio(message, response)
        # Limpa transcrição temporária
        pending_transcriptions.pop(chat_id, None)
    except Exception as e:
        bot.reply_to(message, f"❌ Erro ao processar áudio: {e}")

def handle_transcrever_command(message, parts):
    chat_id = message.chat.id
    uploads_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "uploads"))
    os.makedirs(uploads_dir, exist_ok=True)
    
    allowed_exts = {".mp3", ".wav", ".m4a", ".ogg", ".oga", ".aac", ".flac", ".wma"}
    
    # Lista arquivos
    files = []
    if os.path.exists(uploads_dir):
        files = [f for f in os.listdir(uploads_dir) if os.path.isfile(os.path.join(uploads_dir, f)) and os.path.splitext(f)[1].lower() in allowed_exts]
        
    if len(parts) == 1:
        if not files:
            bot.reply_to(
                message,
                "📂 *Pasta de uploads vazia*\n\n"
                "Nenhum arquivo de áudio foi encontrado no diretório `uploads/`.\n"
                "Coloque arquivos de áudio manualmente no servidor e digite `/transcrever <nome_do_arquivo>`.",
                parse_mode="Markdown"
            )
            return
            
        linhas = ["📂 *Arquivos de áudio disponíveis para transcrição:*"]
        for f in files:
            linhas.append(f"• `{f}`")
        linhas.append("\n💡 Digite `/transcrever <nome_do_arquivo>` para iniciar o processamento.")
        bot.reply_to(message, "\n".join(linhas), parse_mode="Markdown")
        return
        
    # Processamento do arquivo especificado
    filename = " ".join(parts[1:])  # Para o caso do nome ter espaços
    file_path = os.path.join(uploads_dir, filename)
    
    if not os.path.exists(file_path):
        bot.reply_to(message, f"❌ O arquivo `{filename}` não foi encontrado em `uploads/`.")
        return
        
    bot.send_chat_action(chat_id, 'record_audio')
    bot.reply_to(message, f"📥 Iniciando o processamento do arquivo `{filename}`... Isso pode levar alguns minutos dependendo do tamanho.")
    
    try:
        # Cria diretório de histórico
        archive_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "uploads", "archive", "audio"))
        os.makedirs(archive_dir, exist_ok=True)
        
        timestamp = int(time.time())
        ext = os.path.splitext(filename)[1]
        
        original_filename = f"{timestamp}_{filename}"
        original_filepath = os.path.join(archive_dir, original_filename)
        
        wav_filename = f"{timestamp}_{os.path.splitext(filename)[0]}.wav"
        wav_filepath = os.path.join(archive_dir, wav_filename)
        
        # Copia o arquivo original para a pasta de histórico
        import shutil
        shutil.copy(file_path, original_filepath)
        
        # Converte para WAV com ffmpeg
        cmd = ["ffmpeg", "-y", "-i", original_filepath, "-acodec", "pcm_s16le", "-ac", "1", "-ar", "16000", wav_filepath]
        result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        
        if result.returncode != 0:
            error_msg = result.stderr.decode('utf-8', errors='ignore')
            print(f"[ERROR] Falha na conversão de áudio pelo ffmpeg: {error_msg}")
            bot.reply_to(message, f"❌ Erro ao converter o arquivo `{filename}` para WAV. Verifique o formato.")
            return
            
        # Faz a transcrição
        from meu_agente_cli.speech_to_text import transcrever_arquivo_audio
        
        bot.send_chat_action(chat_id, 'typing')
        transcription = transcrever_arquivo_audio(wav_filepath)
        
        if not transcription.strip() or transcription.startswith("["):
            bot.reply_to(message, f"⚠️ Não consegui extrair palavras compreensíveis do arquivo `{filename}`.\n\nRetorno: {transcription or 'Áudio em silêncio'}")
            return
            
        # Salva no estado temporário
        pending_transcriptions[chat_id] = {
            "text": transcription,
            "audio_path": wav_filepath
        }
        
        # Monta teclado inline
        markup = InlineKeyboardMarkup()
        btn_simple = InlineKeyboardButton("📝 Resumo Simples", callback_data="audio_action:simple")
        btn_detailed = InlineKeyboardButton("📌 Pontos & Plano de Ação", callback_data="audio_action:detailed")
        btn_custom = InlineKeyboardButton("✍️ Outra Instrução...", callback_data="audio_action:custom")
        
        markup.row(btn_simple, btn_detailed)
        markup.row(btn_custom)
        
        # Resposta
        transcription_escaped = escape_markdown(transcription[:1500])
        msg_text = (
            f"🎙️ *Áudio Transcrito com Sucesso (`{filename}`):*\n\n"
            f"_\"{transcription_escaped}... (exibindo primeiros 1500 caracteres)\"_\n\n"
            f"Escolha o que deseja fazer com esta transcrição:"
        )
        try:
            bot.reply_to(message, msg_text, reply_markup=markup, parse_mode="Markdown")
        except Exception as e:
            print(f"[Warning] Falha ao renderizar Markdown em /transcrever response: {e}")
            try:
                msg_text_plain = (
                    f"🎙️ Áudio Transcrito com Sucesso ({filename}):\n\n"
                    f"\"{transcription[:1500]}... (exibindo primeiros 1500 caracteres)\"\n\n"
                    f"Escolha o que deseja fazer com esta transcrição:"
                )
                bot.reply_to(message, msg_text_plain, reply_markup=markup)
            except Exception as e_fallback:
                print(f"[ERROR] Falha crítica ao enviar resposta de transcrição: {e_fallback}")
        
    except Exception as e:
        print(f"[ERROR] Falha geral ao transcrever arquivo manual: {e}")
        bot.reply_to(message, f"❌ Erro no processamento do arquivo de áudio: {e}")

def handle_models_command(message, parts):
    chat_id = message.chat.id
    
    if len(parts) == 1:
        llm_provider = db.get_setting("llm_provider", "lm_studio")
        active_model = db.get_setting("active_model", "Nenhum")
        backup_cfg = db.get_backup_llm_config()
        
        b_status = "✅ *ATIVADO*" if (backup_cfg["enabled"] and backup_cfg["provider"]) else "❌ *DESATIVADO*"
        b_desc = f" ({backup_cfg['provider'].upper()} - `{backup_cfg['model']}`)" if (backup_cfg["enabled"] and backup_cfg["provider"]) else ""
        
        linhas = [
            "🤖 *Configuração do Modelo de Linguagem (LLM)*",
            f"• Provedor Principal: *{llm_provider.upper()}*",
            f"• Modelo Principal: *{active_model}*",
            f"• LLM de Backup: {b_status}{b_desc}\n",
            "💡 *Configurar LLM Principal:*",
            "• `/models lm_studio [modelo]`",
            "• `/models <openai|gemini|claude|deepseek|qwen|kimi> <API_KEY> [modelo]`",
            "• `/models custom <API_KEY> <URL_BASE> <modelo>`\n",
            "🛡️ *Configurar LLM de Backup (Failover):*",
            "• `/models backup <provedor> <API_KEY> [modelo]`",
            "• `/models backup off` (desativa failover)",
            "• `/models backup on` (ativa failover)",
            "• `/models test` (testa conexão do Principal e Backup)"
        ]
        bot.reply_to(message, "\n".join(linhas), parse_mode="Markdown")
        return
        
    provider = parts[1].lower()
    
    if provider == "test":
        from meu_agente_cli import llm
        p_prov = db.get_setting("llm_provider", "lm_studio").upper()
        p_ok = llm.test_provider_connection("primary")
        p_txt = "✅ Conectado" if p_ok else "❌ Desconectado / Falha"
        
        b_cfg = db.get_backup_llm_config()
        if b_cfg["provider"]:
            b_ok = llm.test_backup_provider_connection()
            b_txt = "✅ Conectado" if b_ok else "❌ Desconectado / Falha"
            b_str = f"• Backup ({b_cfg['provider'].upper()}): {b_txt}"
        else:
            b_str = "• Backup: Nenhum configurado"
            
        bot.reply_to(message, f"📡 *Status das Conexões LLM:*\n• Principal ({p_prov}): {p_txt}\n{b_str}", parse_mode="Markdown")
        return
        
    if provider == "backup":
        if len(parts) == 2:
            b_cfg = db.get_backup_llm_config()
            status = "ATIVADO" if b_cfg["enabled"] else "DESATIVADO"
            bot.reply_to(message, f"🛡️ *LLM de Backup:* {status}\nProvedor: `{b_cfg['provider'] or 'Nenhum'}`\nModelo: `{b_cfg['model'] or 'Nenhum'}`\n\nUso: `/models backup <provedor> <API_KEY> [modelo]` ou `/models backup on/off`", parse_mode="Markdown")
            return
            
        sub = parts[2].lower()
        if sub in ["off", "desativar", "disable"]:
            db.set_backup_llm_config(enabled=False)
            bot.reply_to(message, "❌ LLM de Backup *DESATIVADO*.", parse_mode="Markdown")
            return
        elif sub in ["on", "ativar", "enable"]:
            db.set_backup_llm_config(enabled=True)
            bot.reply_to(message, "✅ LLM de Backup *ATIVADO*.", parse_mode="Markdown")
            return
            
        b_prov = sub
        default_models = {
            "openai": "gpt-4o-mini",
            "gemini": "gemini-1.5-flash",
            "claude": "claude-3-5-sonnet-latest",
            "deepseek": "deepseek-chat",
            "qwen": "qwen-plus",
            "kimi": "moonshot-v1-8k",
            "lm_studio": "google/gemma-4-31b-qat"
        }
        
        if b_prov == "lm_studio":
            model_name = " ".join(parts[3:]) if len(parts) > 3 else "default"
            db.set_backup_llm_config(enabled=True, provider="lm_studio", model=model_name, api_key="", base_url="")
            bot.reply_to(message, f"✅ LLM de Backup configurado para *LM Studio* (`{model_name}`).", parse_mode="Markdown")
            return
            
        if b_prov in ["openai", "gemini", "claude", "deepseek", "qwen", "kimi"]:
            if len(parts) < 4:
                bot.reply_to(message, f"❌ Uso correto: `/models backup {b_prov} <API_KEY> [modelo]`")
                return
            b_key = parts[3]
            b_model = parts[4] if len(parts) > 4 else default_models.get(b_prov, "")
            db.set_backup_llm_config(enabled=True, provider=b_prov, model=b_model, api_key=b_key)
            db.set_provider_api_key(b_prov, b_key)
            bot.reply_to(message, f"✅ LLM de Backup configurado e ativado!\n• Provedor: *{b_prov.upper()}*\n• Modelo: `{b_model}`", parse_mode="Markdown")
            return
            
        if b_prov == "cloudflare":
            b_key = parts[3] if len(parts) > 3 and parts[3].lower() != "env" else os.environ.get("CLOUDFLARE_API_TOKEN", "")
            b_acc = parts[4] if len(parts) > 4 and parts[4].lower() != "env" else os.environ.get("CLOUDFLARE_ACCOUNT_ID", "")
            b_model = parts[5] if len(parts) > 5 else "@cf/qwen/qwen3-30b-a3b-fp8"
            db.set_backup_llm_config(enabled=True, provider="cloudflare", model=b_model, api_key=b_key, base_url=b_acc)
            bot.reply_to(message, f"✅ LLM de Backup configurado para *Cloudflare Workers AI*!\n• Modelo: `{b_model}`", parse_mode="Markdown")
            return

        if b_prov == "custom":
            if len(parts) < 6:
                bot.reply_to(message, "❌ Uso correto: `/models backup custom <API_KEY> <URL_BASE> <modelo>`")
                return
            b_key = "" if parts[3].lower() == "none" else parts[3]
            b_url = parts[4]
            b_model = " ".join(parts[5:])
            db.set_backup_llm_config(enabled=True, provider="custom", model=b_model, api_key=b_key, base_url=b_url)
            bot.reply_to(message, f"✅ LLM de Backup CUSTOM configurado e ativado!\n• URL: `{b_url}`\n• Modelo: `{b_model}`", parse_mode="Markdown")
            return
            
        bot.reply_to(message, "❌ Provedor de backup desconhecido. Use: `openai`, `gemini`, `claude`, `deepseek`, `qwen`, `kimi`, `cloudflare`, `lm_studio`, `custom`.")
        return
        
    provider = parts[1].lower()
    
    if provider == "lm_studio":
        from meu_agente_cli import llm
        models = llm.get_available_models()
        if len(parts) == 2:
            if not models:
                bot.reply_to(message, "❌ Nenhum modelo ativo detectado no LM Studio local. Certifique-se de que o LM Studio está aberto e com um modelo carregado.")
                return
                
            linhas = ["🤖 *Modelos disponíveis no LM Studio:*"]
            for m in models:
                linhas.append(f"• `{m}`")
            linhas.append("\n👉 Para ativar um deles, digite: `/models lm_studio <nome_do_modelo>`")
            bot.reply_to(message, "\n".join(linhas), parse_mode="Markdown")
            return
        else:
            model_name = " ".join(parts[2:])
            if model_name not in models:
                # Se não bater exatamente, verifica se é substring ou aceita direto
                matched = [m for m in models if model_name.lower() in m.lower()]
                if len(matched) == 1:
                    model_name = matched[0]
                elif len(matched) > 1:
                    bot.reply_to(message, f"❓ Modelo ambíguo. Encontrados:\n" + "\n".join([f"• `{m}`" for m in matched]))
                    return
            
            db.set_setting("llm_provider", "lm_studio")
            db.set_setting("active_model", model_name)
            bot.reply_to(message, f"✅ Provedor alterado para *LM Studio* e modelo ativo para `{model_name}`.", parse_mode="Markdown")
            return
            
    elif provider in ["openai", "gemini", "claude", "deepseek", "qwen", "kimi"]:
        if len(parts) < 3:
            bot.reply_to(message, f"❌ Uso correto: `/models {provider} <API_KEY> [modelo]`")
            return
            
        api_key = parts[2]
        
        default_models = {
            "openai": "gpt-4o-mini",
            "gemini": "gemini-1.5-flash",
            "claude": "claude-3-5-sonnet-latest",
            "deepseek": "deepseek-chat",
            "qwen": "qwen-plus",
            "kimi": "moonshot-v1-8k"
        }
        
        model_name = parts[3] if len(parts) > 3 else default_models.get(provider, "")
        
        db.set_setting("llm_provider", provider)
        db.set_setting("provider_api_key", api_key)
        db.set_setting("active_model", model_name)
        
        bot.reply_to(message, f"✅ Provedor alterado para *{provider.upper()}*.\n🔑 API Key salva no banco de dados.\n🤖 Modelo ativo: `{model_name}`.", parse_mode="Markdown")
        return
        
    elif provider == "custom":
        if len(parts) < 5:
            bot.reply_to(message, "❌ Uso correto: `/models custom <API_KEY> <URL_BASE> <modelo>`\nUse `none` na API KEY se não for necessária autenticação.")
            return
            
        api_key = parts[2]
        base_url = parts[3]
        model_name = " ".join(parts[4:])
        
        if api_key.lower() == "none":
            api_key = ""
            
        db.set_setting("llm_provider", "custom")
        db.set_setting("provider_api_key", api_key)
        db.set_setting("provider_base_url", base_url)
        db.set_setting("active_model", model_name)
        
        bot.reply_to(message, f"✅ Provedor alterado para *CUSTOM*.\n🌐 URL Base: `{base_url}`\n🤖 Modelo ativo: `{model_name}`.", parse_mode="Markdown")
        return
        
    else:
        bot.reply_to(message, "❌ Provedor desconhecido. Use `/models` para ver a lista de opções.")

def handle_reunioes_command(message, parts):
    chat_id = message.chat.id
    if len(parts) == 1:
        # Listagem ativa
        rows = db.list_audio_transcriptions(chat_id)
        if not rows:
            bot.reply_to(message, "📂 *Histórico de Reuniões*\n\nNenhuma transcrição de áudio/reunião ativa encontrada no banco.")
            return
            
        linhas = ["📂 *Gravações e Reuniões Salvas:*"]
        for r_id, audio_path, transcription, user_prompt, created_at in rows:
            dt_str = created_at.strftime("%d/%m/%Y %H:%M")
            trecho = transcription[:65] + "..." if len(transcription) > 65 else transcription
            linhas.append(f"• *#{r_id}* ({dt_str}) | Foco: _{user_prompt}_\n  _\"{trecho}\"_")
            
        linhas.append("\n_Use `/reunioes <id>` para ver os detalhes, `/reunioes delete <id>` para inativar, ou `/reunioes deleted` para ver inativas._")
        bot.reply_to(message, "\n".join(linhas), parse_mode="Markdown")
        
    elif len(parts) >= 2:
        subcmd = parts[1].lower()
        
        if subcmd == "deleted":
            # Listagem de deletadas
            rows = db.list_deleted_audio_transcriptions(chat_id)
            if not rows:
                bot.reply_to(message, "📂 *Histórico de Reuniões Inativas*\n\nNenhuma reunião inativada encontrada.")
                return
                
            linhas = ["📂 *Reuniões Inativadas (Soft Deleted):*"]
            for r_id, audio_path, transcription, user_prompt, created_at in rows:
                dt_str = created_at.strftime("%d/%m/%Y %H:%M")
                trecho = transcription[:65] + "..." if len(transcription) > 65 else transcription
                linhas.append(f"• *#{r_id}* ({dt_str}) | Foco: _{user_prompt}_\n  _\"{trecho}\"_")
                
            linhas.append("\n_Use `/reunioes restore <id>` para reativar uma reunião._")
            bot.reply_to(message, "\n".join(linhas), parse_mode="Markdown")
            return
            
        elif subcmd == "delete":
            if len(parts) < 3:
                bot.reply_to(message, "❌ Por favor, especifique o ID. Exemplo: `/reunioes delete 5`.")
                return
            try:
                doc_id = int(parts[2])
            except ValueError:
                bot.reply_to(message, "❌ ID inválido. Use `/reunioes delete <id>` com o número do registro.")
                return
                
            # Verifica se existe
            row = db.get_audio_transcription_by_id(chat_id, doc_id)
            if not row:
                bot.reply_to(message, f"❌ Reunião com ID *#{doc_id}* não encontrada.")
                return
                
            if db.delete_audio_transcription(chat_id, doc_id):
                bot.reply_to(message, f"🗑️ Reunião *#{doc_id}* foi inativada com sucesso (Soft Deleted).\n\nVocê pode recuperá-la digitando `/reunioes restore {doc_id}`.")
            else:
                bot.reply_to(message, f"❌ Falha ao inativar reunião *#{doc_id}*.")
            return
            
        elif subcmd == "restore":
            if len(parts) < 3:
                bot.reply_to(message, "❌ Por favor, especifique o ID. Exemplo: `/reunioes restore 5`.")
                return
            try:
                doc_id = int(parts[2])
            except ValueError:
                bot.reply_to(message, "❌ ID inválido. Use `/reunioes restore <id>` com o número do registro.")
                return
                
            # Verifica se existe
            row = db.get_audio_transcription_by_id(chat_id, doc_id)
            if not row:
                bot.reply_to(message, f"❌ Reunião com ID *#{doc_id}* não encontrada.")
                return
                
            if db.restore_audio_transcription(chat_id, doc_id):
                bot.reply_to(message, f"✅ Reunião *#{doc_id}* foi reativada com sucesso!")
            else:
                bot.reply_to(message, f"❌ Falha ao reativar reunião *#{doc_id}*.")
            return
            
        else:
            # Caso seja `/reunioes <id>`
            try:
                doc_id = int(parts[1])
            except ValueError:
                bot.reply_to(message, "❌ Subcomando ou ID inválido. Use `/reunioes`, `/reunioes <id>`, `/reunioes delete <id>`, ou `/reunioes restore <id>`.")
                return
                
            row = db.get_audio_transcription_by_id(chat_id, doc_id)
            if not row:
                bot.reply_to(message, f"❌ Registro de reunião com ID *#{doc_id}* não encontrado.")
                return
                
            r_id, audio_path, transcription, user_prompt, llm_response, created_at, active = row
            dt_str = created_at.strftime("%d/%m/%Y %H:%M")
            status_text = "🟢 Ativa" if active else "🔴 Inativa (Soft Deleted)"
            
            # Escapa campos de entrada do usuário para evitar quebra de Markdown
            user_prompt_escaped = escape_markdown(user_prompt)
            transcription_escaped = escape_markdown(transcription)
            
            texto_completo = (
                f"📅 *Detalhes da Reunião #{r_id}* ({dt_str})\n"
                f"📊 *Status:* {status_text}\n"
                f"🔊 *Áudio:* `{os.path.basename(audio_path)}`\n"
                f"🎯 *Solicitação:* _{user_prompt_escaped}_\n\n"
                f"─────────────────────\n"
                f"🎙️ *Transcrição Completa:*\n"
                f"_{transcription_escaped}_\n\n"
                f"─────────────────────\n"
                f"🤖 *Resultado / Resumo:*\n\n"
                f"{llm_response}"
            )
            
            # Envia de forma estruturada, tratando possíveis erros de renderização de Markdown
            try:
                if len(texto_completo) > 4000:
                    parts_txt = [texto_completo[i:i+3900] for i in range(0, len(texto_completo), 3900)]
                    for pt in parts_txt:
                        bot.send_message(chat_id, pt, parse_mode="Markdown")
                else:
                    bot.reply_to(message, texto_completo, parse_mode="Markdown")
            except Exception as e:
                print(f"[Warning] Falha ao renderizar Markdown em /reunioes {doc_id}: {e}")
                # Fallback: envia o texto puro sem parser
                try:
                    if len(texto_completo) > 4000:
                        parts_txt = [texto_completo[i:i+3900] for i in range(0, len(texto_completo), 3900)]
                        for pt in parts_txt:
                            bot.send_message(chat_id, pt)
                    else:
                        bot.reply_to(message, texto_completo)
                except Exception as e_fallback:
                    print(f"[ERROR] Falha crítica ao enviar detalhes da reunião #{doc_id}: {e_fallback}")

@bot.message_handler(content_types=['voice', 'audio'])
def handle_audio_upload(message):
    if not is_authorized(message):
        print(f"[BLOQUEADO] Áudio recebido de Chat ID não autorizado: {message.chat.id}")
        bot.reply_to(message, "Acesso negado. Este bot do agente é privado.")
        return

    bot.send_chat_action(message.chat.id, 'record_audio')
    
    try:
        # Identifica se é voice (mensagem de voz gravada) ou audio (arquivo anexado)
        is_voice = message.content_type == 'voice'
        media = message.voice if is_voice else message.audio
        
        # Validação do limite de tamanho do Telegram para download de arquivos por bots (20 MB)
        if media.file_size and media.file_size > 20 * 1024 * 1024:
            bot.reply_to(
                message,
                "⚠️ *Arquivo de áudio muito grande!*\n\n"
                "O Telegram limita o download de arquivos por bots a no máximo *20 MB*.\n"
                "Seu arquivo possui aproximadamente *{:.1f} MB*.\n\n"
                "💡 *Sugestão:* Divida o áudio em partes menores de até 20 MB ou converta-o para um formato mais compactado."
                .format(media.file_size / (1024 * 1024)),
                parse_mode="Markdown"
            )
            return
            
        file_id = media.file_id
        
        # Obtém caminhos
        file_info = bot.get_file(file_id)
        downloaded_file = bot.download_file(file_info.file_path)
        
        # Caminho do diretório uploads/archive/audio/
        archive_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "uploads", "archive", "audio"))
        os.makedirs(archive_dir, exist_ok=True)
        
        # Define nomes de arquivos
        timestamp = int(time.time())
        ext = os.path.splitext(file_info.file_path)[1]
        if not ext:
            ext = ".ogg" if is_voice else ".mp3"
            
        original_filename = f"{timestamp}_{file_id}{ext}"
        original_filepath = os.path.join(archive_dir, original_filename)
        
        wav_filename = f"{timestamp}_{file_id}.wav"
        wav_filepath = os.path.join(archive_dir, wav_filename)
        
        # Salva o arquivo de áudio original recebido
        with open(original_filepath, 'wb') as f:
            f.write(downloaded_file)
        
        bot.reply_to(message, "📥 Áudio recebido! Convertendo e preparando para transcrição...")
        
        # Conversão via ffmpeg para WAV
        cmd = ["ffmpeg", "-y", "-i", original_filepath, "-acodec", "pcm_s16le", "-ac", "1", "-ar", "16000", wav_filepath]
        result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        
        if result.returncode != 0:
            error_msg = result.stderr.decode('utf-8', errors='ignore')
            print(f"[ERROR] Falha na conversão de áudio pelo ffmpeg: {error_msg}")
            bot.reply_to(message, "❌ Erro ao converter o arquivo de áudio. Verifique se o formato está correto.")
            return
            
        # Transcrição
        from meu_agente_cli.speech_to_text import transcrever_arquivo_audio
        
        bot.send_chat_action(message.chat.id, 'typing')
        transcription = transcrever_arquivo_audio(wav_filepath)
        
        if not transcription.strip() or transcription.startswith("["):
            bot.reply_to(message, f"⚠️ Não consegui extrair palavras compreensíveis do áudio.\n\nRetorno: {transcription or 'Áudio em silêncio'}")
            return
            
        # Guarda no estado temporário (em memória)
        pending_transcriptions[message.chat.id] = {
            "text": transcription,
            "audio_path": wav_filepath
        }
        
        # Envia transcrição como confirmação visual inicial
        escaped_t = escape_markdown(transcription)
        try:
            bot.reply_to(
                message,
                f"🎙️ *\"{escaped_t}\"*\n\n⏳ Processando...",
                parse_mode="Markdown"
            )
        except Exception:
            bot.reply_to(
                message,
                f"🎙️ \"{transcription}\"\n\n⏳ Processando..."
            )
            
        # Executa diretamente com o agente completo (com todas as ferramentas MCP ativas!)
        bot.send_chat_action(message.chat.id, 'typing')
        telegram_prompt = f"{transcription}{TELEGRAM_INSTRUCTION}"
        response = agent.process_agent_turn_silent(telegram_prompt, use_sys_prompt=True, use_history=True)
        
        # Salva o registro de transcrição no banco
        db.save_audio_transcription(message.chat.id, wav_filepath, transcription, "Comando de Voz", response)
        
        # Entrega a resposta final formatada ao usuário
        reply_formatted(message, response)
        
        # Envia áudio se houver sido gerado pela tts_tool
        check_and_send_generated_audio(message, response)
        
    except Exception as e:
        print(f"[ERROR] Falha geral no recebimento e transcrição de áudio: {e}")
        bot.reply_to(message, f"❌ Ocorreu um erro no processamento do áudio: {e}")

@bot.callback_query_handler(func=lambda call: call.data.startswith("audio_action:"))
def handle_audio_action(call):
    chat_id = call.message.chat.id
    action = call.data.split(":")[1]
    
    trans_data = pending_transcriptions.get(chat_id)
    if not trans_data:
        bot.answer_callback_query(call.id, "Nenhuma transcrição ativa encontrada.")
        bot.send_message(chat_id, "⚠️ Desculpe, a transcrição expirou ou não foi encontrada. Envie o áudio novamente.")
        return
        
    transcription = trans_data["text"]
    audio_path = trans_data["audio_path"]
    
    bot.answer_callback_query(call.id)
    
    if action == "simple":
        bot.send_message(chat_id, "📝 Gerando resumo simples...")
        bot.send_chat_action(chat_id, 'typing')
        try:
            prompt = f"Faça um resumo simples e direto da seguinte transcrição de áudio:\n\n{transcription}{TELEGRAM_INSTRUCTION}"
            response = agent.process_agent_turn_silent(prompt, use_sys_prompt=True, use_history=True)
            db.save_audio_transcription(chat_id, audio_path, transcription, "Resumo Simples", response)
            reply_formatted(call.message, response)
            pending_transcriptions.pop(chat_id, None)
        except Exception as e:
            bot.send_message(chat_id, f"❌ Erro ao gerar resumo: {e}")
            
    elif action == "detailed":
        bot.send_message(chat_id, "📌 Gerando principais pontos e plano de ação...")
        bot.send_chat_action(chat_id, 'typing')
        try:
            prompt = (
                f"Analise a seguinte transcrição de áudio e forneça um resumo estruturado contendo "
                f"os principais pontos discutidos e um plano de ação detalhado com os próximos passos:\n\n"
                f"{transcription}{TELEGRAM_INSTRUCTION}"
            )
            response = agent.process_agent_turn_silent(prompt, use_sys_prompt=True, use_history=True)
            db.save_audio_transcription(chat_id, audio_path, transcription, "Principais Pontos e Plano de Ação", response)
            reply_formatted(call.message, response)
            pending_transcriptions.pop(chat_id, None)
        except Exception as e:
            bot.send_message(chat_id, f"❌ Erro ao gerar resumo: {e}")
            
    elif action == "custom":
        user_states[chat_id] = "waiting_for_custom_instruction"
        bot.send_message(chat_id, "✍️ Digite a instrução personalizada para processar o áudio (ex: 'traduza para inglês' ou 'extraia datas'):")

# Reutiliza o extrator de PDF centralizado em tools.py
extract_pdf_text = tools.extract_pdf_text

def extract_docx_text(file_path: str) -> str:
    """Extrai texto de um arquivo do Word (.docx) usando python-docx."""
    import docx
    try:
        doc = docx.Document(file_path)
        texto = []
        for paragraph in doc.paragraphs:
            if paragraph.text:
                texto.append(paragraph.text)
        for table in doc.tables:
            for row in table.rows:
                row_text = [cell.text for cell in row.cells]
                texto.append(" | ".join(row_text))
        return "\n".join(texto).strip()
    except Exception as e:
        return f"[Erro ao ler arquivo Word: {str(e)}]"

def extract_xlsx_text(file_path: str) -> str:
    """Extrai dados de planilhas Excel (.xlsx) formatando como tabelas legíveis."""
    import openpyxl
    try:
        wb = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
        sheets_data = []
        for sheet_name in wb.sheetnames:
            sheet = wb[sheet_name]
            sheets_data.append(f"=== Planilha: {sheet_name} ===")
            for row in sheet.iter_rows(values_only=True):
                if any(cell is not None for cell in row):
                    row_str = " | ".join(str(cell) if cell is not None else "" for cell in row)
                    sheets_data.append(row_str)
        return "\n".join(sheets_data).strip()
    except Exception as e:
        return f"[Erro ao ler planilha Excel: {str(e)}]"

@bot.message_handler(content_types=['document'])
def handle_document_upload(message):
    if not is_authorized(message):
        print(f"[BLOQUEADO] Documento recebido de Chat ID não autorizado: {message.chat.id}")
        bot.reply_to(message, "Acesso negado. Este bot do agente é privado.")
        return

    bot.send_chat_action(message.chat.id, 'typing')
    
    try:
        # Validação do limite de tamanho do Telegram para download de arquivos por bots (20 MB)
        if message.document.file_size and message.document.file_size > 20 * 1024 * 1024:
            bot.reply_to(
                message,
                "⚠️ *Arquivo muito grande!*\n\n"
                "O Telegram limita o download de arquivos por bots a no máximo *20 MB*.\n"
                "Seu arquivo possui aproximadamente *{:.1f} MB*.\n\n"
                "💡 *Sugestão:* Por favor, envie um arquivo menor que 20 MB."
                .format(message.document.file_size / (1024 * 1024)),
                parse_mode="Markdown"
            )
            return
            
        file_info = bot.get_file(message.document.file_id)
        downloaded_file = bot.download_file(file_info.file_path)
        
        # Cria a pasta uploads/ se não existir
        uploads_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "uploads"))
        os.makedirs(uploads_dir, exist_ok=True)
        
        # Sanitiza o nome do arquivo contra Path Traversal (ex: ../../main.py)
        from pathlib import Path
        raw_name = message.document.file_name or f"documento_{int(time.time())}.bin"
        file_name = os.path.basename(raw_name.replace("\\", "/")).lstrip(".")
        file_name = re.sub(r'[^\w.\- ]', '_', file_name).strip() or f"documento_{int(time.time())}.bin"
        
        uploads_root = Path(uploads_dir).resolve()
        resolved_path = (uploads_root / file_name).resolve()
        if not resolved_path.is_relative_to(uploads_root):
            bot.reply_to(message, "❌ Nome de arquivo inválido ou bloqueado por segurança.")
            return
        file_path = str(resolved_path)
        
        with open(file_path, 'wb') as new_file:
            new_file.write(downloaded_file)
            
        print(f"[DOCUMENTO] Salvo com sucesso em: {file_path}")
        
        # Extrai o texto do documento (inclusive .csv, que segue para análise do agente / MCP)
        text_content = ""
        ext = os.path.splitext(file_name.lower())[1]
        
        if ext == ".pdf":
            text_content = extract_pdf_text(file_path)
        elif ext == ".docx":
            text_content = extract_docx_text(file_path)
        elif ext in [".xlsx", ".xls"]:
            text_content = extract_xlsx_text(file_path)
        elif ext in [".txt", ".log", ".json", ".py", ".sql", ".csv", ".xml", ".ini", ".yaml", ".yml", ".md"]:
            try:
                with open(file_path, "r", encoding="utf-8", errors="replace") as f:
                    text_content = f.read()
            except Exception as e:
                text_content = f"[Erro ao ler arquivo de texto: {e}]"
        else:
            bot.reply_to(message, f"❌ Formato de arquivo `{ext}` não suportado para análise automática.")
            return

        if not text_content.strip():
            bot.reply_to(message, "⚠️ O arquivo enviado parece estar vazio ou não foi possível extrair o texto dele.")
            return
            
        # Limita o tamanho do texto extraído para não estourar o limite de tokens
        if len(text_content) > 25000:
            text_content = text_content[:25000] + "\n\n... (conteúdo longo do arquivo truncado para análise) ..."
            
        caption = message.caption.strip() if message.caption else "Analise e resuma o conteúdo deste arquivo."
        caption_lower = caption.lower()
        is_audio_request = any(k in caption_lower for k in ["áudio", "audio", "voz", "narrar", "ouvir", "falar", "som"])

        audio_guidance = ""
        if is_audio_request:
            audio_guidance = (
                "\n\n[DIRETIVA OBRIGATÓRIA PARA ÁUDIO: O usuário solicitou transformar ou narrar este documento em áudio. "
                "Sintetize o conteúdo do documento em um roteiro narrativo fluido, articulado e didático e OBRIGATORIAMENTE acione a ferramenta tts_tool "
                "respondendo APENAS com o bloco JSON correspondente (ex: {\"tool\": \"tts_tool\", \"args\": {\"text\": \"...\", \"title\": \"...\"}}). "
                "NÃO responda apenas com texto prometendo que gerou o áudio sem antes acionar a tts_tool!]"
            )

        user_prompt = (
            f"--- Início do Conteúdo do Arquivo: {file_name} ---\n"
            f"{text_content}\n"
            f"--- Fim do Conteúdo ---\n\n"
            f"Instrução do Usuário: {caption}"
            f"{audio_guidance}"
            f"{TELEGRAM_INSTRUCTION}"
        )
        
        bot.reply_to(message, f"📖 Arquivo `{file_name}` processado ({len(text_content)} caracteres). Enviando para análise da inteligência artificial...")
        
        response = agent.process_agent_turn_silent(user_prompt)
        reply_formatted(message, response)
        check_and_send_generated_audio(message, response)
        
    except Exception as e:
        bot.reply_to(message, f"❌ Ocorreu um erro ao processar o arquivo: {e}")

@bot.message_handler(content_types=['photo'])
def handle_photo_upload(message):
    if not is_authorized(message):
        print(f"[BLOQUEADO] Imagem recebida de Chat ID não autorizado: {message.chat.id}")
        bot.reply_to(message, "Acesso negado. Este bot do agente é privado.")
        return

    bot.send_chat_action(message.chat.id, 'typing')
    
    try:
        import base64
        # Pega a foto na maior resolução disponível
        photo = message.photo[-1]
        file_info = bot.get_file(photo.file_id)
        downloaded_file = bot.download_file(file_info.file_path)
        
        # Salva o arquivo físico em uploads/archive
        archive_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "uploads", "archive"))
        os.makedirs(archive_dir, exist_ok=True)
        timestamp = int(time.time())
        filename = f"image_{timestamp}.jpg"
        image_path = os.path.join(archive_dir, filename)
        
        with open(image_path, "wb") as f_img:
            f_img.write(downloaded_file)
            
        # Codifica a imagem em base64
        base64_str = base64.b64encode(downloaded_file).decode('utf-8')
        
        # Legenda/pergunta do usuário
        caption = message.caption.strip() if message.caption else ""
        
        if not caption:
            user_text = "Analise esta imagem em detalhes. Se for um comprovante ou documento financeiro, descreva os dados e valores encontrados."
        else:
            user_text = (
                f"{caption}\n\n"
                f"[INSTRUÇÃO CONTEXTUAL: O usuário enviou esta imagem acompanhada da solicitação acima. "
                f"Analise a imagem com visão computacional. Se a solicitação do usuário for registrar, anotar ou lançar despesa ou receita, "
                f"ou consultar algo, utilize DIRETAMENTE a ferramenta correspondente das ferramentas disponíveis "
                f"(ex: 'mcp_meu-financeiro_registrar_despesa' ou 'mcp_meu-financeiro_comprar_no_cartao') "
                f"preenchendo os parâmetros extraídos do documento.]"
            )
        
        multimodal_prompt = [
            {"type": "text", "text": user_text},
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{base64_str}"}}
        ]
        
        bot.reply_to(message, "📸 Imagem recebida. Analisando dados e executando com ferramentas...")
        
        # Executa com System Prompt COMPLETO do agente contendo todos os entry points do MCP!
        response = agent.process_agent_turn_silent(multimodal_prompt, use_sys_prompt=True, use_history=True)
        
        reply_formatted(message, response)
        
    except Exception as e:
        logging.exception(f"Erro ao processar a imagem recebida: {e}")
        bot.reply_to(message, f"❌ Ocorreu um erro ao processar a imagem: {e}")

if __name__ == "__main__":
    # Inicializa banco de dados, LLM e segurança do projeto apenas quando executado diretamente
    if not initialize_components():
        logging.critical("Falha ao inicializar componentes críticos do agente.")
        print("[ERRO] Falha ao inicializar componentes críticos do agente.")
        sys.exit(1)

    # Inicia o agendador de cron jobs também no serviço headless do Telegram
    # (seguro em multi-instância graças ao FOR UPDATE SKIP LOCKED no PostgreSQL)
    if os.environ.get("DISABLE_SCHEDULER", "").strip().lower() not in ("1", "true", "yes"):
        from meu_agente_cli import scheduler
        scheduler.start_scheduler()
        logging.info("Agendador de tarefas (Cron) iniciado em segundo plano no serviço Telegram.")

    logging.info("Bot do Telegram do Meu Agente CLI Iniciado com Sucesso!")
    print(f"===========================================================")
    print(f"Bot do Telegram do Meu Agente CLI Iniciado com Sucesso!")
    print(f"IDs Autorizados cadastrados: {authorized_ids}")
    print(f"Aguardando interações...")
    print(f"===========================================================")
    bot.infinity_polling()
