# HUB OpenAI - Sistema de Processamento de Requisições

## Visão Geral
Sistema HUB para receber requisições do Docklinkapp, processar com OpenAI API e enviar respostas de volta via endpoints.

## Funcionalidades
- **Endpoint de Recepção**: `/api/receive` - Recebe prompt + textos/arquivos/URLs/áudios
- **Processamento de Arquivos**: Suporte para PDF, Word e Imagens via URL
- **Transcrição de Áudio**: Whisper API para converter áudio em texto 🎤
- **Extração de Texto**: PDFs (pypdf + OCR automático), Word (python-docx), Imagens com OCR (pytesseract)
- **OCR Inteligente**: Detecção automática de PDFs digitalizados com fallback para PyMuPDF + Tesseract 📄
- **Processamento Assíncrono**: Fila de processamento com thread dedicada
- **Integração OpenAI**: Análise de conteúdo usando GPT-4o + Whisper
- **WebSocket Tempo Real**: Atualizações instantâneas de status via WebSocket
- **Callback Automático**: Envia respostas de volta para o Docklinkapp
- **Dashboard Web**: Interface visual para monitorar fila e histórico
- **Estatísticas**: Métricas em tempo real de processamento
- **Segurança**: Validação de URLs, proteção SSRF, limites de tamanho

## Estrutura do Projeto
```
.
├── app.py                  # Aplicação Flask principal
├── schema.sql              # Schema do banco de dados
├── templates/
│   └── dashboard.html      # Interface do dashboard
├── static/
│   ├── css/
│   │   └── style.css      # Estilos do dashboard
│   └── js/
│       └── dashboard.js   # Lógica do frontend
└── replit.md              # Documentação do projeto
```

## Banco de Dados
PostgreSQL com tabela `requests`:
- ID, timestamps, prompt, conteúdo
- file_url para arquivo único
- file_urls (JSONB) para múltiplos arquivos
- audio_url para arquivo de áudio (transcrição com Whisper) 🎤
- metadata (JSONB) para contexto (conversationId, sequenceId, etc.)
- Status (pending, processing, completed, error)
- Resposta OpenAI, erros
- URL de callback e status de envio
- Rastreamento de tentativas de callback

## API Endpoints

### POST /api/receive
Recebe nova requisição para processamento

**Com texto direto:**
```json
{
  "prompt": "Analise este texto",
  "text_content": "Texto opcional",
  "file_content": "Conteúdo de arquivo opcional",
  "callback_url": "https://seu-app.com/callback"
}
```

**Com arquivo único de URL:**
```json
{
  "prompt": "Analise este documento",
  "file_url": "https://exemplo.com/documento.pdf",
  "callback_url": "https://seu-app.com/callback"
}
```

**Com múltiplos arquivos de URLs (Recomendado para exames):**
```json
{
  "prompt": "Analise estes exames médicos e resuma o quadro clínico",
  "file_urls": [
    "https://exemplo.com/hemograma.pdf",
    "https://exemplo.com/raio-x.jpg",
    "https://exemplo.com/ultrassom.pdf"
  ],
  "callback_url": "https://seu-app.com/callback",
  "metadata": {
    "conversationId": 105,
    "sequenceId": "seq_abc123",
    "messageIds": [1, 2, 3]
  }
}
```

**Com áudio único (Transcrição + Análise):** 🎤
```json
{
  "prompt": "Resuma esta consulta médica",
  "audio_url": "https://exemplo.com/consulta-paciente.mp3",
  "callback_url": "https://seu-app.com/callback",
  "metadata": {
    "conversationId": 105,
    "sequenceId": "seq_abc123"
  }
}
```

**Com múltiplos áudios (Transcrições + Análise Combinada):** 🎤🎤🎤
```json
{
  "prompt": "Transcreva e resuma estas 3 consultas médicas",
  "audio_urls": [
    "https://exemplo.com/consulta1.mp3",
    "https://exemplo.com/consulta2.m4a",
    "https://exemplo.com/consulta3.wav"
  ],
  "callback_url": "https://seu-app.com/callback",
  "metadata": {
    "conversationId": 105,
    "sequenceId": "seq_abc123"
  }
}
```

**Formato do Callback enviado pelo HUB:**
```json
{
  "request_id": 123,
  "response": "Resumo médico detalhado...",
  "status": "completed",
  "timestamp": "2025-10-21T15:43:32.123456",
  "metadata": {
    "conversationId": 105,
    "sequenceId": "seq_abc123",
    "messageIds": [1, 2, 3]
  }
}
```

**Tipos de arquivo suportados:**
- **Documentos**: PDFs (.pdf), Word (.docx, .doc)
- **Imagens**: PNG, JPG, JPEG, GIF, BMP, TIFF (com OCR via Tesseract)
- **Áudios**: MP3, MP4, WAV, M4A, MPEG, MPGA, WebM (transcrição via Whisper API) 🎤
- Pode misturar formatos diferentes no mesmo array de file_urls
- Pode enviar múltiplos áudios no mesmo array de audio_urls
- Limite: 50MB por arquivo, 25MB por áudio (individual)

### GET /api/status/{request_id}
Consulta status de requisição específica

### GET /api/requests
Lista todas as requisições (suporta filtros e paginação)

### GET /api/stats
Estatísticas do sistema

## WebSocket API (Tempo Real) 🔥

### Conexão
```javascript
// Conectar ao WebSocket
const socket = io('https://docklinkai.replit.app');

socket.on('connect', () => {
  console.log('Conectado ao HUB via WebSocket');
});
```

### Eventos Emitidos pelo HUB

#### `request_update`
Emitido sempre que uma requisição muda de status (processing, completed, error)

**Quando processamento inicia:**
```json
{
  "request_id": 123,
  "status": "processing",
  "timestamp": "2025-10-21T20:15:32.123456",
  "metadata": {
    "conversationId": 105,
    "sequenceId": "seq_abc123",
    "messageIds": [1, 2, 3],
    "medicoId": "5c6ca6c7-4870-452b-a7f4-83d203d8793a",
    "type": "exam",
    "auto": true
  }
}
```

**Quando processamento completa:**
```json
{
  "request_id": 123,
  "status": "completed",
  "response": "Análise completa do OpenAI...",
  "timestamp": "2025-10-21T20:16:45.789012",
  "metadata": {
    "conversationId": 105,
    "sequenceId": "seq_abc123",
    "messageIds": [1, 2, 3],
    "medicoId": "5c6ca6c7-4870-452b-a7f4-83d203d8793a",
    "type": "exam",
    "auto": true
  }
}
```

**Quando ocorre erro:**
```json
{
  "request_id": 123,
  "status": "error",
  "error_message": "Descrição do erro",
  "timestamp": "2025-10-21T20:16:45.789012",
  "metadata": {
    "conversationId": 105,
    "sequenceId": "seq_abc123",
    "messageIds": [1, 2, 3],
    "medicoId": "5c6ca6c7-4870-452b-a7f4-83d203d8793a",
    "type": "exam",
    "auto": true
  }
}
```

### Integração com DocLink

**1. Instalar Socket.IO Client:**
```bash
npm install socket.io-client
```

**2. Conectar e escutar eventos:**
```javascript
import io from 'socket.io-client';

const socket = io('https://docklinkai.replit.app');

// Escuta atualizações em tempo real
socket.on('request_update', (data) => {
  console.log('Atualização recebida:', data);
  
  if (data.status === 'completed') {
    // Atualiza UI com a resposta
    updateConversation(data.request_id, data.response, data.metadata);
  } else if (data.status === 'processing') {
    // Mostra indicador de processamento
    showProcessingIndicator(data.request_id);
  } else if (data.status === 'error') {
    // Exibe erro
    showError(data.request_id, data.error_message);
  }
});
```

**3. Enviar requisição + Escutar WebSocket:**
```javascript
// Envia requisição
const response = await fetch('https://docklinkai.replit.app/api/receive', {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({
    prompt: "Analise estes exames",
    file_urls: [...],
    callback_url: "https://doclinkapp.replit.app/callback",
    metadata: { conversationId: 105, sequenceId: "abc123" }
  })
});

const { request_id } = await response.json();

// WebSocket já está escutando e receberá atualizações automaticamente
// Não precisa fazer polling!
```

## Tecnologias
- **Backend**: Flask + Python 3.11
- **Banco de Dados**: PostgreSQL
- **IA**: OpenAI API (GPT-4o + Whisper)
- **Processamento de Arquivos**: pypdf, PyMuPDF (fitz), python-docx, Pillow, pytesseract
- **OCR**: Tesseract com suporte a português e inglês
- **Frontend**: HTML/CSS/JavaScript vanilla

## Últimas Mudanças
- **27/10/2025 (v9)**: Implementado suporte multi-tenant com medicoId 👥🔐
  - **BREAKING CHANGE**: Todos os eventos WebSocket agora incluem `metadata` completo
  - Eventos `request_update` (processing, completed, error) retornam `medicoId` no metadata
  - Permite roteamento de respostas para médico específico no DocLink
  - DocLink pode emitir via WebSocket apenas para sala do médico correto
  - Garante isolamento de dados entre múltiplos médicos simultâneos
  - Callback HTTP já retornava metadata, agora WebSocket também retorna em TODOS os eventos

- **27/10/2025 (v8)**: Implementada deduplicação inteligente de texto OCR 🧹🎯
  - Remove cabeçalhos/rodapés repetidos em todas as páginas (ex: nome paciente, data)
  - Consolida metadados médicos (Paciente, Convênio, CRM, etc) em uma única ocorrência
  - Elimina linhas duplicadas consecutivas (ex: assinaturas digitais)
  - Remove assinaturas eletrônicas repetidas (mantém só última)
  - **Redução típica: 10-15% de caracteres** em documentos médicos
  - **Soluciona erro de limite de tokens do GPT-4o** (30.000 tokens max)
  - Exemplo real: PDF colonoscopia 2.278 chars → 2.034 chars (244 removidos, 10.7% redução)
  - Aplicado automaticamente após pypdf e OCR, transparente para o usuário
  - Logging detalhado mostra antes/depois e percentual de redução

- **24/10/2025 (v7)**: Implementado OCR automático para PDFs digitalizados 📄🔍
  - Detecção inteligente: pypdf primeiro, fallback automático para OCR se texto <800 chars
  - PyMuPDF (fitz) converte páginas PDF em imagens de alta resolução (300 DPI)
  - Tesseract OCR processa imagens com suporte a português + inglês
  - Ideal para laudos médicos escaneados, exames digitalizados, documentos antigos
  - Exemplo: PDF de colonoscopia extraiu 1786 chars por página (antes: 691 chars vazios)
  - Sem dependências externas (poppler removido), tudo Python puro
  - Sistema de logging detalhado disponível em `/api/logs` para debugging

- **24/10/2025 (v6)**: Implementado suporte para múltiplos áudios 🎤🎤🎤
  - Aceita campo `audio_urls` (array) nas requisições
  - Processa e transcreve múltiplos áudios em uma única requisição
  - Combina todas as transcrições com identificação de origem (Áudio 1, 2, 3...)
  - GPT-4o recebe contexto completo de todos os áudios
  - Mantém retrocompatibilidade com audio_url (singular)
  - Ideal para múltiplas consultas, reuniões ou gravações sequenciais

- **22/10/2025 (v5)**: Implementado suporte para transcrição de áudio 🎤
  - Aceita campo `audio_url` nas requisições
  - Transcrição automática com Whisper API (OpenAI)
  - Suporte para MP3, MP4, WAV, M4A, MPEG, MPGA, WebM
  - Limite de 25MB por arquivo de áudio
  - Transcrição + análise GPT-4o em um único fluxo
  - Custo: ~$0.006/minuto de áudio (~R$ 0.03/min)

- **21/10/2025 (v4)**: Implementado WebSocket para comunicação em tempo real 🔥
  - Eliminado problema de polling com erros de rede intermitentes
  - Eventos `request_update` emitidos em tempo real (processing, completed, error)
  - Dashboard atualiza automaticamente via WebSocket
  - DocLink pode se conectar e receber atualizações instantâneas
  - Biblioteca: Flask-SocketIO com Socket.IO client no frontend
  - Polling reduzido de 5s para 30s (WebSocket é primário)

- **21/10/2025 (v3)**: Adicionado suporte para metadata
  - Aceita campo `metadata` (JSONB) nas requisições
  - Retorna metadata intacto no callback
  - Permite rastreamento de conversationId, sequenceId, messageIds
  - Integração perfeita com Docklinkapp

- **21/10/2025 (v2)**: Adicionado suporte para múltiplos arquivos (file_urls)
  - Processa arrays de URLs em uma única requisição
  - Combina textos extraídos com identificação de origem
  - Ideal para análise de exames médicos completos
  - OpenAI recebe contexto completo de todos os arquivos
  - Mantém retrocompatibilidade com file_url (singular)

- **21/10/2025 (v1)**: Suporte inicial para arquivo único (file_url)
  - Download seguro com validação SSRF
  - Extração de texto de PDFs, Word e Imagens (OCR)
  - Limite de 50MB por arquivo
  - Integrado ao fluxo de processamento OpenAI
