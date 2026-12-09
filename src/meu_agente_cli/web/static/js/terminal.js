/**
 * BROMA AGENT — TERMINAL CLIENT
 * JavaScript Vanilla ultraleve, reativo, com suporte a histórico via teclado (↑/↓)
 */

// Estado da Aplicação
const state = {
  activeView: 'chat',
  commandHistory: [],
  historyIndex: -1,
  lastAssistantResponse: '',
  isProcessing: false,
  autoRefreshLogsInterval: null
};

// =====================================================================
// INICIALIZAÇÃO
// =====================================================================

document.addEventListener('DOMContentLoaded', async () => {
  initNavigation();
  initResponsiveDrawers();
  initTerminalInput();
  initActionButtons();
  initAuthControls();
  const isAuthed = await checkAuthAndBootstrap();
  if (isAuthed) {
    loadInitialData();
    focusChatInputIfDesktop();
  }
});

function loadInitialData() {
  loadSystemStatus();
  loadChatHistory();
  loadSessions();
  loadToolsCatalog();
  loadQuickLlmPicker();
}

function showAuthModal(errorText = '') {
  const modal = document.getElementById('auth-modal');
  const errEl = document.getElementById('auth-error-msg');
  if (errEl) {
    errEl.textContent = errorText;
    errEl.style.display = errorText ? 'block' : 'none';
  }
  if (modal) {
    modal.style.display = 'flex';
    const inp = document.getElementById('input-auth-secret');
    if (inp) setTimeout(() => inp.focus(), 50);
  }
}

async function apiFetch(url, options = {}) {
  const res = await fetch(url, { credentials: 'same-origin', ...options });
  if (res.status === 401) {
    showAuthModal('Sessão não autenticada ou expirada. Informe o WEB_AUTH_TOKEN ou sua Senha de Segurança.');
  }
  return res;
}

function hideAuthModal() {
  const modal = document.getElementById('auth-modal');
  if (modal) modal.style.display = 'none';
}

async function checkAuthAndBootstrap() {
  try {
    const res = await fetch('/api/auth/status');
    const data = await res.json();
    if (!data.authenticated) {
      showAuthModal();
      return false;
    }
    hideAuthModal();
    return true;
  } catch (err) {
    console.error('Erro ao verificar autenticação:', err);
    return true;
  }
}

function initAuthControls() {
  const form = document.getElementById('form-auth-login');
  if (form) {
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      const input = document.getElementById('input-auth-secret');
      const secret = input ? input.value.trim() : '';
      if (!secret) return;
      try {
        const res = await fetch('/api/auth/login', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ secret })
        });
        const data = await res.json();
        if (res.ok && data.success) {
          if (input) input.value = '';
          hideAuthModal();
          loadInitialData();
        } else {
          showAuthModal(data.detail || 'Credenciais inválidas.');
        }
      } catch (err) {
        showAuthModal(`Erro de conexão: ${err.message}`);
      }
    });
  }

  const btnLogout = document.getElementById('btn-logout');
  if (btnLogout) {
    btnLogout.addEventListener('click', async () => {
      try {
        await fetch('/api/auth/logout', { method: 'POST' });
      } catch (_) {}
      showAuthModal('Sessão encerrada. Faça login novamente.');
    });
  }
}

// =====================================================================
// DRAWERS RESPONSIVOS (MOBILE & TABLET)
// =====================================================================

function isCompactViewport() {
  return window.innerWidth <= 768 || (window.matchMedia && window.matchMedia('(pointer: coarse)').matches);
}

function focusChatInputIfDesktop() {
  if (isCompactViewport()) return;
  setTimeout(() => {
    const input = document.getElementById('terminal-input');
    if (input) input.focus();
  }, 50);
}

function closeDrawers() {
  const left = document.getElementById('sidebar-left') || document.querySelector('.sidebar-left');
  const right = document.getElementById('sidebar-right') || document.querySelector('.sidebar-right');
  const backdrop = document.getElementById('drawer-backdrop');
  const btnMenu = document.getElementById('btn-mobile-menu');
  const btnPanel = document.getElementById('btn-mobile-panel');

  if (left) left.classList.remove('drawer-open');
  if (right) right.classList.remove('drawer-open');
  if (backdrop) {
    backdrop.classList.remove('visible');
    backdrop.setAttribute('aria-hidden', 'true');
  }
  if (btnMenu) btnMenu.setAttribute('aria-expanded', 'false');
  if (btnPanel) btnPanel.setAttribute('aria-expanded', 'false');
}

function openDrawer(side) {
  if (side === 'left' && window.innerWidth > 768) return;
  if (side === 'right' && window.innerWidth > 1024) return;

  const left = document.getElementById('sidebar-left') || document.querySelector('.sidebar-left');
  const right = document.getElementById('sidebar-right') || document.querySelector('.sidebar-right');
  const backdrop = document.getElementById('drawer-backdrop');
  const btnMenu = document.getElementById('btn-mobile-menu');
  const btnPanel = document.getElementById('btn-mobile-panel');

  const target = side === 'left' ? left : right;
  const alreadyOpen = target && target.classList.contains('drawer-open');

  closeDrawers();
  if (alreadyOpen || !target) return;

  target.classList.add('drawer-open');
  if (backdrop) {
    backdrop.classList.add('visible');
    backdrop.setAttribute('aria-hidden', 'false');
  }
  if (side === 'left' && btnMenu) btnMenu.setAttribute('aria-expanded', 'true');
  if (side === 'right' && btnPanel) btnPanel.setAttribute('aria-expanded', 'true');
}

function initResponsiveDrawers() {
  const btnMenu = document.getElementById('btn-mobile-menu');
  const btnPanel = document.getElementById('btn-mobile-panel');
  const btnCloseLeft = document.getElementById('btn-close-left');
  const btnCloseRight = document.getElementById('btn-close-right');
  const backdrop = document.getElementById('drawer-backdrop');

  if (btnMenu) btnMenu.addEventListener('click', () => openDrawer('left'));
  if (btnPanel) btnPanel.addEventListener('click', () => openDrawer('right'));
  if (btnCloseLeft) btnCloseLeft.addEventListener('click', closeDrawers);
  if (btnCloseRight) btnCloseRight.addEventListener('click', closeDrawers);
  if (backdrop) backdrop.addEventListener('click', closeDrawers);

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      closeDrawers();
    }
  });

  if (window.matchMedia) {
    const desktopMq = window.matchMedia('(min-width: 1025px)');
    const onViewportChange = (e) => {
      if (e.matches) closeDrawers();
    };
    if (desktopMq.addEventListener) {
      desktopMq.addEventListener('change', onViewportChange);
    } else if (desktopMq.addListener) {
      desktopMq.addListener(onViewportChange);
    }
  }
}

// =====================================================================
// NAVEGAÇÃO DE VIEWS (SIDEBAR ESQUERDA)
// =====================================================================

function initNavigation() {
  const navItems = document.querySelectorAll('.nav-item');
  navItems.forEach(item => {
    item.addEventListener('click', () => {
      const view = item.getAttribute('data-view');
      switchView(view);
    });
  });

  // Toggle recolher menu esquerdo
  const btnToggle = document.getElementById('btn-toggle-left');
  if (btnToggle) {
    btnToggle.addEventListener('click', () => {
      document.querySelector('.sidebar-left').classList.toggle('collapsed');
    });
  }
}

function switchView(viewName) {
  state.activeView = viewName;
  closeDrawers();

  // Atualiza botões da navegação
  document.querySelectorAll('.nav-item').forEach(btn => {
    if (btn.getAttribute('data-view') === viewName) {
      btn.classList.add('active');
    } else {
      btn.classList.remove('active');
    }
  });

  // Alterna painéis
  document.querySelectorAll('.view-panel').forEach(panel => {
    panel.classList.remove('active');
  });

  const targetPanel = document.getElementById(`view-${viewName}`);
  if (targetPanel) {
    targetPanel.classList.add('active');
  } else {
    // Fallback se não houver view específica
    document.getElementById('view-chat').classList.add('active');
  }

  // Atualiza título no cabeçalho
  const titleMap = {
    chat: 'Chat',
    sessions: 'Sessions History',
    notes: 'Files & Memory',
    llms: 'LLMs & Token Usage',
    agents: 'Specialist Agents',
    logs: 'System Logs',
    cron: 'Cron Scheduled Jobs',
    skills: 'Skills & Native Tools',
    mcp: 'MCP Servers',
    channels: 'Channels (Telegram & CLI)',
    config: 'Agent Configuration',
    docs: 'Documentation'
  };
  document.getElementById('current-view-title').textContent = titleMap[viewName] || 'Chat';

  // Para o auto-refresh de logs ao sair da aba de logs
  if (viewName !== 'logs' && state.autoRefreshLogsInterval) {
    clearInterval(state.autoRefreshLogsInterval);
    state.autoRefreshLogsInterval = null;
  }

  // Carrega dados sob demanda da view
  if (viewName === 'notes') loadNotes();
  if (viewName === 'mcp') loadMcpServers();
  if (viewName === 'llms') loadLlmsView();
  if (viewName === 'agents') loadAgents();
  if (viewName === 'cron') {
    loadCronJobs();
    loadCronLogs();
  }
  if (viewName === 'sessions') loadSessions();
  if (viewName === 'channels' || viewName === 'config') loadConfigAndChannels();
  if (viewName === 'logs') {
    loadLogs();
    const chk = document.getElementById('auto-refresh-logs');
    if (chk && chk.checked && !state.autoRefreshLogsInterval) {
      state.autoRefreshLogsInterval = setInterval(loadLogs, 5000);
    }
  }
  if (viewName === 'chat') {
    focusChatInputIfDesktop();
  }
}

// =====================================================================
// TERMINAL INPUT & HISTÓRICO DE TECLADO (↑ / ↓ / CTRL+L)
// =====================================================================

function adjustInputHeight(el) {
  if (!el) return;
  el.style.height = 'auto';
  const newHeight = Math.min(Math.max(el.scrollHeight, 20), 180);
  el.style.height = `${newHeight}px`;
}

function initTerminalInput() {
  const input = document.getElementById('terminal-input');
  const btnSubmit = document.getElementById('btn-submit-prompt');

  if (!input) return;

  // Auto-redimensionamento dinâmico ao digitar ou colar texto
  input.addEventListener('input', () => {
    adjustInputHeight(input);
  });

  // Tratamento de teclas: Enter para enviar, Shift+Enter para quebra de linha
  input.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      if (e.shiftKey) {
        // Shift+Enter: insere quebra de linha e expande a caixa
        setTimeout(() => adjustInputHeight(input), 0);
      } else {
        // Enter simples: envia a mensagem
        e.preventDefault();
        submitTerminalPrompt();
      }
    } else if (e.key === 'ArrowUp') {
      // Se não for texto multilinhas, navega no histórico
      if (!input.value.includes('\n')) {
        e.preventDefault();
        if (state.commandHistory.length > 0) {
          if (state.historyIndex < state.commandHistory.length - 1) {
            state.historyIndex++;
          }
          input.value = state.commandHistory[state.commandHistory.length - 1 - state.historyIndex] || '';
          adjustInputHeight(input);
        }
      }
    } else if (e.key === 'ArrowDown') {
      // Se não for texto multilinhas, navega no histórico
      if (!input.value.includes('\n')) {
        e.preventDefault();
        if (state.historyIndex > 0) {
          state.historyIndex--;
          input.value = state.commandHistory[state.commandHistory.length - 1 - state.historyIndex] || '';
          adjustInputHeight(input);
        } else if (state.historyIndex === 0) {
          state.historyIndex = -1;
          input.value = '';
          adjustInputHeight(input);
        }
      }
    } else if (e.ctrlKey && e.key.toLowerCase() === 'l') {
      e.preventDefault();
      clearTerminalScreen();
    }
  });

  if (btnSubmit) {
    btnSubmit.addEventListener('click', submitTerminalPrompt);
  }
}

function insertPrompt(text) {
  const input = document.getElementById('terminal-input');
  if (input) {
    input.value = text;
    adjustInputHeight(input);
    input.focus();
  }
}

// =====================================================================
// EXECUÇÃO DO PROMPT & STREAMING DE RESPOSTA
// =====================================================================

async function submitTerminalPrompt() {
  const input = document.getElementById('terminal-input');
  const text = input.value.trim();

  if (!text || state.isProcessing) return;

  // Adiciona ao histórico do terminal
  state.commandHistory.push(text);
  state.historyIndex = -1;
  input.value = '';
  adjustInputHeight(input);

  // Tratamento de comandos especiais do terminal
  if (text.toLowerCase() === '/clear' || text.toLowerCase() === 'clear') {
    clearTerminalScreen();
    return;
  }
  if (text.toLowerCase() === '.. tools' || text.toLowerCase() === '/tools') {
    switchView('skills');
    return;
  }
  if (text.toLowerCase() === '.. skills' || text.toLowerCase() === '/mcp') {
    switchView('mcp');
    return;
  }

  // Renderiza a pergunta do usuário no fluxo do terminal
  appendUserMessage(text);
  state.isProcessing = true;
  updateStatusTicker('Executando agente... | verificando ferramentas');

  // Cria o bloco da resposta do assistente com cursor piscante
  const assistantEntry = createAssistantEntry();
  const contentEl = assistantEntry.querySelector('.stream-assistant-content');
  const cursorEl = assistantEntry.querySelector('.stream-cursor');

  scrollToBottom();

  try {
    // Inicia chamada SSE ou POST
    const response = await apiFetch('/api/chat/stream', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ message: text })
    });

    if (response.status === 401) {
      showAuthModal('Sessão expirada ou não autenticada. Faça login novamente.');
      throw new Error('Autenticação necessária (HTTP 401)');
    }
    if (!response.ok) {
      throw new Error(`HTTP ${response.status}: ${response.statusText}`);
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder('utf-8');
    let buffer = '';
    let finalContent = '';

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split('\n\n');
      buffer = lines.pop(); // Guarda pedaço incompleto

      for (const line of lines) {
        if (line.startsWith('data: ')) {
          try {
            const data = JSON.parse(line.substring(6));
            if (data.type === 'status') {
              updateStatusTicker(`- ${data.content}`);
            } else if (data.type === 'tool_start') {
              updateStatusTicker(`⚙ executando ${data.tool || 'ferramenta'}...`);
            } else if (data.type === 'tool_end') {
              updateStatusTicker(`✓ ${data.tool || 'ferramenta'} concluída | formulando resposta...`);
            } else if (data.type === 'failover') {
              updateStatusTicker(`⚠ failover LLM -> ${data.backup || 'backup'}`);
            } else if (data.type === 'token') {
              finalContent += data.content || '';
              contentEl.innerHTML = formatTerminalMarkdown(finalContent);
              state.lastAssistantResponse = finalContent;
              scrollToBottom();
            } else if (data.type === 'response') {
              finalContent = data.content;
              contentEl.innerHTML = formatTerminalMarkdown(finalContent);
              state.lastAssistantResponse = finalContent;
              scrollToBottom();
            } else if (data.type === 'usage') {
              const estTag = data.is_estimated ? ' ~est' : '';
              updateStatusTicker(
                `ready | tokens: +${formatNumber(data.input_tokens)} in / +${formatNumber(data.output_tokens)} out (${formatNumber(data.total_tokens)}${estTag})`
              );
              loadSystemStatus();
            } else if (data.type === 'error') {
              finalContent = data.content;
              contentEl.innerHTML = `<span style="color: var(--red);">${escapeHtml(finalContent)}</span>`;
            }
          } catch (err) {
            console.error('Erro ao parsear chunk SSE:', err);
          }
        }
      }
    }

    if (cursorEl) cursorEl.remove();
    updateStatusTicker('ready | gemma 4 31b | 1 session');
  } catch (err) {
    console.error('Falha na comunicação com o backend:', err);
    if (cursorEl) cursorEl.remove();
    contentEl.innerHTML = `<span style="color: var(--red);">⚠️ Erro de conexão com o agente: ${escapeHtml(err.message)}</span>`;
    updateStatusTicker('error | falha na conexão');
  } finally {
    state.isProcessing = false;
    scrollToBottom();
    loadSessions(); // Atualiza contador de mensagens
  }
}

function appendUserMessage(text) {
  const stream = document.getElementById('terminal-stream');
  const entry = document.createElement('div');
  entry.className = 'stream-entry';
  entry.innerHTML = `
    <div class="stream-user">
      <span class="prompt-prefix">&gt;</span>
      <span>${escapeHtml(text)}</span>
    </div>
  `;
  stream.appendChild(entry);
}

function createAssistantEntry() {
  const stream = document.getElementById('terminal-stream');
  const entry = document.createElement('div');
  entry.className = 'stream-entry';
  entry.innerHTML = `
    <div class="stream-assistant">
      <div class="stream-assistant-content"></div>
      <span class="stream-cursor blinking-cursor">█</span>
    </div>
  `;
  stream.appendChild(entry);
  return entry;
}

function updateStatusTicker(text) {
  const el = document.getElementById('agent-status-ticker');
  if (el) el.textContent = text;
}

function clearTerminalScreen() {
  const stream = document.getElementById('terminal-stream');
  if (stream) stream.innerHTML = '';
  // Limpa também no banco de dados via API
  fetch('/api/chat/clear', { method: 'POST' }).catch(console.error);
}

function scrollToBottom() {
  const canvas = document.getElementById('terminal-canvas');
  if (canvas) {
    canvas.scrollTop = canvas.scrollHeight;
  }
}

// Formatação básica de markdown para terminal (bold, code, links)
function formatTerminalMarkdown(text) {
  if (!text) return '';
  let out = escapeHtml(text);
  
  // Blocos de código ```
  out = out.replace(/```([\s\S]*?)```/g, '<pre><code>$1</code></pre>');
  // Código inline `
  out = out.replace(/`([^`]+)`/g, '<code>$1</code>');
  // Negrito **
  out = out.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
  // Quebras de linha
  out = out.replace(/\n/g, '<br>');

  return out;
}

function escapeHtml(str) {
  if (str === null || str === undefined) return '';
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#039;');
}

// =====================================================================
// BOTÕES DE AÇÃO DO TERMINAL
// =====================================================================

function initActionButtons() {
  // Limpar conversa
  const btnClear = document.getElementById('btn-clear-terminal');
  if (btnClear) btnClear.addEventListener('click', clearTerminalScreen);

  // Copiar última resposta
  const btnCopy = document.getElementById('btn-copy-last');
  if (btnCopy) {
    btnCopy.addEventListener('click', () => {
      if (state.lastAssistantResponse) {
        navigator.clipboard.writeText(state.lastAssistantResponse);
        const originalText = btnCopy.textContent;
        btnCopy.textContent = '✓ copied!';
        setTimeout(() => { btnCopy.textContent = originalText; }, 1500);
      }
    });
  }

  // Novo Chat (+ New Chat)
  const btnNewChat = document.getElementById('btn-new-chat');
  if (btnNewChat) {
    btnNewChat.addEventListener('click', () => {
      clearTerminalScreen();
      switchView('chat');
      closeDrawers();
    });
  }

  // Reiniciar Gateway
  const btnRestart = document.getElementById('btn-restart-gateway');
  if (btnRestart) {
    btnRestart.addEventListener('click', async () => {
      btnRestart.textContent = 'Restarting...';
      await loadSystemStatus();
      setTimeout(() => {
        btnRestart.innerHTML = `
          <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21.5 2v6h-6M21.34 15.57a10 10 0 1 1-.57-8.38l5.67-5.67"/></svg>
          Restart Gateway
        `;
      }, 800);
    });
  }

  // Notas
  const btnSearchNotes = document.getElementById('btn-search-notes');
  if (btnSearchNotes) {
    btnSearchNotes.addEventListener('click', () => {
      const q = document.getElementById('input-search-notes').value;
      loadNotes(q);
    });
  }

  const btnRefreshNotes = document.getElementById('btn-refresh-notes');
  if (btnRefreshNotes) btnRefreshNotes.addEventListener('click', () => loadNotes());

  const btnAddNote = document.getElementById('btn-add-note');
  if (btnAddNote) btnAddNote.addEventListener('click', addNote);

  // MCP Form e Ações
  const formAddMcp = document.getElementById('form-add-mcp');
  if (formAddMcp) {
    formAddMcp.addEventListener('submit', async (e) => {
      e.preventDefault();
      await addMcpServer();
    });
  }

  const btnTestMcp = document.getElementById('btn-test-mcp');
  if (btnTestMcp) {
    btnTestMcp.addEventListener('click', testMcpServerForm);
  }

  const btnRefreshMcp = document.getElementById('btn-refresh-mcp');
  if (btnRefreshMcp) {
    btnRefreshMcp.addEventListener('click', loadMcpServers);
  }

  // MCP Inspect
  const btnInspectMcp = document.getElementById('btn-inspect-mcp');
  if (btnInspectMcp) {
    btnInspectMcp.addEventListener('click', inspectMcpTools);
  }

  // LLMs & Tokens
  initLlmManagementControls();

  // Logs
  const btnRefreshLogs = document.getElementById('btn-refresh-logs');
  if (btnRefreshLogs) btnRefreshLogs.addEventListener('click', loadLogs);

  const btnRefreshSessions = document.getElementById('btn-refresh-sessions');
  if (btnRefreshSessions) btnRefreshSessions.addEventListener('click', loadSessions);

  const btnRefreshCronLogs = document.getElementById('btn-refresh-cron-logs');
  if (btnRefreshCronLogs) btnRefreshCronLogs.addEventListener('click', loadCronLogs);

  const btnRefreshConfig = document.getElementById('btn-refresh-config');
  if (btnRefreshConfig) btnRefreshConfig.addEventListener('click', loadConfigAndChannels);

  const btnOpenActiveChat = document.getElementById('btn-open-active-chat');
  if (btnOpenActiveChat) btnOpenActiveChat.addEventListener('click', () => switchView('chat'));

  const btnClearSessionView = document.getElementById('btn-clear-session-view');
  if (btnClearSessionView) {
    btnClearSessionView.addEventListener('click', () => {
      clearTerminalScreen();
      loadSessions();
    });
  }

  const chkAutoLogs = document.getElementById('auto-refresh-logs');
  if (chkAutoLogs) {
    chkAutoLogs.addEventListener('change', (e) => {
      if (state.autoRefreshLogsInterval) {
        clearInterval(state.autoRefreshLogsInterval);
        state.autoRefreshLogsInterval = null;
      }
      if (e.target.checked && state.activeView === 'logs') {
        state.autoRefreshLogsInterval = setInterval(loadLogs, 5000);
      }
    });
  }
}

// =====================================================================
// CARREGAMENTO DE DADOS (STATUS, SESSÕES, HISTÓRICO)
// =====================================================================

async function loadSystemStatus() {
  try {
    const res = await fetch('/api/status');
    if (res.status === 401) {
      showAuthModal();
      return;
    }
    const data = await res.json();

    const activeModel = data.active_model || 'google/gemma-4-31b-qat';
    const providerLabel = (data.llm_provider || 'lm_studio').toUpperCase();
    document.getElementById('welcome-model-name').textContent = `${activeModel} · ${providerLabel}`;
    document.getElementById('sidebar-model-name').textContent = activeModel;
    document.getElementById('active-session-count').textContent = '1';

    const badge = document.getElementById('gateway-status-badge');
    if (badge) {
      if (data.llm_connected) {
        badge.className = 'status-badge running';
        badge.innerHTML = '<span class="pulse-dot"></span> Running';
      } else {
        badge.className = 'status-badge stopped';
        badge.innerHTML = '<span class="pulse-dot stopped"></span> LLM Offline';
      }
    }

    if (data.today_tokens && document.getElementById('sidebar-tokens-today')) {
      document.getElementById('sidebar-tokens-today').textContent = formatNumber(data.today_tokens.total_tokens || 0);
    }

    if (data.total_messages !== undefined) {
      const llmTag = data.llm_connected ? 'online' : 'llm offline';
      updateStatusTicker(`ready | ${activeModel.split('/')[1] || activeModel} (${llmTag}) | ${data.total_messages} msgs`);
    }
  } catch (err) {
    console.error('Erro ao obter status:', err);
  }
}

async function loadChatHistory() {
  try {
    const res = await fetch('/api/chat/history');
    const data = await res.json();
    const stream = document.getElementById('terminal-stream');
    stream.innerHTML = '';

    if (data.messages && data.messages.length > 0) {
      data.messages.forEach(msg => {
        if (msg.role === 'user') {
          appendUserMessage(msg.content);
        } else {
          const entry = document.createElement('div');
          entry.className = 'stream-entry';
          entry.innerHTML = `
            <div class="stream-assistant">
              <div class="stream-assistant-content">${formatTerminalMarkdown(msg.content)}</div>
            </div>
          `;
          stream.appendChild(entry);
          state.lastAssistantResponse = msg.content;
        }
      });
      scrollToBottom();
    }
  } catch (err) {
    console.error('Erro ao carregar histórico:', err);
  }
}

async function loadSessions() {
  try {
    const res = await fetch('/api/sessions');
    const data = await res.json();
    const list = document.getElementById('sessions-list');
    list.innerHTML = '';

    if (data.sessions && data.sessions.length > 0) {
      data.sessions.forEach(s => {
        const item = document.createElement('div');
        item.className = `session-item ${s.is_active ? 'active' : ''}`;
        item.innerHTML = `
          <div class="session-title">${escapeHtml(s.name)}</div>
          <div class="session-meta">
            <span>${escapeHtml(s.updated_at)}</span>
            <span>${s.message_count} msgs</span>
          </div>
        `;
        item.addEventListener('click', () => {
          switchView('chat');
          closeDrawers();
        });
        list.appendChild(item);
      });
      const overview = document.getElementById('sessions-overview-box');
      if (overview) {
        const active = data.sessions[0];
        overview.innerHTML = `<strong>${escapeHtml(active.name)}</strong> — ${active.message_count} mensagens armazenadas no histórico recente.`;
      }
    }
  } catch (err) {
    console.error('Erro ao listar sessões:', err);
  }
}

async function loadToolsCatalog() {
  try {
    const res = await fetch('/api/tools');
    const data = await res.json();

    const catalogGrid = document.getElementById('skills-catalog-grid');
    if (!catalogGrid) return;
    catalogGrid.innerHTML = '';

    if (data.native_tools) {
      data.native_tools.forEach(tool => {
        const card = document.createElement('div');
        card.className = 'skill-card';
        card.innerHTML = `
          <div class="skill-name">⚡ ${escapeHtml(tool.name)}</div>
          <div class="skill-desc">${escapeHtml(tool.desc)}</div>
        `;
        catalogGrid.appendChild(card);
      });
    }
  } catch (err) {
    console.error('Erro ao carregar catálogo de ferramentas:', err);
  }
}

// =====================================================================
// MEMÓRIA & NOTAS
// =====================================================================

async function loadNotes(query = '') {
  const tbody = document.getElementById('tbody-notes');
  tbody.innerHTML = '<tr><td colspan="4" class="text-center">Carregando...</td></tr>';

  try {
    const url = query ? `/api/notes?q=${encodeURIComponent(query)}` : '/api/notes';
    const res = await fetch(url);
    const data = await res.json();

    if (!data.notes || data.notes.length === 0) {
      tbody.innerHTML = '<tr><td colspan="4" class="text-center" style="color: var(--text-muted);">Nenhuma anotação encontrada.</td></tr>';
      return;
    }

    tbody.innerHTML = '';
    data.notes.forEach(n => {
      const tr = document.createElement('tr');
      tr.innerHTML = `
        <td>#${n.id}</td>
        <td>${escapeHtml(n.created_at)}</td>
        <td>${escapeHtml(n.content)}</td>
        <td>
          <button class="btn-delete-small" onclick="deleteNote(${n.id})">Excluir ✖</button>
        </td>
      `;
      tbody.appendChild(tr);
    });
  } catch (err) {
    tbody.innerHTML = `<tr><td colspan="4" style="color: var(--red);">Erro: ${escapeHtml(err.message)}</td></tr>`;
  }
}

async function addNote() {
  const textarea = document.getElementById('input-new-note');
  const content = textarea.value.trim();
  if (!content) return alert('Digite o conteúdo da nota.');

  try {
    const res = await fetch('/api/notes', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ content })
    });
    if (res.ok) {
      textarea.value = '';
      loadNotes();
    } else {
      alert('Erro ao salvar nota.');
    }
  } catch (err) {
    alert(`Falha: ${err.message}`);
  }
}

async function deleteNote(noteId) {
  if (!confirm(`Deseja excluir a nota #${noteId}?`)) return;
  try {
    const res = await fetch(`/api/notes/${noteId}`, { method: 'DELETE' });
    if (res.ok) loadNotes();
    else alert('Erro ao excluir nota.');
  } catch (err) {
    alert(`Falha: ${err.message}`);
  }
}

// =====================================================================
// SERVIDORES MCP
// =====================================================================

function showMcpFeedback(type, text) {
  const box = document.getElementById('mcp-feedback');
  if (!box) return;

  box.className = `form-feedback ${type}`;
  let icon = 'ℹ️';
  if (type === 'success') icon = '✅';
  else if (type === 'error') icon = '❌';
  else if (type === 'info') icon = '⏳';

  box.innerHTML = `<span>${icon}</span> <span>${escapeHtml(text)}</span>`;
  box.style.display = 'flex';

  if (type === 'success') {
    setTimeout(() => {
      if (box.className.includes('success')) {
        box.style.display = 'none';
      }
    }, 6000);
  }
}

async function loadMcpServers() {
  const tbody = document.getElementById('tbody-mcp');
  if (!tbody) return;
  tbody.innerHTML = '<tr><td colspan="5" class="text-center">Carregando servidores MCP...</td></tr>';

  try {
    const res = await fetch('/api/mcp/servers');
    const data = await res.json();

    if (!data.servers || data.servers.length === 0) {
      tbody.innerHTML = '<tr><td colspan="5" class="text-center" style="color: var(--text-muted);">Nenhum servidor MCP configurado.</td></tr>';
      return;
    }

    tbody.innerHTML = '';
    data.servers.forEach(s => {
      const isActive = s.is_active !== false;
      const statusBadge = isActive
        ? '<span class="status-badge running"><span class="pulse-dot"></span> Ativo</span>'
        : '<span class="status-badge stopped"><span class="pulse-dot stopped"></span> Pausado</span>';

      const toggleActionLabel = isActive ? 'Pausar ⏸' : 'Ativar ▶';
      const safeName = escapeHtml(s.name);
      const safeUrl = escapeHtml(s.url);
      const safeTransport = escapeHtml(s.transport || 'sse');

      const tr = document.createElement('tr');
      tr.innerHTML = `
        <td><strong>${safeName}</strong></td>
        <td><code style="word-break: break-all;">${safeUrl}</code></td>
        <td><span class="terminal-badge">${safeTransport.toUpperCase()}</span></td>
        <td>${statusBadge}</td>
        <td>
          <div style="display: flex; gap: 6px; flex-wrap: wrap;">
            <button class="btn-action-small" onclick="testMcpServer('${encodeURIComponent(s.name)}', '${encodeURIComponent(s.url)}', '${encodeURIComponent(s.transport || 'sse')}')" title="Testar conectividade">Testar 🔌</button>
            <button class="btn-action-small" onclick="toggleMcpServer('${encodeURIComponent(s.name)}')" title="Alternar ativo/pausado">${toggleActionLabel}</button>
            <button class="btn-delete-small" onclick="deleteMcpServer('${encodeURIComponent(s.name)}')" title="Remover conexão">Remover ✖</button>
          </div>
        </td>
      `;
      tbody.appendChild(tr);
    });
  } catch (err) {
    tbody.innerHTML = `<tr><td colspan="5" style="color: var(--red);">Erro ao carregar: ${escapeHtml(err.message)}</td></tr>`;
  }
}

async function addMcpServer() {
  const nameInput = document.getElementById('mcp-name');
  const urlInput = document.getElementById('mcp-url');
  const keyInput = document.getElementById('mcp-key');
  const transportInput = document.getElementById('mcp-transport');
  const btnSave = document.getElementById('btn-save-mcp');

  const name = nameInput ? nameInput.value.trim() : '';
  const url = urlInput ? urlInput.value.trim() : '';
  const api_key = keyInput ? keyInput.value.trim() : '';
  const transport = transportInput ? transportInput.value : 'sse';

  if (!name) {
    showMcpFeedback('error', 'Por favor, informe o nome do servidor MCP.');
    if (nameInput) nameInput.focus();
    return;
  }

  if (!url) {
    showMcpFeedback('error', 'Por favor, informe a URL do endpoint MCP.');
    if (urlInput) urlInput.focus();
    return;
  }

  const origBtnText = btnSave ? btnSave.textContent : '';
  if (btnSave) {
    btnSave.disabled = true;
    btnSave.textContent = 'Salvando e testando... ⏳';
  }
  showMcpFeedback('info', `Gravando servidor '${name}' e validando conexão...`);

  try {
    const res = await fetch('/api/mcp/servers', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name, url, api_key: api_key || null, transport })
    });

    const data = await res.json();

    if (res.ok && data.success) {
      showMcpFeedback('success', data.message || `Servidor MCP '${name}' cadastrado com sucesso!`);
      if (nameInput) nameInput.value = '';
      if (urlInput) urlInput.value = '';
      if (keyInput) keyInput.value = '';
      await loadMcpServers();
    } else {
      const errMsg = data.detail || data.error || data.message || 'Falha ao cadastrar servidor MCP.';
      showMcpFeedback('error', `Erro: ${errMsg}`);
    }
  } catch (err) {
    showMcpFeedback('error', `Falha de conexão com a API: ${err.message}`);
  } finally {
    if (btnSave) {
      btnSave.disabled = false;
      btnSave.textContent = origBtnText;
    }
  }
}

async function testMcpServerForm() {
  const urlInput = document.getElementById('mcp-url');
  const keyInput = document.getElementById('mcp-key');
  const transportInput = document.getElementById('mcp-transport');
  const btnTest = document.getElementById('btn-test-mcp');

  const url = urlInput ? urlInput.value.trim() : '';
  const api_key = keyInput ? keyInput.value.trim() : '';
  const transport = transportInput ? transportInput.value : 'sse';

  if (!url) {
    showMcpFeedback('error', 'Preencha o campo URL Endpoint antes de testar a conexão.');
    if (urlInput) urlInput.focus();
    return;
  }

  const origText = btnTest ? btnTest.textContent : '';
  if (btnTest) {
    btnTest.disabled = true;
    btnTest.textContent = 'Testando... ⏳';
  }
  showMcpFeedback('info', `Testando conectividade com ${url}...`);

  try {
    const res = await fetch('/api/mcp/test', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url, api_key: api_key || null, transport })
    });

    const data = await res.json();
    if (data.success) {
      showMcpFeedback('success', `Conectado com sucesso! ${data.count} ferramentas localizadas no endpoint.`);
    } else {
      showMcpFeedback('error', `Falha na conexão: ${data.message || 'Servidor inalcançável.'}`);
    }
  } catch (err) {
    showMcpFeedback('error', `Erro ao executar teste: ${err.message}`);
  } finally {
    if (btnTest) {
      btnTest.disabled = false;
      btnTest.textContent = origText;
    }
  }
}

async function testMcpServer(encodedName, encodedUrl, encodedTransport) {
  const name = decodeURIComponent(encodedName);
  const url = decodeURIComponent(encodedUrl);
  const transport = decodeURIComponent(encodedTransport);

  const box = document.getElementById('mcp-tools-output');
  if (box) box.textContent = `Testando conectividade com '${name}' (${url})...`;

  showMcpFeedback('info', `Testando conexão com servidor '${name}'...`);

  try {
    const res = await fetch(`/api/mcp/servers/${encodeURIComponent(name)}/test`, {
      method: 'POST'
    });
    const data = await res.json();
    if (data.success) {
      showMcpFeedback('success', `Servidor '${name}': Conexão OK (${data.count} ferramentas disponíveis).`);
      if (box) {
        const toolsDesc = data.tools && data.tools.length
          ? data.tools.map(t => `• ${t.name}: ${t.description || 'Sem descrição'}`).join('\n')
          : 'Nenhuma ferramenta listada.';
        box.textContent = `=== FERRAMENTAS DO SERVIDOR '${name.toUpperCase()}' ===\nEndpoint: ${url}\n\n${toolsDesc}`;
      }
    } else {
      showMcpFeedback('error', `Servidor '${name}': ${data.message}`);
      if (box) box.textContent = `Erro ao testar '${name}':\n${data.message}`;
    }
  } catch (err) {
    showMcpFeedback('error', `Erro ao testar '${name}': ${err.message}`);
    if (box) box.textContent = `Erro de rede: ${err.message}`;
  }
}

async function toggleMcpServer(encodedName) {
  const name = decodeURIComponent(encodedName);
  try {
    const res = await fetch(`/api/mcp/servers/${encodeURIComponent(name)}/toggle`, {
      method: 'PATCH'
    });
    const data = await res.json();
    if (res.ok && data.success) {
      showMcpFeedback('info', data.message);
      await loadMcpServers();
    } else {
      showMcpFeedback('error', data.detail || 'Falha ao alternar status do servidor MCP.');
    }
  } catch (err) {
    showMcpFeedback('error', `Falha: ${err.message}`);
  }
}

async function deleteMcpServer(encodedName) {
  const name = decodeURIComponent(encodedName);
  if (!confirm(`Remover permanentemente a conexão com o servidor MCP '${name}'?`)) return;

  try {
    const res = await fetch(`/api/mcp/servers/${encodeURIComponent(name)}`, { method: 'DELETE' });
    const data = await res.json();
    if (res.ok) {
      showMcpFeedback('info', data.message || `Servidor MCP '${name}' removido.`);
      await loadMcpServers();
    } else {
      showMcpFeedback('error', data.detail || 'Erro ao remover servidor MCP.');
    }
  } catch (err) {
    showMcpFeedback('error', `Falha: ${err.message}`);
  }
}

async function inspectMcpTools() {
  const serverInput = document.getElementById('mcp-inspect-server');
  const server = serverInput ? serverInput.value.trim() : '';
  const box = document.getElementById('mcp-tools-output');
  if (box) box.textContent = 'Consultando ferramentas MCP registradas...';

  try {
    const url = server ? `/api/mcp/tools?server=${encodeURIComponent(server)}` : '/api/mcp/tools';
    const res = await fetch(url);
    const data = await res.json();
    if (box) box.textContent = data.result || 'Nenhuma ferramenta encontrada.';
  } catch (err) {
    if (box) box.textContent = `Erro: ${err.message}`;
  }
}

// =====================================================================
// AGENTES ESPECIALISTAS (AGENT HUB)
// =====================================================================

async function loadAgents() {
  const grid = document.getElementById('agents-grid');
  grid.innerHTML = '<div style="color: var(--text-muted);">Carregando agentes...</div>';

  try {
    const res = await fetch('/api/agents');
    const data = await res.json();

    grid.innerHTML = '';
    const activeSlug = data.active_slug || 'geral';

    data.agents.forEach(a => {
      const isActive = a.slug === activeSlug;
      const card = document.createElement('div');
      card.className = `agent-card ${isActive ? 'active' : ''}`;
      card.innerHTML = `
        <div class="agent-card-header">
          <span class="agent-icon">${escapeHtml(a.icon || '🤖')}</span>
          <div>
            <div class="agent-title">${escapeHtml(a.name)}</div>
            <div style="font-size: 11px; color: var(--amber); font-family: var(--font-mono);">${escapeHtml(a.slug)}</div>
          </div>
        </div>
        <div class="agent-desc">${escapeHtml(a.description || 'Sem descrição')}</div>
        <div>
          ${isActive ? '<span class="status-badge running">⭐ Ativo Agora</span>' : `<button class="terminal-btn btn-activate-agent" data-slug="${escapeHtml(a.slug)}">Ativar Especialista ⚡</button>`}
        </div>
      `;
      const btnAct = card.querySelector('.btn-activate-agent');
      if (btnAct) {
        btnAct.addEventListener('click', () => activateAgent(a.slug));
      }
      grid.appendChild(card);
    });
  } catch (err) {
    grid.innerHTML = `<div style="color: var(--red);">Erro ao carregar agentes: ${escapeHtml(err.message)}</div>`;
  }
}

async function activateAgent(slug) {
  try {
    const res = await fetch('/api/agents/activate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ slug })
    });
    if (res.ok) {
      loadAgents();
      loadSystemStatus();
    } else {
      alert('Erro ao ativar agente.');
    }
  } catch (err) {
    alert(`Falha: ${err.message}`);
  }
}

// =====================================================================
// CRON JOBS
// =====================================================================

async function loadCronJobs() {
  const tbody = document.getElementById('tbody-cron');
  tbody.innerHTML = '<tr><td colspan="7" class="text-center">Carregando...</td></tr>';

  try {
    const res = await fetch('/api/cron/jobs');
    const data = await res.json();

    if (!data.jobs || data.jobs.length === 0) {
      tbody.innerHTML = '<tr><td colspan="7" class="text-center" style="color: var(--text-muted);">Nenhum cron job ativo.</td></tr>';
      return;
    }

    tbody.innerHTML = '';
    data.jobs.forEach(j => {
      const tr = document.createElement('tr');
      tr.innerHTML = `
        <td>#${j.id}</td>
        <td><strong>${escapeHtml(j.name)}</strong></td>
        <td><code>${escapeHtml(j.cron)}</code></td>
        <td>${escapeHtml(j.next_run)}</td>
        <td>${escapeHtml(j.last_run)}</td>
        <td style="max-width: 250px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;">${escapeHtml(j.prompt)}</td>
        <td>
          <button class="btn-delete-small" onclick="deleteCronJob(${j.id})">Excluir ✖</button>
        </td>
      `;
      tbody.appendChild(tr);
    });
  } catch (err) {
    tbody.innerHTML = `<tr><td colspan="7" style="color: var(--red);">Erro: ${err.message}</td></tr>`;
  }
}

async function addCronJob() {
  const name = document.getElementById('cron-name').value.trim();
  const cron_expression = document.getElementById('cron-expr').value.trim();
  const task_prompt = document.getElementById('cron-prompt').value.trim();

  try {
    const res = await fetch('/api/cron/jobs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name, cron_expression, task_prompt })
    });
    if (res.ok) {
      document.getElementById('cron-name').value = '';
      document.getElementById('cron-expr').value = '';
      document.getElementById('cron-prompt').value = '';
      loadCronJobs();
    } else {
      alert('Erro ao agendar cron job.');
    }
  } catch (err) {
    alert(`Falha: ${err.message}`);
  }
}

async function deleteCronJob(jobId) {
  if (!confirm(`Excluir cron job #${jobId}?`)) return;
  try {
    await fetch(`/api/cron/jobs/${jobId}`, { method: 'DELETE' });
    loadCronJobs();
  } catch (err) {
    alert(`Falha: ${err.message}`);
  }
}

// =====================================================================
// LOGS DO SISTEMA
// =====================================================================

async function loadLogs() {
  const box = document.getElementById('log-output-box');
  try {
    const res = await fetch('/api/logs?lines=100');
    const data = await res.json();
    box.textContent = (data.logs || []).join('\n');
    box.scrollTop = box.scrollHeight;
  } catch (err) {
    box.textContent = `Erro ao carregar logs: ${err.message}`;
  }
}

async function loadCronLogs() {
  const tbody = document.getElementById('tbody-cron-logs');
  if (!tbody) return;
  tbody.innerHTML = '<tr><td colspan="5" class="text-center">Carregando histórico de execuções...</td></tr>';
  try {
    const res = await fetch('/api/cron/logs?limit=25');
    const data = await res.json();
    if (!data.logs || data.logs.length === 0) {
      tbody.innerHTML = '<tr><td colspan="5" class="text-center" style="color: var(--text-muted);">Nenhuma execução registrada ainda.</td></tr>';
      return;
    }
    tbody.innerHTML = '';
    data.logs.forEach(l => {
      const tr = document.createElement('tr');
      const badge = l.status === 'success'
        ? '<span class="status-badge running">OK</span>'
        : '<span class="status-badge stopped">ERRO</span>';
      const preview = (l.output || '').slice(0, 140) + ((l.output || '').length > 140 ? '...' : '');
      tr.innerHTML = `
        <td>#${l.id}</td>
        <td><strong>${escapeHtml(l.job_name)}</strong></td>
        <td>${badge}</td>
        <td>${escapeHtml(l.executed_at)}</td>
        <td style="max-width:340px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;" title="${escapeHtml(l.output || '')}">${escapeHtml(preview)}</td>
      `;
      tbody.appendChild(tr);
    });
  } catch (err) {
    tbody.innerHTML = `<tr><td colspan="5" style="color: var(--red);">Erro ao carregar logs: ${escapeHtml(err.message)}</td></tr>`;
  }
}

async function loadConfigAndChannels() {
  const configBox = document.getElementById('config-summary-box');
  const channelsGrid = document.getElementById('channels-status-grid');
  try {
    const res = await fetch('/api/config');
    if (res.status === 401) {
      showAuthModal();
      return;
    }
    const cfg = await res.json();
    if (configBox) {
      configBox.textContent = JSON.stringify(cfg, null, 2);
    }
    if (channelsGrid && cfg.channels) {
      const tg = cfg.channels.telegram || {};
      const cli = cfg.channels.cli || {};
      const web = cfg.channels.web || {};
      channelsGrid.innerHTML = `
        <div class="skill-card">
          <div class="skill-name">🌐 Terminal Web (FastAPI)</div>
          <div class="skill-desc">Status: Ativo · Streaming: ${escapeHtml(web.streaming || 'SSE')} · Auth: ${cfg.auth_required ? 'Obrigatória' : 'Desabilitada'}</div>
        </div>
        <div class="skill-card">
          <div class="skill-name">✈️ Telegram Bot</div>
          <div class="skill-desc">Token: ${tg.configured ? 'Configurado' : 'Não configurado'} · Usuários autorizados: ${Number(tg.authorized_users || 0)}</div>
        </div>
        <div class="skill-card">
          <div class="skill-name">💻 Console CLI (Rich)</div>
          <div class="skill-desc">Modo Seguro: ${cli.safe_mode ? 'ATIVADO (Whitelist RSA)' : 'NÃO-SEGURO'} · Agente ativo: ${escapeHtml(cfg.active_agent || 'geral')}</div>
        </div>
      `;
    }
  } catch (err) {
    if (configBox) configBox.textContent = `Erro ao carregar configurações: ${err.message}`;
  }
}

// =====================================================================
// GERENCIAMENTO DE MÚLTIPLOS LLMs & CONTROLE DE TOKENS
// =====================================================================

const LLM_PROVIDER_SUGGESTIONS = {
  lm_studio: {
    models: ['google/gemma-4-31b-qat', 'qwen2.5-14b-instruct', 'llama-3.1-8b-instruct'],
    urlLabel: 'Base URL LM Studio (Opcional):',
    urlPlaceholder: 'Ex: http://host.docker.internal:1234 (vazio usa LM_STUDIO_URL)'
  },
  gemini: {
    models: ['gemini-2.5-flash', 'gemini-2.5-pro', 'gemini-2.0-flash'],
    urlLabel: 'Base URL (Opcional):',
    urlPlaceholder: 'Padrão: https://generativelanguage.googleapis.com/v1beta/openai'
  },
  openai: {
    models: ['gpt-4o-mini', 'gpt-4o', 'o3-mini'],
    urlLabel: 'Base URL (Opcional):',
    urlPlaceholder: 'Padrão: https://api.openai.com/v1'
  },
  qwen: {
    models: ['qwen-plus', 'qwen-turbo', 'qwen-max', 'qwen3-32b'],
    urlLabel: 'Base URL (Opcional):',
    urlPlaceholder: 'Padrão: https://dashscope.aliyuncs.com/compatible-mode/v1'
  },
  claude: {
    models: ['claude-3-5-sonnet-latest', 'claude-3-5-haiku-latest'],
    urlLabel: 'Base URL (Opcional):',
    urlPlaceholder: 'Padrão: https://api.anthropic.com/v1'
  },
  deepseek: {
    models: ['deepseek-chat', 'deepseek-reasoner'],
    urlLabel: 'Base URL (Opcional):',
    urlPlaceholder: 'Padrão: https://api.deepseek.com/v1'
  },
  kimi: {
    models: ['moonshot-v1-8k', 'moonshot-v1-32k', 'moonshot-v1-128k'],
    urlLabel: 'Base URL (Opcional):',
    urlPlaceholder: 'Padrão: https://api.moonshot.cn/v1'
  },
  cloudflare: {
    models: ['@cf/qwen/qwen3-30b-a3b-fp8', '@cf/meta/llama-3.1-8b-instruct', '@cf/meta/llama-3.1-70b-instruct'],
    urlLabel: 'Cloudflare Account ID:',
    urlPlaceholder: 'Seu Account ID da Cloudflare (vazio usa CLOUDFLARE_ACCOUNT_ID)'
  },
  custom: {
    models: [],
    urlLabel: 'Base URL (Obrigatório para Custom):',
    urlPlaceholder: 'Ex: http://localhost:11434/v1'
  }
};

let _cachedLlmConfigs = [];

function formatNumber(n) {
  const num = Number(n || 0);
  return Number.isFinite(num) ? num.toLocaleString('pt-BR') : '0';
}

function updateLlmProviderHints() {
  const provEl = document.getElementById('llm-provider');
  const dlEl = document.getElementById('llm-model-suggestions');
  const urlLabelEl = document.getElementById('llm-base-url-label');
  const urlInputEl = document.getElementById('llm-base-url');
  if (!provEl) return;

  const info = LLM_PROVIDER_SUGGESTIONS[provEl.value] || LLM_PROVIDER_SUGGESTIONS.custom;
  if (dlEl) {
    dlEl.innerHTML = info.models.map(m => `<option value="${escapeHtml(m)}"></option>`).join('');
  }
  if (urlLabelEl) urlLabelEl.textContent = info.urlLabel;
  if (urlInputEl) urlInputEl.placeholder = info.urlPlaceholder;
}

function showLlmFeedback(type, text) {
  const box = document.getElementById('llm-feedback');
  if (!box) return;
  box.className = `form-feedback ${type}`;
  const icon = type === 'success' ? '✅' : (type === 'error' ? '❌' : '⏳');
  box.innerHTML = `<span>${icon}</span> <span>${escapeHtml(text)}</span>`;
  box.style.display = 'flex';
  if (type === 'success') {
    setTimeout(() => {
      if (box.className.includes('success')) box.style.display = 'none';
    }, 6000);
  }
}

function resetLlmForm() {
  const editId = document.getElementById('llm-edit-id');
  const formTitle = document.getElementById('llm-form-title');
  const btnCancel = document.getElementById('btn-llm-cancel-edit');
  const btnSave = document.getElementById('btn-save-llm');
  const form = document.getElementById('form-llm-config');
  if (form) form.reset();
  if (editId) editId.value = '';
  if (formTitle) formTitle.textContent = 'Adicionar Novo LLM';
  if (btnCancel) btnCancel.style.display = 'none';
  if (btnSave) btnSave.textContent = 'Salvar LLM 💾';
  const chkActive = document.getElementById('llm-is-active');
  if (chkActive) chkActive.checked = true;
  updateLlmProviderHints();
}

function startEditLlm(llmId) {
  const cfg = _cachedLlmConfigs.find(c => c.id === llmId);
  if (!cfg) return;
  document.getElementById('llm-edit-id').value = String(cfg.id);
  document.getElementById('llm-name').value = cfg.name || '';
  document.getElementById('llm-provider').value = cfg.provider || 'lm_studio';
  updateLlmProviderHints();
  document.getElementById('llm-model').value = cfg.model || '';
  document.getElementById('llm-api-key').value = '';
  document.getElementById('llm-base-url').value = cfg.base_url || '';
  document.getElementById('llm-is-active').checked = !!cfg.is_active;
  document.getElementById('llm-is-primary').checked = !!cfg.is_primary;
  document.getElementById('llm-is-backup').checked = !!cfg.is_backup;

  document.getElementById('llm-form-title').textContent = `Editando LLM #${cfg.id}: ${cfg.name}`;
  document.getElementById('btn-llm-cancel-edit').style.display = 'inline-block';
  document.getElementById('btn-save-llm').textContent = 'Atualizar LLM 💾';
  document.getElementById('llm-name').focus();
}

function initLlmManagementControls() {
  const provEl = document.getElementById('llm-provider');
  if (provEl) {
    provEl.addEventListener('change', updateLlmProviderHints);
    updateLlmProviderHints();
  }

  const form = document.getElementById('form-llm-config');
  if (form) {
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      await saveLlmConfigForm();
    });
  }

  const btnCancel = document.getElementById('btn-llm-cancel-edit');
  if (btnCancel) btnCancel.addEventListener('click', resetLlmForm);

  const btnRefreshLlms = document.getElementById('btn-refresh-llms');
  if (btnRefreshLlms) btnRefreshLlms.addEventListener('click', loadLlmsList);

  const btnRefreshUsage = document.getElementById('btn-refresh-usage');
  if (btnRefreshUsage) btnRefreshUsage.addEventListener('click', loadLlmUsage);

  const periodSel = document.getElementById('select-usage-period');
  if (periodSel) periodSel.addEventListener('change', loadLlmUsage);

  const btnClearUsage = document.getElementById('btn-clear-usage');
  if (btnClearUsage) btnClearUsage.addEventListener('click', clearLlmUsage);

  const btnOpenLlms = document.getElementById('btn-open-llms-view');
  if (btnOpenLlms) btnOpenLlms.addEventListener('click', () => switchView('llms'));

  const quickSel = document.getElementById('select-quick-llm');
  if (quickSel) {
    quickSel.addEventListener('change', async (e) => {
      const idVal = Number(e.target.value);
      if (!idVal) return;
      await activateLlmAsPrimary(idVal, true);
    });
  }
}

async function loadLlmsView() {
  await Promise.all([loadLlmsList(), loadLlmUsage()]);
}

async function loadQuickLlmPicker() {
  const sel = document.getElementById('select-quick-llm');
  if (!sel) return;
  try {
    const res = await apiFetch('/api/llms?only_active=true');
    if (!res.ok) return;
    const data = await res.json();
    const list = data.llms || [];
    if (list.length === 0) {
      sel.innerHTML = '<option value="">Nenhum LLM ativo</option>';
      return;
    }
    sel.innerHTML = list.map(c => {
      const star = c.is_primary ? '⭐ ' : '';
      return `<option value="${c.id}" ${c.is_primary ? 'selected' : ''}>${escapeHtml(star + c.name)}</option>`;
    }).join('');
  } catch (err) {
    console.error('Erro ao carregar seletor rápido de LLM:', err);
  }
}

async function loadLlmsList() {
  const tbody = document.getElementById('tbody-llms');
  if (!tbody) return;
  tbody.innerHTML = '<tr><td colspan="7" class="text-center">Carregando LLMs...</td></tr>';

  try {
    const res = await apiFetch('/api/llms');
    if (!res.ok) return;
    const data = await res.json();
    const llms = data.llms || [];
    _cachedLlmConfigs = llms;

    if (llms.length === 0) {
      tbody.innerHTML = '<tr><td colspan="7" class="text-center" style="color:var(--text-muted);">Nenhum LLM cadastrado. Use o formulário acima para adicionar.</td></tr>';
      return;
    }

    tbody.innerHTML = '';
    llms.forEach(c => {
      const tr = document.createElement('tr');
      const roleBadges = [
        c.is_primary ? '<span class="role-badge primary">⭐ PRINCIPAL</span>' : '',
        c.is_backup ? '<span class="role-badge backup">🛡️ BACKUP</span>' : ''
      ].filter(Boolean).join('');

      const statusBadge = c.is_active
        ? '<span class="status-badge running"><span class="pulse-dot"></span> Ativo</span>'
        : '<span class="status-badge stopped"><span class="pulse-dot stopped"></span> Desativado</span>';

      const keyLabel = c.has_api_key
        ? '<span style="color:var(--green-bright);">Configurada</span>'
        : '<span style="color:var(--text-muted);">Nenhuma</span>';

      const totalTok = (c.usage && c.usage.total_tokens) ? formatNumber(c.usage.total_tokens) : '0';
      const toggleLabel = c.is_active ? 'Desativar' : 'Ativar';
      const backupLabel = c.is_backup ? 'Remover Backup' : 'Backup 🛡️';

      tr.innerHTML = `
        <td><strong>${escapeHtml(c.name)}</strong></td>
        <td>
          <span class="terminal-badge">${escapeHtml((c.provider || '').toUpperCase())}</span>
          <div style="margin-top:4px; font-size:11px; color:var(--text-bright);"><code>${escapeHtml(c.model)}</code></div>
        </td>
        <td><code style="font-size:11px; word-break:break-all;">${escapeHtml(c.base_url || 'Padrão')}</code></td>
        <td>${keyLabel}</td>
        <td>
          <div style="display:flex; flex-direction:column; gap:4px;">
            <div>${roleBadges}</div>
            <div>${statusBadge}</div>
          </div>
        </td>
        <td><strong>${totalTok}</strong></td>
        <td>
          <div style="display:flex; gap:5px; flex-wrap:wrap;">
            ${!c.is_primary && c.is_active ? `<button class="btn-action-small btn-llm-primary" data-id="${c.id}" title="Definir como Principal">Usar ⭐</button>` : ''}
            ${c.is_active ? `<button class="btn-action-small btn-llm-backup" data-id="${c.id}" title="Definir/Remover como Backup">${backupLabel}</button>` : ''}
            <button class="btn-action-small btn-llm-toggle" data-id="${c.id}" title="Ativar/Desativar modelo">${toggleLabel}</button>
            <button class="btn-action-small btn-llm-test" data-id="${c.id}" title="Testar conexão">Testar 🔌</button>
            <button class="btn-action-small btn-llm-edit" data-id="${c.id}" title="Editar configuração">Editar ✏️</button>
            ${!c.is_primary ? `<button class="btn-delete-small btn-llm-delete" data-id="${c.id}" title="Remover LLM">✖</button>` : ''}
          </div>
        </td>
      `;

      const bPrim = tr.querySelector('.btn-llm-primary');
      if (bPrim) bPrim.addEventListener('click', () => activateLlmAsPrimary(c.id));
      const bBack = tr.querySelector('.btn-llm-backup');
      if (bBack) bBack.addEventListener('click', () => toggleLlmBackup(c.id));
      const bTog = tr.querySelector('.btn-llm-toggle');
      if (bTog) bTog.addEventListener('click', () => toggleLlmActive(c.id));
      const bTest = tr.querySelector('.btn-llm-test');
      if (bTest) bTest.addEventListener('click', () => testLlmConfig(c.id, c.name));
      const bEdit = tr.querySelector('.btn-llm-edit');
      if (bEdit) bEdit.addEventListener('click', () => startEditLlm(c.id));
      const bDel = tr.querySelector('.btn-llm-delete');
      if (bDel) bDel.addEventListener('click', () => deleteLlmConfig(c.id, c.name));

      tbody.appendChild(tr);
    });
  } catch (err) {
    tbody.innerHTML = `<tr><td colspan="7" style="color:var(--red);">Erro ao carregar LLMs: ${escapeHtml(err.message)}</td></tr>`;
  }
}

async function saveLlmConfigForm() {
  const editId = document.getElementById('llm-edit-id').value.trim();
  const payload = {
    name: document.getElementById('llm-name').value.trim(),
    provider: document.getElementById('llm-provider').value,
    model: document.getElementById('llm-model').value.trim(),
    api_key: document.getElementById('llm-api-key').value.trim(),
    base_url: document.getElementById('llm-base-url').value.trim(),
    is_active: document.getElementById('llm-is-active').checked,
    is_primary: document.getElementById('llm-is-primary').checked,
    is_backup: document.getElementById('llm-is-backup').checked,
  };
  if (!payload.name || !payload.model) {
    showLlmFeedback('error', 'Preencha Nome e Modelo.');
    return;
  }

  const btnSave = document.getElementById('btn-save-llm');
  const orig = btnSave ? btnSave.textContent : '';
  if (btnSave) {
    btnSave.disabled = true;
    btnSave.textContent = 'Salvando... ⏳';
  }

  try {
    const url = editId ? `/api/llms/${editId}` : '/api/llms';
    const method = editId ? 'PUT' : 'POST';
    const res = await apiFetch(url, {
      method,
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (res.ok && data.success) {
      showLlmFeedback('success', data.message || 'LLM salvo com sucesso!');
      resetLlmForm();
      await Promise.all([loadLlmsList(), loadQuickLlmPicker(), loadSystemStatus()]);
    } else {
      showLlmFeedback('error', data.detail || 'Falha ao salvar configuração de LLM.');
    }
  } catch (err) {
    showLlmFeedback('error', `Erro de rede: ${err.message}`);
  } finally {
    if (btnSave) {
      btnSave.disabled = false;
      btnSave.textContent = orig;
    }
  }
}

async function activateLlmAsPrimary(llmId, silent = false) {
  try {
    const res = await apiFetch(`/api/llms/${llmId}/activate`, { method: 'POST' });
    const data = await res.json();
    if (res.ok && data.success) {
      if (!silent) showLlmFeedback('success', data.message);
      await Promise.all([loadLlmsList(), loadQuickLlmPicker(), loadSystemStatus()]);
    } else {
      showLlmFeedback('error', data.detail || 'Não foi possível ativar o LLM como Principal.');
    }
  } catch (err) {
    showLlmFeedback('error', `Erro: ${err.message}`);
  }
}

async function toggleLlmBackup(llmId) {
  try {
    const res = await apiFetch(`/api/llms/${llmId}/set-backup`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({})
    });
    const data = await res.json();
    if (res.ok && data.success) {
      showLlmFeedback('success', data.message);
      await Promise.all([loadLlmsList(), loadSystemStatus()]);
    } else {
      showLlmFeedback('error', data.detail || 'Não foi possível alterar o LLM de Backup.');
    }
  } catch (err) {
    showLlmFeedback('error', `Erro: ${err.message}`);
  }
}

async function toggleLlmActive(llmId) {
  try {
    const res = await apiFetch(`/api/llms/${llmId}/toggle`, { method: 'PATCH' });
    const data = await res.json();
    if (res.ok && data.success) {
      showLlmFeedback('info', data.message);
      await Promise.all([loadLlmsList(), loadQuickLlmPicker(), loadSystemStatus()]);
    } else {
      showLlmFeedback('error', data.detail || 'Não foi possível alterar o status do LLM.');
    }
  } catch (err) {
    showLlmFeedback('error', `Erro: ${err.message}`);
  }
}

async function testLlmConfig(llmId, llmName) {
  showLlmFeedback('info', `Testando conectividade com '${llmName}'...`);
  try {
    const res = await apiFetch(`/api/llms/${llmId}/test`, { method: 'POST' });
    const data = await res.json();
    if (res.ok && data.success) {
      showLlmFeedback('success', data.message || `Conexão com '${llmName}' OK!`);
    } else {
      showLlmFeedback('error', data.message || data.detail || `Falha ao conectar em '${llmName}'.`);
    }
  } catch (err) {
    showLlmFeedback('error', `Erro ao testar '${llmName}': ${err.message}`);
  }
}

async function deleteLlmConfig(llmId, llmName) {
  if (!confirm(`Remover o LLM '${llmName}'? (O histórico de tokens consumidos será preservado.)`)) return;
  try {
    const res = await apiFetch(`/api/llms/${llmId}`, { method: 'DELETE' });
    const data = await res.json();
    if (res.ok && data.success) {
      showLlmFeedback('info', data.message);
      await Promise.all([loadLlmsList(), loadQuickLlmPicker(), loadSystemStatus()]);
    } else {
      showLlmFeedback('error', data.detail || 'Não foi possível remover o LLM.');
    }
  } catch (err) {
    showLlmFeedback('error', `Erro: ${err.message}`);
  }
}

async function loadLlmUsage() {
  const periodSel = document.getElementById('select-usage-period');
  const period = periodSel ? periodSel.value : 'all';
  const tbodySummary = document.getElementById('tbody-llm-usage');
  const tbodyRecent = document.getElementById('tbody-llm-usage-recent');

  try {
    const res = await apiFetch(`/api/llms/usage?period=${encodeURIComponent(period)}&limit=30`);
    if (!res.ok) return;
    const data = await res.json();
    const totals = data.totals || {};
    const byLlm = data.by_llm || [];
    const recent = data.recent || [];

    const setTxt = (id, val) => {
      const el = document.getElementById(id);
      if (el) el.textContent = formatNumber(val);
    };
    setTxt('kpi-input-tokens', totals.input_tokens || 0);
    setTxt('kpi-output-tokens', totals.output_tokens || 0);
    setTxt('kpi-total-tokens', totals.total_tokens || 0);
    setTxt('kpi-total-requests', totals.requests || 0);

    if (tbodySummary) {
      if (byLlm.length === 0) {
        tbodySummary.innerHTML = '<tr><td colspan="7" class="text-center" style="color:var(--text-muted);">Nenhum consumo registrado neste período.</td></tr>';
      } else {
        const grandTotal = Math.max(1, Number(totals.total_tokens || 0));
        tbodySummary.innerHTML = '';
        byLlm.forEach(row => {
          const pct = Math.min(100, Math.round((Number(row.total_tokens || 0) / grandTotal) * 100));
          const estBadge = row.estimated_requests > 0
            ? `<span class="role-badge estimated" title="${row.estimated_requests} chamada(s) estimada(s)">~est</span>`
            : '';
          const tr = document.createElement('tr');
          tr.innerHTML = `
            <td><strong>${escapeHtml(row.llm_name)}</strong> ${estBadge}</td>
            <td><span class="terminal-badge">${escapeHtml((row.provider || '').toUpperCase())}</span> <code>${escapeHtml(row.model)}</code></td>
            <td>${formatNumber(row.requests)}</td>
            <td>${formatNumber(row.input_tokens)}</td>
            <td style="color:var(--green-bright);">${formatNumber(row.output_tokens)}</td>
            <td>
              <strong>${formatNumber(row.total_tokens)}</strong> <span style="color:var(--text-muted); font-size:11px;">(${pct}%)</span>
              <div class="token-bar-track"><div class="token-bar-fill" style="width:${pct}%;"></div></div>
            </td>
            <td>${escapeHtml(row.last_used_at || '-')}</td>
          `;
          tbodySummary.appendChild(tr);
        });
      }
    }

    if (tbodyRecent) {
      if (recent.length === 0) {
        tbodyRecent.innerHTML = '<tr><td colspan="7" class="text-center" style="color:var(--text-muted);">Sem chamadas registradas neste período.</td></tr>';
      } else {
        tbodyRecent.innerHTML = '';
        recent.forEach(r => {
          const tags = [
            r.is_failover ? '<span class="role-badge backup">failover</span>' : '',
            r.is_estimated ? '<span class="role-badge estimated">~est</span>' : '<span class="role-badge">exato</span>'
          ].filter(Boolean).join('');
          const tr = document.createElement('tr');
          tr.innerHTML = `
            <td>${escapeHtml(r.created_at)}</td>
            <td><strong>${escapeHtml(r.llm_name)}</strong></td>
            <td><span class="terminal-badge">${escapeHtml(r.source || 'chat')}</span></td>
            <td>${formatNumber(r.input_tokens)}</td>
            <td style="color:var(--green-bright);">${formatNumber(r.output_tokens)}</td>
            <td><strong>${formatNumber(r.total_tokens)}</strong></td>
            <td>${tags}</td>
          `;
          tbodyRecent.appendChild(tr);
        });
      }
    }
  } catch (err) {
    if (tbodySummary) {
      tbodySummary.innerHTML = `<tr><td colspan="7" style="color:var(--red);">Erro ao carregar consumo: ${escapeHtml(err.message)}</td></tr>`;
    }
  }
}

async function clearLlmUsage() {
  if (!confirm('Deseja zerar todo o histórico de consumo de tokens?')) return;
  try {
    const res = await apiFetch('/api/llms/usage', { method: 'DELETE' });
    const data = await res.json();
    if (res.ok && data.success) {
      showLlmFeedback('info', data.message);
      await Promise.all([loadLlmUsage(), loadLlmsList(), loadSystemStatus()]);
    }
  } catch (err) {
    showLlmFeedback('error', `Erro ao limpar histórico: ${err.message}`);
  }
}
