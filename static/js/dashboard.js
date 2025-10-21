let currentFilter = '';
let refreshInterval;
let socket;

// Conecta ao WebSocket
function connectWebSocket() {
    socket = io();
    
    socket.on('connect', () => {
        console.log('✅ WebSocket conectado');
        const indicator = document.getElementById('ws-indicator');
        if (indicator) {
            indicator.textContent = '🟢 Tempo Real Ativo';
            indicator.style.color = '#10b981';
        }
    });
    
    socket.on('disconnect', () => {
        console.log('❌ WebSocket desconectado');
        const indicator = document.getElementById('ws-indicator');
        if (indicator) {
            indicator.textContent = '🔴 Desconectado';
            indicator.style.color = '#ef4444';
        }
    });
    
    // Escuta atualizações de requisições em tempo real
    socket.on('request_update', (data) => {
        console.log('📡 Atualização recebida:', data);
        
        // Atualiza estatísticas
        loadStats();
        
        // Atualiza lista de requisições
        loadRequests();
        
        // Mostra notificação visual
        showNotification(data);
    });
}

// Mostra notificação de atualização
function showNotification(data) {
    const statusEmojis = {
        'processing': '⏳',
        'completed': '✅',
        'error': '❌'
    };
    
    const statusTexts = {
        'processing': 'Processando',
        'completed': 'Concluída',
        'error': 'Erro'
    };
    
    const emoji = statusEmojis[data.status] || '📝';
    const text = statusTexts[data.status] || data.status;
    
    console.log(`${emoji} Requisição ${data.request_id}: ${text}`);
}

// Carrega estatísticas
async function loadStats() {
    try {
        const response = await fetch('/api/stats');
        const data = await response.json();
        
        document.getElementById('total-requests').textContent = data.total || 0;
        document.getElementById('pending-requests').textContent = data.by_status.pending || 0;
        document.getElementById('processing-requests').textContent = data.by_status.processing || 0;
        document.getElementById('completed-requests').textContent = data.by_status.completed || 0;
        document.getElementById('error-requests').textContent = data.by_status.error || 0;
        document.getElementById('avg-time').textContent = data.avg_processing_time_seconds || 0;
    } catch (error) {
        console.error('Erro ao carregar estatísticas:', error);
    }
}

// Carrega requisições
async function loadRequests() {
    try {
        const url = currentFilter 
            ? `/api/requests?status=${currentFilter}` 
            : '/api/requests';
        
        const response = await fetch(url);
        const data = await response.json();
        
        const requestsList = document.getElementById('requests-list');
        
        if (data.requests.length === 0) {
            requestsList.innerHTML = '<div class="loading">Nenhuma requisição encontrada</div>';
            return;
        }
        
        requestsList.innerHTML = data.requests.map(req => {
            const createdDate = new Date(req.created_at).toLocaleString('pt-BR');
            const processingTime = req.processing_started_at && req.processing_completed_at
                ? ((new Date(req.processing_completed_at) - new Date(req.processing_started_at)) / 1000).toFixed(2)
                : null;
            
            return `
                <div class="request-item">
                    <div class="request-header">
                        <span class="request-id">ID: ${req.id}</span>
                        <span class="status-badge ${req.status}">${getStatusText(req.status)}</span>
                    </div>
                    <div class="request-prompt">
                        <strong>Prompt:</strong> ${escapeHtml(req.prompt)}
                    </div>
                    ${req.text_content ? `
                        <div style="margin-top: 10px; font-size: 0.9em; color: #6b7280;">
                            <strong>Texto adicional:</strong> ${escapeHtml(req.text_content.substring(0, 100))}${req.text_content.length > 100 ? '...' : ''}
                        </div>
                    ` : ''}
                    ${req.file_content ? `
                        <div style="margin-top: 5px; font-size: 0.9em; color: #6b7280;">
                            <strong>Arquivo anexado:</strong> ${req.file_content.length} caracteres
                        </div>
                    ` : ''}
                    <div class="request-meta">
                        <span>📅 Criado: ${createdDate}</span>
                        ${processingTime ? `<span>⏱️ Tempo: ${processingTime}s</span>` : ''}
                        ${req.callback_sent ? '<span>✅ Callback enviado</span>' : ''}
                        ${req.callback_attempts > 0 && !req.callback_sent ? `<span>🔄 Tentativas de callback: ${req.callback_attempts}</span>` : ''}
                    </div>
                    ${req.openai_response ? `
                        <div class="request-response">
                            <strong>Resposta OpenAI:</strong><br>
                            ${escapeHtml(req.openai_response)}
                        </div>
                    ` : ''}
                    ${req.error_message ? `
                        <div class="request-error">
                            <strong>Erro:</strong> ${escapeHtml(req.error_message)}
                        </div>
                    ` : ''}
                    ${req.callback_error_message ? `
                        <div class="request-error">
                            <strong>Erro no Callback:</strong> ${escapeHtml(req.callback_error_message)}
                        </div>
                    ` : ''}
                </div>
            `;
        }).join('');
        
    } catch (error) {
        console.error('Erro ao carregar requisições:', error);
        document.getElementById('requests-list').innerHTML = 
            '<div class="loading">Erro ao carregar requisições</div>';
    }
}

// Tradução de status
function getStatusText(status) {
    const statusMap = {
        'pending': 'Na Fila',
        'processing': 'Processando',
        'completed': 'Concluída',
        'error': 'Erro'
    };
    return statusMap[status] || status;
}

// Escape HTML para prevenir XSS
function escapeHtml(text) {
    const div = document.createElement('div');
    div.textContent = text;
    return div.innerHTML;
}

// Atualiza dados
function refreshData() {
    loadStats();
    loadRequests();
}

// Event listeners para filtros
document.querySelectorAll('.filter-btn').forEach(btn => {
    btn.addEventListener('click', () => {
        document.querySelectorAll('.filter-btn').forEach(b => b.classList.remove('active'));
        btn.classList.add('active');
        currentFilter = btn.dataset.status;
        loadRequests();
    });
});

// Inicialização
connectWebSocket();
refreshData();

// Auto-refresh a cada 30 segundos (reduzido porque temos WebSocket em tempo real)
refreshInterval = setInterval(refreshData, 30000);

// Limpa recursos quando a página é fechada
window.addEventListener('beforeunload', () => {
    clearInterval(refreshInterval);
    if (socket) {
        socket.disconnect();
    }
});
