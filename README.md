# Meu Agente CLI (BROMA Agent) 🤖⚡

O **Meu Agente CLI** é um assistente pessoal autônomo construído em Python, com três interfaces integradas (**Console CLI Rich**, **Terminal Web FastAPI** e **Bot do Telegram**), persistência em **PostgreSQL**, suporte dinâmico a **servidores MCP (Model Context Protocol)**, múltiplos provedores de **LLM com failover automático** e agendador de subagentes em segundo plano.

Gerenciado com `uv` para instalação rápida e isolamento de ambiente.

---

## 🌟 Principais Funcionalidades

### 1. 🧠 Orquestrador Unificado (`AgentRunner`) & Multi-LLM com Failover
* **Múltiplos Provedores**: Suporte a **LM Studio** (local), **OpenAI**, **Google Gemini**, **Anthropic Claude**, **DeepSeek**, **Alibaba Qwen**, **Moonshot Kimi**, **Cloudflare Workers AI** e endpoints customizados compatíveis com OpenAI.
* **Failover Automático**: Caso o LLM principal falhe ou fique offline, alterna automaticamente para o **LLM de Backup** configurado, emitindo aviso transparente.
* **Streaming em Tempo Real**: Renderização Rich Markdown no console e streaming incremental de tokens via **Server-Sent Events (SSE)** no Terminal Web.
* **Memória de Longo Prazo & Perfil**: Notas persistentes (`/notes`) e extração silenciosa periódica do perfil do usuário no PostgreSQL (com pool de conexões thread-safe).

### 2. 🔌 Integrações Dinâmicas via MCP (Model Context Protocol)
* Conexão com servidores MCP externos via **SSE** ou **HTTP JSON-RPC** (ex.: finanças pessoais, CRM, CMMS e outras APIs).
* Descoberta automática de ferramentas, sanitização de argumentos pelo `inputSchema`, suporte a `prompt_hint` personalizado por servidor e gerenciamento via `/mcp` ou Terminal Web.

### 3. 🤖 Central de Agentes Especialistas (Agent Hub)
* Alterne rapidamente entre personas especializadas (`geral`, `estudo`, `crm` ou agentes customizados) via `/agent`, Telegram ou Terminal Web.
* Criação e refinamento de prompts assistidos por IA (`/agent create`, `/agent improve`).

### 4. 🌐 Terminal Web Ultraleve (FastAPI — BROMA Agent)
* Interface estilo terminal (`http://localhost:7860` em produção ou `http://localhost:7861` em dev) substituindo o dashboard Gradio legado.
* **Autenticação Integrada**: Proteção em `/api/*` via cookie `HttpOnly` (`/api/auth/login`), `Authorization: Bearer <WEB_AUTH_TOKEN>`, `X-API-Key` ou Basic Auth (aceitando `WEB_AUTH_TOKEN` ou a Senha de Segurança).
* **Visões Integradas**: Chat com streaming SSE, Sessões, Notas & Memória, Agentes Especialistas, Servidores MCP (com teste seguro no backend sem expor `api_key`), Cron Jobs + Histórico (`cron_job_logs`), Skills/Ferramentas, Canais, Configurações de Runtime e Logs em tempo real.

### 5. ✈️ Bot do Telegram Multimodal
* **Restrito a IDs autorizados** (`TELEGRAM_AUTHORIZED_USER_IDS`).
* **Áudio e Reuniões**: Transcrição automática via `ffmpeg` + Google Speech Recognition, gravação no banco (`audio_transcriptions`) e ações rápidas de resumo (`/reunioes`, `/transcrever`).
* **Visão e Documentos**: Leitura multimodal de imagens/comprovantes e extração segura de PDF, DOCX, XLSX, CSV e texto (com proteção contra Path Traversal).
* **Síntese de Voz (TTS)**: Geração e envio automático de áudios `.mp3` com vozes neurais brasileiras (`edge-tts`).

### 6. ⏰ Subagentes Agendados (Cron Jobs)
* Execução periódica assíncrona em **Horário de Brasília (BRT)** com reivindicação atômica via `FOR UPDATE SKIP LOCKED` no PostgreSQL (seguro para múltiplos containers/workers).
* Logs isolados na tabela dedicada `cron_job_logs` (sem poluir `user_notes`), consultáveis via `/api/cron/logs` e na aba **CRON** do Terminal Web.

### 7. 🛡️ Segurança Reforçada
* **Whitelist CLI com Assinatura RSA**: Comandos seguros rodam sem shell (`shlex.split` + `shell=False`); comandos adicionais em `safe_commands.json` exigem assinatura RSA via `/unsafe sign`.
* **Senhas com PBKDF2-HMAC-SHA256**: Salt aleatório por registro e comparação em tempo constante (`hmac.compare_digest`), com upgrade automático de hashes legados.
* **Proteções nas Ferramentas e Web**: Calculadora baseada em **AST** (sem `eval`, protegida contra DoS), validação de caminhos locais em leitura de PDFs/áudios, proteção anti-SSRF em endpoints MCP e backups criptografados com AES-256 (Fernet) + Gzip (`/backup`, `/restore`).

---

## 🛠️ Requisitos & Configuração

1. Copie `.env.example` para `.env` e preencha suas credenciais:
   ```bash
   cp .env.example .env
   ```
2. Variáveis principais:
   * `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD` — conexão com o PostgreSQL.
   * `LM_STUDIO_URL` — endereço do LM Studio local/rede (ex.: `http://host.docker.internal:1234`).
   * `TELEGRAM_BOT_TOKEN` e `TELEGRAM_AUTHORIZED_USER_IDS` — credenciais do bot do Telegram.
   * `SECURITY_PASSWORD` — senha inicial para boot headless/Docker.
   * `WEB_AUTH_TOKEN` — token de autenticação do Terminal Web FastAPI (se vazio, o login web aceita a `SECURITY_PASSWORD`).
   * `CLOUDFLARE_ACCOUNT_ID` e `CLOUDFLARE_API_TOKEN` — opcionais para backup LLM via Cloudflare Workers AI.

---

## 🚀 Como Executar

### Desenvolvimento Local (com `uv`)
```bash
# Console CLI interativo
uv run --no-dev meu-agente-cli

# Terminal Web FastAPI (porta 7860)
uv run --no-dev python -m meu_agente_cli.web.server

# Bot do Telegram (inclui scheduler cron em segundo plano)
uv run --no-dev python -m meu_agente_cli.telegram_app
```

### Docker Compose
* **Desenvolvimento (`compose.dev.yml`)** — expõe o Terminal Web em `http://localhost:7861`:
  ```bash
  docker compose -f compose.dev.yml up -d --build
  docker compose -f compose.dev.yml run --rm agent
  ```
* **Produção (`compose.yml`)** — conecta nas redes externas `postgres_network` e `web_network`:
  ```bash
  docker compose up -d --build
  ```

### Backup & Restauração do Banco
Os scripts em `scripts/` detectam automaticamente o container PostgreSQL ativo (`postgres` ou `postgres_dev`, configurável via `DB_CONTAINER`):
```bash
./scripts/export_db.sh
./scripts/restore_db.sh
```
*(No Windows PowerShell: `.\scripts\export_db.ps1` e `.\scripts\restore_db.ps1`.)*

---

## ⌨️ Principais Comandos de Barra (Console)

* `/help` — Lista todos os comandos disponíveis.
* `/agent [list|use|info|create|improve|delete]` — Gerencia agentes especialistas.
* `/mcp [list|add|test|toggle|sync|delete]` — Gerencia servidores MCP e descoberta de ferramentas.
* `/models` — Configura LLM Principal, LLM de Backup (failover) e testa conectividade.
* `/status` — Exibe agente ativo, provedor/modelo principal e backup, e modo de segurança.
* `/clear` e `/history <limite>` — Limpa ou ajusta a janela de contexto de chat.
* `/notes` — Lista anotações salvas na memória de longo prazo.
* `/cron [add|delete]` — Lista, cria ou remove tarefas agendadas.
* `/web` — Inicia o Terminal Web FastAPI.
* `/safe` e `/unsafe [sign]` — Alterna Modo Seguro ou assina `safe_commands.json` com RSA.
* `/backup [senha]` e `/restore [caminho]` — Exporta ou restaura backup criptografado do banco.
* `/exit` ou `/quit` — Encerra o assistente.

---

## 🧪 Testes

Execute a suíte de testes unitários (isolada, sem dependência de banco ou rede externa):
```bash
uv run --no-dev python -m unittest tests/test_web_server.py tests/test_p0_p1_fixes.py tests/test_p2_architecture.py tests/test_p3_polish.py -v
```
