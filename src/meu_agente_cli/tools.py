import json
import httpx
import yfinance as yf
import feedparser
from typing import Dict, Any, List, Optional
from datetime import datetime
import meu_agente_cli.db as db
import meu_agente_cli.security as security

# Dicionário de Feeds RSS populares
RSS_FEEDS = {
    "economia": "https://g1.globo.com/rss/g1/economia/",
    "tecnologia": "https://g1.globo.com/rss/g1/tecnologia/",
    "geral": "https://feeds.bbci.co.uk/portuguese/rss.xml",
    "ciencia": "https://g1.globo.com/rss/g1/ciencia-e-saude/"
}

# =====================================================================
# FERRAMENTA: CLIMA (OPEN-METEO)
# =====================================================================

def get_weather(city_name: str) -> str:
    """
    Busca a previsão do tempo atual para uma cidade usando as APIs do Open-Meteo.
    Não requer chaves de API.
    """
    try:
        # 1. Geocodificação: busca latitude e longitude pelo nome da cidade
        geo_res = httpx.get(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": city_name, "count": 1, "language": "pt", "format": "json"},
            timeout=10
        )
        if geo_res.status_code != 200:
            return f"Erro ao buscar coordenadas da cidade '{city_name}': Código {geo_res.status_code}"
            
        geo_data = geo_res.json()
        if "results" not in geo_data or not geo_data["results"]:
            return f"Cidade '{city_name}' não encontrada."
            
        result = geo_data["results"][0]
        lat = result["latitude"]
        lon = result["longitude"]
        full_name = f"{result.get('name')}, {result.get('admin1', '')} - {result.get('country', '')}"
        
        # 2. Clima: Busca clima atual usando latitude e longitude
        weather_url = f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}&current_weather=true"
        w_res = httpx.get(weather_url, timeout=10)
        if w_res.status_code != 200:
            return f"Erro ao carregar clima para '{full_name}': Código {w_res.status_code}"
            
        w_data = w_res.json()
        current = w_data.get("current_weather")
        if not current:
            return f"Não foi possível obter dados de clima para '{full_name}'."
            
        temp = current.get("temperature")
        windspeed = current.get("windspeed")
        weathercode = current.get("weathercode")
        
        # Mapeamento básico de weathercodes do Open-Meteo para texto
        weather_desc = {
            0: "Céu limpo",
            1: "Principalmente limpo", 2: "Parcialmente nublado", 3: "Nublado",
            45: "Nevoeiro", 48: "Nevoeiro com geada depósito",
            51: "Chuvisco leve", 53: "Chuvisco moderado", 55: "Chuvisco denso",
            61: "Chuva leve", 63: "Chuva moderada", 65: "Chuva forte",
            71: "Neve leve", 73: "Neve moderada", 75: "Neve forte",
            77: "Granizo",
            80: "Pancadas de chuva leve", 81: "Pancadas de chuva moderada", 82: "Pancadas de chuva violenta",
            95: "Trovoada", 96: "Trovoada com granizo leve", 99: "Trovoada com granizo forte"
        }
        desc = weather_desc.get(weathercode, "Condição desconhecida")
        
        return (
            f"Clima atual em {full_name}:\n"
            f"- Temperatura: {temp}°C\n"
            f"- Condição: {desc}\n"
            f"- Velocidade do vento: {windspeed} km/h"
        )
        
    except Exception as e:
        return f"Falha na consulta do clima: {str(e)}"

# =====================================================================
# FERRAMENTA: AÇÕES E CÂMBIO (YFINANCE)
# =====================================================================

def get_financial_quote(symbol: str) -> str:
    """
    Consulta o Yahoo Finance para obter a cotação mais recente de um ticker ou moeda.
    Exemplos: 'PETR4.SA' (Petrobras), 'USDBRL=X' (Dólar para Real), 'EURBRL=X'.
    """
    # Padroniza alguns símbolos conhecidos do usuário brasileiro
    symbol_upper = symbol.strip().upper()
    if symbol_upper == "DOLAR" or symbol_upper == "USD":
        symbol_upper = "USDBRL=X"
    elif symbol_upper == "EURO" or symbol_upper == "EUR":
        symbol_upper = "EURBRL=X"
    elif symbol_upper == "IBOVESPA" or symbol_upper == "IBOV":
        symbol_upper = "^BVSP"
        
    try:
        ticker = yf.Ticker(symbol_upper)
        # yfinance history de 5 dias para ter o fechamento de hoje e de ontem
        hist = ticker.history(period="5d")
        if hist.empty:
            return f"Não foi possível obter cotações para o ticker '{symbol_upper}'."
            
        # Pega a linha mais recente e a anterior
        close_prices = hist['Close'].tolist()
        last_price = close_prices[-1]
        
        if len(close_prices) >= 2:
            prev_price = close_prices[-2]
            variation = ((last_price - prev_price) / prev_price) * 100
            variation_str = f"{variation:+.2f}%"
        else:
            variation_str = "N/A"
            
        # Pega nome da moeda ou ativo
        # Tentamos fast_info ou info, se falhar usamos o símbolo
        try:
            info_name = ticker.fast_info.get("currency", "BRL")
            currency = info_name
        except Exception:
            currency = "BRL" if ".SA" in symbol_upper or "^BVSP" in symbol_upper else "USD"
            
        return (
            f"Ativo: {symbol_upper}\n"
            f"- Último Preço: {last_price:.2f} {currency}\n"
            f"- Variação Diária: {variation_str}\n"
            f"- Atualizado em: {hist.index[-1].strftime('%d/%m/%Y')}"
        )
    except Exception as e:
        return f"Falha na consulta financeira para o ativo '{symbol_upper}': {str(e)}"

# =====================================================================
# FERRAMENTA: NOTÍCIAS (RSS FEEDS)
# =====================================================================

def get_news(category: str = "geral") -> str:
    """
    Busca as últimas notícias de uma categoria de RSS feed ('economia', 'tecnologia', 'geral', 'ciencia').
    """
    cat = category.strip().lower()
    url = RSS_FEEDS.get(cat)
    if not url:
        # Se não achou, usa o feed geral
        url = RSS_FEEDS["geral"]
        cat = "geral"
        
    try:
        feed = feedparser.parse(url)
        if not feed.entries:
            return f"Não foi possível recuperar notícias na categoria '{cat}'."
            
        output = [f"Últimas notícias - Categoria: {cat.capitalize()}:"]
        # Limita a 5 notícias
        for i, entry in enumerate(feed.entries[:5], 1):
            title = entry.title
            link = entry.link
            output.append(f"{i}. {title}\n   Link: {link}")
            
        return "\n\n".join(output)
    except Exception as e:
        return f"Erro ao buscar notícias: {str(e)}"


# =====================================================================
# FERRAMENTA: ANOTAÇÕES / MEMÓRIA (POSTGRESQL)
# =====================================================================

def notes_tool(action: str, content: str = "", query: str = "", note_id: Optional[int] = None) -> str:
    """
    Interface para o módulo de anotações e memória de longo prazo no banco de dados.
    Ações: 'add', 'search', 'list', 'delete'
    """
    act = action.strip().lower()
    if act == "add":
        if not content:
            return "Erro: Conteúdo da nota não pode ser vazio."
        success = db.add_user_note(content)
        if success:
            return "[SUCCESS] Informação salva na base de conhecimento com sucesso!"
        else:
            return "[ERROR] Falha ao salvar a informação no banco de dados."
            
    elif act == "search":
        if not query:
            return "Erro: Termo de busca não fornecido."
        notes = db.search_user_notes(query)
        if not notes:
            return f"Nenhuma nota encontrada contendo '{query}'."
            
        output = [f"Notas encontradas contendo '{query}':"]
        for n in notes:
            nid, ncontent, dt = n
            output.append(f"#{nid} [{dt.strftime('%d/%m/%Y %H:%M')}]: {ncontent}")
        return "\n".join(output)
        
    elif act == "list":
        notes = db.list_all_user_notes()
        if not notes:
            return "Nenhuma anotação salva."
        output = ["Lista de notas salvas:"]
        for n in notes:
            nid, ncontent, dt = n
            output.append(f"#{nid} [{dt.strftime('%d/%m/%Y %H:%M')}]: {ncontent}")
        return "\n".join(output)
        
    elif act == "delete":
        if note_id is None:
            return "Erro: ID da nota não fornecido para exclusão."
        success = db.delete_user_note(note_id)
        if success:
            return f"[SUCCESS] Nota #{note_id} removida com sucesso."
        else:
            return f"[ERROR] Falha ao remover nota #{note_id}."
            
    else:
        return "Erro: Ação de notas desconhecida. Use 'add', 'search', 'list' ou 'delete'."

# =====================================================================
# FERRAMENTA: COMANDO CLI LINUX (SUBPROCESS)
# =====================================================================

def execute_cli_command(command: str) -> Dict[str, Any]:
    """
    Tenta executar um comando de terminal Linux.
    - Se for seguro, executa direto.
    - Se for inseguro:
      - Se estiver em Modo Seguro, retorna um status que indica necessidade de autorização/senha.
      - Se estiver em Modo Não-Seguro, solicita confirmação e executa.
    """
    cmd = command.strip()
    if security.is_command_safe(cmd):
        code, out, err = security.run_safe_command(cmd)
        return {
            "status": "executed",
            "exit_code": code,
            "stdout": out,
            "stderr": err,
            "safe": True
        }
    else:
        # Se for inseguro
        if security.is_safe_mode():
            return {
                "status": "needs_unsafe_mode",
                "command": cmd,
                "reason": "Comando não está na lista de comandos seguros e o agente está em Modo Seguro."
            }
        else:
            # Em modo não-seguro, a execução real precisará de aprovação interativa
            # O orquestrador (agent.py) tratará essa aprovação interativa no terminal.
            return {
                "status": "needs_user_confirmation",
                "command": cmd,
                "reason": "Comando não-seguro. Necessita de confirmação do usuário."
            }

# =====================================================================
# FERRAMENTA: CALCULADORA MATEMÁTICA SEGURA
# =====================================================================

def _safe_eval_math_expr(expr_str: str) -> str:
    """
    Avalia expressões aritméticas via AST (sem eval), com limites contra DoS
    por exponenciação gigante ou expressões muito longas.
    """
    import ast
    import operator

    MAX_EXPR_LEN = 200
    MAX_AST_NODES = 64
    MAX_EXPONENT = 1000

    expr_clean = expr_str.strip()
    if not expr_clean:
        return "Erro: Expressão vazia."
    if len(expr_clean) > MAX_EXPR_LEN:
        return f"Erro: Expressão excede o limite de {MAX_EXPR_LEN} caracteres."

    bin_ops = {
        ast.Add: operator.add,
        ast.Sub: operator.sub,
        ast.Mult: operator.mul,
        ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv,
        ast.Mod: operator.mod,
        ast.Pow: operator.pow,
    }
    unary_ops = {
        ast.UAdd: operator.pos,
        ast.USub: operator.neg,
    }

    try:
        tree = ast.parse(expr_clean, mode="eval")
    except SyntaxError:
        return "Erro: Sintaxe matemática inválida."

    if sum(1 for _ in ast.walk(tree)) > MAX_AST_NODES:
        return "Erro: Expressão muito complexa."

    def _eval(node):
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant):
            if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
                raise ValueError("Apenas constantes numéricas são permitidas.")
            return node.value
        if isinstance(node, ast.UnaryOp) and type(node.op) in unary_ops:
            return unary_ops[type(node.op)](_eval(node.operand))
        if isinstance(node, ast.BinOp) and type(node.op) in bin_ops:
            left = _eval(node.left)
            right = _eval(node.right)
            if isinstance(node.op, ast.Pow):
                if abs(right) > MAX_EXPONENT or (abs(left) > 1e6 and abs(right) > 100):
                    raise ValueError("Expoente acima do limite seguro permitido.")
            return bin_ops[type(node.op)](left, right)
        raise ValueError("Operação ou símbolo não permitido na expressão.")

    try:
        result = _eval(tree)
        return str(result)
    except ZeroDivisionError:
        return "Erro: Divisão por zero."
    except Exception as e:
        return f"Erro: {str(e)}"

def calculator_tool(expression: Optional[str] = None, expressions: Optional[Dict[str, str]] = None) -> str:
    """
    Avalia uma ou mais expressões matemáticas de forma segura (AST).
    Suporta expressões individuais (string) ou múltiplas em lote (dicionário {id: expressão}).
    """
    # Caso 1: Múltiplas expressões em lote
    if expressions:
        results = {}
        for expr_id, expr_str in expressions.items():
            results[expr_id] = _safe_eval_math_expr(str(expr_str))
        return json.dumps(results, indent=2, ensure_ascii=False)
        
    # Caso 2: Expressão única
    if expression:
        return f"Resultado: {_safe_eval_math_expr(str(expression))}"
        
    return "Erro: Nenhuma expressão ou lote de expressões fornecido."

# =====================================================================
# FERRAMENTA: PERFIL DO USUÁRIO (POSTGRESQL)
# =====================================================================

def profile_tool(action: str, category: str = "", content: str = "") -> str:
    """
    Interface para gerenciar informações do perfil do usuário na memória da sessão atual.
    Ações: 'save', 'get', 'delete', 'list'
    Categorias sugeridas: 'familiar', 'profissional', 'academico', 'preferencias', 'rotina', 'desejos', 'politica'
    """
    act = action.strip().lower()
    cat = category.strip().lower()
    
    # Obtém o usuário ativo na sessão
    user_name = db.get_logged_in_user()
    if not user_name:
        return "Erro: Nenhum usuário logado na sessão ativa. Por favor, faça login antes de usar o perfil."
    
    if act == "save":
        if not cat:
            return "Erro: Categoria é obrigatória para salvar informações no perfil."
        if not content:
            return "Erro: O conteúdo não pode ser vazio ao salvar no perfil."
        
        success = db.save_user_profile(cat, content, user_name)
        if success:
            return f"[SUCCESS] Perfil atualizado na categoria '{cat}' para o usuário '{user_name}'!"
        else:
            return f"[ERROR] Falha ao atualizar perfil na categoria '{cat}' para o usuário '{user_name}'."
            
    elif act == "get":
        if not cat:
            return "Erro: Categoria é obrigatória para consultar informações do perfil."
        info = db.get_user_profile(cat, user_name)
        if info:
            return f"Informação do perfil na categoria '{cat}' para '{user_name}':\n{info}"
        else:
            return f"Nenhuma informação encontrada para a categoria '{cat}' para '{user_name}'."
            
    elif act == "delete":
        if not cat:
            return "Erro: Categoria é obrigatória para excluir informações do perfil."
        success = db.delete_user_profile(cat, user_name)
        if success:
            return f"[SUCCESS] Categoria '{cat}' removida do perfil com sucesso para o usuário '{user_name}'."
        else:
            return f"[ERROR] Falha ao remover categoria '{cat}' do perfil para o usuário '{user_name}'."
            
    elif act == "list":
        profile_data = db.get_user_profile(user_name=user_name)
        if not profile_data:
            return f"O perfil do usuário '{user_name}' está vazio."
        
        output = [f"Informações atuais do Perfil de '{user_name}':"]
        for c, val in profile_data.items():
            output.append(f"- {c.capitalize()}: {val}")
        return "\n".join(output)
        
    else:
        return "Erro: Ação desconhecida. Use 'save', 'get', 'delete' ou 'list'."

# =====================================================================
# FERRAMENTAS E UTILITÁRIOS: EXTRAÇÃO E LEITURA DE PDFS
# =====================================================================

def _validate_local_file_path(file_path: str, allowed_extensions: Optional[set] = None):
    """
    Valida um caminho local para leitura de arquivos por ferramentas (PDF / Áudio):
    - Bloqueia arquivos sensíveis (.env, credentials.json, token.json, chaves SSH).
    - Restringe por padrão aos diretórios uploads/ e docs/ do projeto (ou ALLOWED_FILE_DIRS),
      a menos que ALLOW_UNRESTRICTED_LOCAL_FILE_READ=true esteja definido.
    Retorna (Path | None, error_msg | None).
    """
    import os
    from pathlib import Path

    clean_path = str(file_path).strip().strip("'\"")
    if not clean_path or "\x00" in clean_path:
        return None, "[Erro: Caminho de arquivo inválido.]"

    path_obj = Path(clean_path).expanduser().resolve()

    # Bloqueio incondicional de arquivos sensíveis
    blocked_names = {".env", "credentials.json", "token.json", "id_rsa", "id_ed25519", "shadow", "passwd"}
    if path_obj.name.lower() in blocked_names or ".ssh" in path_obj.parts:
        return None, f"[Erro: Acesso negado ao arquivo protegido '{path_obj.name}'.]"

    if allowed_extensions and path_obj.suffix.lower() not in allowed_extensions:
        return None, f"[Erro: Extensão '{path_obj.suffix}' não permitida para esta ferramenta.]"

    unrestricted = os.environ.get("ALLOW_UNRESTRICTED_LOCAL_FILE_READ", "").strip().lower() in ("1", "true", "yes")
    if not unrestricted:
        project_root = Path(__file__).parent.parent.parent.resolve()
        allowed_roots = [
            (project_root / "uploads").resolve(),
            (project_root / "docs").resolve(),
            (Path.cwd() / "uploads").resolve(),
        ]
        extra_dirs = os.environ.get("ALLOWED_FILE_DIRS", "")
        for d in extra_dirs.split(os.pathsep):
            if d.strip():
                allowed_roots.append(Path(d.strip()).expanduser().resolve())

        if not any(path_obj.is_relative_to(root) for root in allowed_roots):
            return None, (
                f"[Erro: Acesso negado. Por segurança, arquivos devem estar em 'uploads/' ou 'docs/' "
                f"(caminho informado: '{clean_path}').]"
            )

    if not path_obj.exists():
        return None, f"[Erro: Arquivo não encontrado em '{clean_path}']"
    if not path_obj.is_file():
        return None, f"[Erro: O caminho informado não é um arquivo: '{clean_path}']"

    return path_obj, None

def extract_pdf_text(file_path: str, start_page: int = 1, end_page: Optional[int] = None, max_chars: int = 30000) -> str:
    """
    Extrai o conteúdo de texto de um arquivo PDF local usando pypdf (fallback PyPDF2).
    Suporta filtro por intervalo de páginas (start_page até end_page) e limite de caracteres.
    """
    try:
        from pypdf import PdfReader
    except ImportError:
        from PyPDF2 import PdfReader

    path_obj, err = _validate_local_file_path(file_path, allowed_extensions={".pdf"})
    if err:
        return err

    try:
        with open(path_obj, "rb") as f:
            reader = PdfReader(f)
            num_pages = len(reader.pages)
            if num_pages == 0:
                return f"[INFO] O arquivo PDF '{path_obj.name}' está vazio (0 páginas)."

            # Valida e ajusta intervalo de páginas
            s_page = max(1, min(int(start_page), num_pages))
            e_page = min(num_pages, int(end_page)) if end_page is not None else num_pages

            pages_text = []
            has_any_text = False
            for i in range(s_page, e_page + 1):
                page = reader.pages[i - 1]
                extracted = page.extract_text()
                if extracted and extracted.strip():
                    has_any_text = True
                    pages_text.append(f"--- Página {i}/{num_pages} ---\n{extracted.strip()}")
                else:
                    pages_text.append(f"--- Página {i}/{num_pages} ---\n[Sem texto legível nesta página]")

            full_text = "\n\n".join(pages_text)

            if not has_any_text:
                return (
                    f"[Aviso: O PDF '{path_obj.name}' (páginas {s_page} a {e_page} de {num_pages}) foi lido, "
                    f"mas nenhum texto legível foi extraído. O documento pode conter apenas imagens ou páginas digitalizadas]"
                )

            if max_chars and len(full_text) > max_chars:
                full_text = (
                    full_text[:max_chars]
                    + f"\n\n... [Texto truncado em {max_chars} caracteres. Use start_page/end_page para ler páginas específicas.]"
                )

            return full_text
    except Exception as e:
        return f"[Erro ao ler PDF '{file_path}': {str(e)}]"

def pdf_tool(file_path: str, start_page: int = 1, end_page: Optional[int] = None) -> str:
    """
    Ferramenta do agente para ler e analisar o conteúdo de arquivos PDF locais.
    Aceita start_page e end_page opcionais para focar em capítulos ou seções específicas.
    """
    from pathlib import Path
    result = extract_pdf_text(file_path, start_page=start_page, end_page=end_page)
    if result.startswith("[Erro"):
        return f"[ERRO] {result}"
    elif result.startswith("[Aviso") or result.startswith("[INFO]"):
        return result

    file_name = Path(str(file_path).strip().strip("'\"")).name
    page_info = f" (páginas {start_page} a {end_page})" if end_page else ""
    return f"[SUCCESS] PDF '{file_name}'{page_info} lido com sucesso!\n\n{result}"

# =====================================================================
# FERRAMENTAS E UTILITÁRIOS: TEXT-TO-SPEECH (TTS)
# =====================================================================

def tts_tool(text: str, voice: str = "francisca", title: str = "audio_resumo") -> str:
    """
    Sintetiza texto em áudio MP3 de alta fidelidade usando vozes neurais brasileiras (edge-tts),
    com fallback automático para gTTS caso o serviço principal falhe.
    """
    try:
        from meu_agente_cli import tts
        import os
        from pathlib import Path
        output_path = tts.synthesize_speech(text=text, voice=voice, title=title)
        engine = tts.get_last_tts_engine() or "edge-tts"
        size_bytes = os.path.getsize(output_path)
        size_kb = size_bytes / 1024
        file_name = Path(output_path).name
        voice_label = f"{voice.capitalize()} (edge-tts)" if engine == "edge-tts" else "Google TTS pt-BR (fallback automático)"
        return (
            f"[SUCCESS] Áudio narrado gerado com sucesso!\n"
            f"• Arquivo: {file_name}\n"
            f"• Caminho: {output_path}\n"
            f"• Tamanho: {size_kb:.1f} KB\n"
            f"• Voz utilizada: {voice_label}\n"
            f"O arquivo de áudio está pronto e disponível para reprodução ou envio direto."
        )
    except Exception as e:
        return f"[ERRO] Falha ao sintetizar áudio via TTS: {str(e)}"

# =====================================================================
# FERRAMENTAS E UTILITÁRIOS: GESTÃO DE AGENTES (META-AGENTE)
# =====================================================================

def manage_agents_tool(
    action: str,
    slug: Optional[str] = None,
    name: Optional[str] = None,
    icon: Optional[str] = None,
    description: Optional[str] = None,
    system_prompt: Optional[str] = None,
    instruction: Optional[str] = None
) -> str:
    """
    Ferramenta para o Meta-Agente listar, consultar, criar, atualizar e aprimorar agentes especializados.
    """
    from meu_agente_cli import db, llm
    action_clean = str(action).strip().lower()

    if action_clean == "list":
        agents = db.list_agents()
        active = db.get_active_agent_slug()
        lines = [f"📋 Agentes Cadastrados ({len(agents)} disponíveis):"]
        for a in agents:
            status = " [ATIVO ⭐]" if a["slug"] == active else ""
            lines.append(f"• {a['icon']} **{a['name']}** (`{a['slug']}`){status}: {a['description']}")
        return "\n".join(lines)

    elif action_clean in ("get_info", "info"):
        if not slug:
            return "[ERRO] Parâmetro 'slug' é obrigatório para consultar informações do agente."
        agent = db.get_agent(slug)
        if not agent:
            return f"[ERRO] Agente '{slug}' não encontrado."
        active = db.get_active_agent_slug()
        status = " (ATIVO)" if agent["slug"] == active else ""
        return (
            f"ℹ️ **Ficha Técnica do Agente: {agent['name']}** (`{agent['slug']}`){status}\n"
            f"• Ícone: {agent['icon']}\n"
            f"• Descrição: {agent['description']}\n"
            f"• Padrão do Sistema: {'Sim' if agent['is_default'] else 'Não'}\n"
            f"• Prompt de Sistema:\n```markdown\n{agent['system_prompt']}\n```"
        )

    elif action_clean == "create":
        if not slug or not name or not system_prompt:
            return "[ERRO] Para criar um agente, 'slug', 'name' e 'system_prompt' são obrigatórios."
        success = db.create_or_update_agent(
            slug=slug,
            name=name,
            icon=icon or "🤖",
            description=description or "",
            system_prompt=system_prompt,
            is_default=False
        )
        if success:
            return f"[SUCCESS] Agente '{name}' (`{slug}`) criado com sucesso! Use `/agent use {slug}` para ativá-lo."
        else:
            return f"[ERRO] Falha ao cadastrar o agente '{slug}' no banco de dados."

    elif action_clean in ("improve", "refine", "update_prompt"):
        if not slug:
            return "[ERRO] Parâmetro 'slug' é obrigatório para aprimorar o agente."
        agent = db.get_agent(slug)
        if not agent:
            return f"[ERRO] Agente '{slug}' não encontrado."
            
        current_prompt = agent["system_prompt"]
        
        if system_prompt:
            new_prompt = system_prompt
        elif instruction:
            meta_prompt = (
                f"Você é um Engenheiro de Prompts e Arquiteto de Agentes especialista.\n"
                f"Você precisa aprimorar o System Prompt de um agente chamado '{agent['name']}' ({agent['slug']}).\n\n"
                f"--- PROMPT ATUAL ---\n{current_prompt}\n\n"
                f"--- INSTRUÇÃO DE MELHORIA DO USUÁRIO ---\n{instruction}\n\n"
                f"Reescreva o System Prompt completo do agente incorporando de forma harmoniosa e profissional a melhoria solicitada.\n"
                f"Retorne EXCLUSIVAMENTE o novo texto do prompt completo, sem blocos de código ou explicações adicionais."
            )
            model = db.get_setting("active_model", "google/gemma-4-31b-qat")
            messages = [{"role": "system", "content": meta_prompt}, {"role": "user", "content": "Refine o prompt agora."}]
            try:
                new_prompt = llm.chat_completion(model, messages, stream=False).strip()
            except Exception as e:
                return f"[ERRO] Falha ao gerar melhoria de prompt via LLM: {e}"
        else:
            return "[ERRO] Forneça 'instruction' (o que deseja melhorar) ou 'system_prompt' (o prompt atualizado)."

        success = db.create_or_update_agent(
            slug=slug,
            name=name or agent["name"],
            icon=icon or agent["icon"],
            description=description or agent["description"],
            system_prompt=new_prompt,
            is_default=agent["is_default"]
        )
        if success:
            return (
                f"[SUCCESS] Agente '{agent['name']}' (`{slug}`) atualizado e aprimorado com sucesso!\n\n"
                f"Novo Prompt:\n```markdown\n{new_prompt}\n```"
            )
        else:
            return f"[ERRO] Falha ao salvar a atualização do agente '{slug}'."

    elif action_clean == "delete":
        if not slug:
            return "[ERRO] Parâmetro 'slug' é obrigatório para exclusão."
        if db.delete_agent(slug):
            return f"[SUCCESS] Agente '{slug}' excluído com sucesso."
        else:
            return f"[ERRO] Não foi possível excluir o agente '{slug}' (ele pode ser um agente protegido do sistema ou não existir)."

    return f"[ERRO] Ação '{action}' desconhecida para manage_agents_tool. Use: list | get_info | create | improve | delete."

def transcribe_audio_tool(file_path: str, context_length: Optional[int] = 2500) -> str:
    """
    Ferramenta de transcrição de áudio (PT-BR).
    Transcreve arquivos de áudio (M4A, MP3, WAV, etc.), salva a transcrição
    completa em um arquivo .txt e retorna o texto limitado ao context_length.
    """
    from meu_agente_cli.speech_to_text import transcrever_arquivo_audio
    
    audio_exts = {".wav", ".mp3", ".ogg", ".oga", ".m4a", ".flac", ".aac", ".opus", ".webm", ".mp4"}
    p, err = _validate_local_file_path(file_path, allowed_extensions=audio_exts)
    if err:
        return f"[ERRO] {err}"
        
    transcription = transcrever_arquivo_audio(str(p))
    if not transcription or not transcription.strip():
        return "[AVISO] Não foi possível extrair falas audíveis do arquivo."

    # Salva a transcrição completa em arquivo texto (.txt)
    output_txt = p.parent / f"{p.stem}_transcricao.txt"
    try:
        with open(output_txt, "w", encoding="utf-8") as f:
            f.write(transcription)
    except Exception as e:
        return f"[ERRO] Falha ao salvar transcrição em arquivo texto: {e}"

    # Limita o retorno conforme o tamanho de contexto definido
    retorno_texto = transcription
    if context_length and len(transcription) > context_length:
        retorno_texto = transcription[:context_length] + f"\n\n... [Texto truncado para caber no contexto. Transcrição completa em: {output_txt}]"

    return (
        f"[SUCCESS] Áudio transcrito com sucesso!\n"
        f"📄 Arquivo salvo: {output_txt}\n\n"
        f"Transcrição:\n{retorno_texto}"
    )

def manage_mcp_tool(
    action: str,
    name: Optional[str] = None,
    url: Optional[str] = None,
    api_key: Optional[str] = None,
    transport: str = "sse",
    headers: Optional[dict] = None
) -> str:
    """Gerencia servidores MCP (salvar, listar, testar, remover, sincronizar)."""
    import meu_agente_cli.db as db
    from meu_agente_cli import mcp_client
    
    action_clean = (action or "").strip().lower()

    if action_clean in ("save", "add", "configure"):
        if not name or not url:
            return "[ERRO] Parâmetros obrigatórios ausentes: 'name' e 'url' devem ser informados para salvar o servidor MCP."
        
        name_clean = name.strip().lower()
        success = db.save_mcp_server(name=name_clean, url=url, api_key=api_key, transport=transport, headers=headers)
        if not success:
            return f"[ERRO] Falha ao gravar configurações do servidor MCP '{name_clean}' no banco de dados."
        
        # Testa a conexão imediatamente
        test_ok, test_msg, tools = mcp_client.test_mcp_connection(url, api_key, transport, headers)
        if test_ok:
            tool_names = [t["name"] for t in tools]
            mcp_client.fetch_server_tools({"name": name_clean, "url": url, "api_key": api_key, "transport": transport, "headers": headers}, force_refresh=True)
            return (
                f"[SUCCESS] Servidor MCP '{name_clean}' salvo e conectado com sucesso!\n"
                f"🔗 URL: {url}\n"
                f"🛠️ Ferramentas Descobertas ({len(tools)}): {', '.join(tool_names) if tool_names else 'Nenhuma ferramenta exposta'}\n"
                f"As ferramentas foram registradas dinamicamente e já podem ser usadas pelo agente e subagentes."
            )
        else:
            return (
                f"[AVISO] Servidor MCP '{name_clean}' salvo no banco, mas o teste inicial de conexão falhou:\n"
                f"{test_msg}\n"
                f"Verifique se o serviço está em execução na URL informada."
            )

    elif action_clean in ("list", "ls"):
        servers = db.list_mcp_servers()
        if not servers:
            return "Nenhum servidor MCP cadastrado no momento. Use a ação 'save' para cadastrar."
        
        lines = ["=== SERVIDORES MCP CADASTRADOS ==="]
        for s in servers:
            status = "🟢 Ativo" if s["is_active"] else "🔴 Inativo"
            has_key = "Sim (configurada)" if s.get("api_key") else "Não"
            lines.append(f"- Nome: {s['name']} | Status: {status} | URL: {s['url']} | Chave API: {has_key} | Transporte: {s['transport']}")
        return "\n".join(lines)

    elif action_clean == "test":
        if not name:
            return "[ERRO] Informe o 'name' do servidor MCP para testar."
        server_data = db.get_mcp_server(name)
        if not server_data:
            return f"[ERRO] Servidor MCP '{name}' não encontrado no banco de dados."
        
        test_ok, test_msg, tools = mcp_client.test_mcp_connection(
            server_data["url"], server_data.get("api_key"), server_data.get("transport", "sse"), server_data.get("headers")
        )
        if test_ok:
            tool_names = [t["name"] for t in tools]
            return f"[SUCCESS] Conexão com '{name}' bem-sucedida!\nFerramentas ({len(tools)}): {', '.join(tool_names)}"
        else:
            return f"[ERRO] Falha na conexão com '{name}': {test_msg}"

    elif action_clean in ("remove", "delete"):
        if not name:
            return "[ERRO] Informe o 'name' do servidor MCP para remover."
        if db.delete_mcp_server(name):
            return f"[SUCCESS] Servidor MCP '{name}' removido com sucesso."
        else:
            return f"[ERRO] Servidor MCP '{name}' não encontrado ou erro na exclusão."

    elif action_clean == "sync":
        all_tools = mcp_client.sync_all_active_tools(force_refresh=True)
        total = sum(len(t) for t in all_tools.values())
        return f"[SUCCESS] Sincronização concluída! {total} ferramentas ativas em {len(all_tools)} servidores MCP."

    elif action_clean in ("list_tools", "tools", "get_tools", "consultar_ferramentas"):
        # Consulta e lista detalhadamente as ferramentas disponíveis nos servidores MCP
        target_server = None
        if name:
            target_server = db.get_mcp_server(name)
            if not target_server:
                return f"[ERRO] Servidor MCP '{name}' não encontrado no banco de dados."
        
        servers_to_inspect = [target_server] if target_server else db.list_mcp_servers(only_active=True)
        if not servers_to_inspect:
            return "Nenhum servidor MCP ativo encontrado para listar ferramentas."
            
        lines = []
        for s in servers_to_inspect:
            s_name = s["name"]
            tools_list = mcp_client.fetch_server_tools(s)
            lines.append(f"=== FERRAMENTAS DO SERVIDOR MCP '{s_name.upper()}' ({len(tools_list)} disponíveis) ===")
            lines.append(f"🔗 Endpoint: {s['url']}\n")
            if not tools_list:
                lines.append("  (Nenhuma ferramenta retornada pelo servidor ou falha na conexão)")
                continue
                
            for idx, t in enumerate(tools_list, 1):
                t_name = t["name"]
                t_desc = t.get("description", "Sem descrição informada.")
                schema = t.get("input_schema", {})
                props = schema.get("properties", {})
                reqs = schema.get("required", [])
                
                param_strs = []
                for p_name, p_def in props.items():
                    p_type = p_def.get("type", "any")
                    is_req = "obrigatório" if p_name in reqs else "opcional"
                    p_desc = p_def.get("description", "")
                    if p_desc:
                        param_strs.append(f"    - `{p_name}` ({p_type}, {is_req}): {p_desc}")
                    else:
                        param_strs.append(f"    - `{p_name}` ({p_type}, {is_req})")
                        
                lines.append(f"{idx}. **`{t_name}`** (Alias completo: `mcp_{s_name}_{t_name}`)")
                lines.append(f"   📝 {t_desc}")
                if param_strs:
                    lines.append("   ⚙️ Parâmetros:")
                    lines.extend(param_strs)
                else:
                    lines.append("   ⚙️ Parâmetros: Nenhum (chamada sem argumentos)")
                lines.append("")
                
        return "\n".join(lines)

    elif action_clean in ("describe_tool", "tool_info"):
        if not name:
            return "[ERRO] Informe o 'name' da ferramenta ou do servidor."
        active_servers = db.list_mcp_servers(only_active=True)
        for s in active_servers:
            tools_list = mcp_client.fetch_server_tools(s)
            for t in tools_list:
                if t["name"].lower() == name.lower() or f"mcp_{s['name']}_{t['name']}".lower() == name.lower():
                    schema_json = json.dumps(t.get("input_schema", {}), indent=2, ensure_ascii=False)
                    return f"Detalhes da Ferramenta MCP '{t['name']}' ({s['name'].upper()}):\nDescrição: {t.get('description', '')}\nSchema JSON:\n{schema_json}"
        return f"[ERRO] Ferramenta '{name}' não encontrada nos servidores MCP ativos."

    else:
        return f"[ERRO] Ação '{action}' desconhecida. Use: save, list, list_tools, test, remove, sync."

def execute_mcp_tool(tool_name: str, args: dict) -> str:
    """
    Roteia chamadas de ferramentas dinâmicas de MCP com resolução resiliente:
    Aceita prefixos mcp_{server}_{tool}, mcp_{tool} ou o nome direto da ferramenta ({tool}).
    """
    from meu_agente_cli import mcp_client
    import meu_agente_cli.db as db

    active_servers = db.list_mcp_servers(only_active=True)
    if not active_servers:
        return "[ERRO] Nenhum servidor MCP ativo encontrado no momento."

    # 1. Se começar com mcp_
    if tool_name.startswith("mcp_"):
        raw = tool_name[4:]  # Remove o prefixo mcp_
        
        # Tenta casar primeiro com os servidores ativos conhecidos
        for s in active_servers:
            s_name = s["name"].lower()
            if raw.lower().startswith(f"{s_name}_"):
                actual_tool = raw[len(s_name) + 1:]
                return mcp_client.call_mcp_tool(s["name"], actual_tool, args)
                
            # Variações sem underscore (ex: flow_crm vs flowcrm)
            s_var = s_name.replace("_", "")
            if raw.lower().startswith(f"{s_var}_"):
                actual_tool = raw[len(s_var) + 1:]
                return mcp_client.call_mcp_tool(s["name"], actual_tool, args)

        # Se não casou com prefixo de servidor específico, tenta achar o nome direto em todos os servidores
        # Ex: mcp_get_dashboard ou mcp_list_tasks
        for s in active_servers:
            tools = mcp_client.fetch_server_tools(s)
            for t in tools:
                if t["name"].lower() == raw.lower():
                    return mcp_client.call_mcp_tool(s["name"], t["name"], args)

    # 2. Se for o nome nativo da ferramenta (sem mcp_)
    # Ex: get_dashboard, list_tasks, list_clients, schedule_meeting
    for s in active_servers:
        tools = mcp_client.fetch_server_tools(s)
        for t in tools:
            if t["name"].lower() == tool_name.lower():
                return mcp_client.call_mcp_tool(s["name"], t["name"], args)

    # 3. Fallback de split básico
    if tool_name.startswith("mcp_"):
        parts = tool_name[4:].split("_", 1)
        if len(parts) == 2:
            return mcp_client.call_mcp_tool(parts[0], parts[1], args)

    return f"[ERRO] Ferramenta MCP '{tool_name}' não encontrada nos servidores ativos."

