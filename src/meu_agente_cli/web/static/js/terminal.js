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
  initTerminalInput();
  initActionButtons();
  initAuthControls();
  const isAuthed = await checkAuthAndBootstrap();
  if (isAuthed) {
    loadInitialData();
  }
});

function loadInitialData() {
  loadSystemStatus();
  loadChatHistory();
  loadSessions();
  loadToolsCatalog();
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
    agents: 'Models & Specialist Agents',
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
    setTimeout(() => {
      const input = document.getElementById('terminal-input');
      if (input) input.focus();
    }, 50);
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
        item.addEventListener('click', () => switchView('chat'));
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
