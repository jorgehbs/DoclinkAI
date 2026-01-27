# HUB OpenAI - Documentação Técnica Completa

## Sumário

1. [Visão Geral](#visão-geral)
2. [Arquitetura do Sistema](#arquitetura-do-sistema)
3. [Componentes Principais](#componentes-principais)
4. [Endpoints da API](#endpoints-da-api)
5. [Processamento de Arquivos](#processamento-de-arquivos)
6. [Sistema de Filas](#sistema-de-filas)
7. [WebSocket e Comunicação em Tempo Real](#websocket-e-comunicação-em-tempo-real)
8. [Banco de Dados](#banco-de-dados)
9. [Segurança](#segurança)
10. [API Externa V1](#api-externa-v1)
11. [Métricas e Monitoramento](#métricas-e-monitoramento)
12. [Deploy e Infraestrutura](#deploy-e-infraestrutura)
13. [Troubleshooting](#troubleshooting)

---

## Visão Geral

### O que é o HUB OpenAI?

O HUB OpenAI é um sistema middleware que atua como ponte entre o **Docklinkapp** e a **API da OpenAI**. Ele foi projetado para:

1. **Receber requisições** contendo prompts, textos, arquivos (PDFs, Word, imagens) e áudios
2. **Processar assincronamente** usando GPT-4o (texto) e Whisper (áudio)
3. **Retornar respostas** via callback URL e WebSocket em tempo real
4. **Suportar multi-tenancy** com roteamento por `medicoId`

### Fluxo de Dados Principal

```
┌─────────────────┐     POST /api/receive     ┌─────────────────┐
│   Docklinkapp   │ ────────────────────────► │    HUB OpenAI   │
└─────────────────┘                           └────────┬────────┘
                                                       │
                                                       ▼
                                              ┌─────────────────┐
                                              │  Request Queue  │
                                              │  (Blocking)     │
                                              └────────┬────────┘
                                                       │
                                                       ▼
                                              ┌─────────────────┐
                                              │  Worker Thread  │
                                              │  (Processamento)│
                                              └────────┬────────┘
                                                       │
                    ┌──────────────────────────────────┼──────────────────────────────────┐
                    │                                  │                                  │
                    ▼                                  ▼                                  ▼
           ┌─────────────────┐              ┌─────────────────┐              ┌─────────────────┐
           │  Extração de    │              │  Transcrição    │              │  Análise com    │
           │  Texto (PDF,    │              │  de Áudio       │              │  GPT-4o         │
           │  Word, Imagem)  │              │  (Whisper API)  │              │                 │
           └────────┬────────┘              └────────┬────────┘              └────────┬────────┘
                    │                                  │                                  │
                    └──────────────────────────────────┼──────────────────────────────────┘
                                                       │
                                                       ▼
                                              ┌─────────────────┐
                                              │  Resposta Final │
                                              └────────┬────────┘
                                                       │
                    ┌──────────────────────────────────┴──────────────────────────────────┐
                    │                                                                      │
                    ▼                                                                      ▼
           ┌─────────────────┐                                                  ┌─────────────────┐
           │  Callback URL   │                                                  │    WebSocket    │
           │  (POST)         │                                                  │  (Evento)       │
           └─────────────────┘                                                  └─────────────────┘
```

---

## Arquitetura do Sistema

### Stack Tecnológico

| Componente | Tecnologia | Versão |
|------------|------------|--------|
| **Backend** | Python + Flask | 3.11 |
| **WebSocket** | Flask-SocketIO | - |
| **Banco de Dados** | PostgreSQL | - |
| **AI - Texto** | OpenAI GPT-4o | - |
| **AI - Áudio** | OpenAI Whisper | - |
| **OCR** | Tesseract + PyMuPDF | - |
| **PDF** | pypdf + PyMuPDF (fitz) | - |
| **Word** | python-docx | - |
| **Imagens** | Pillow + pytesseract | - |

### Arquitetura de Fila (Otimizada para VM)

O sistema usa uma arquitetura de **fila bloqueante** otimizada para deploy em VM:

```python
request_queue = queue.Queue()  # Fila bloqueante nativa do Python
queued_ids = set()             # Rastreamento de IDs na fila
queued_ids_lock = threading.Lock()  # Lock para thread-safety
```

#### Características:

1. **Worker Bloqueante**: Usa `queue.get(block=True)` - sempre pronto para resposta instantânea
2. **Thread-Safe Tracking**: Set `queued_ids` com Lock previne duplicatas
3. **Recuperação em Duas Camadas**:
   - **Startup Hydration**: Recupera TODOS os jobs pending/processing com retry exponencial (3x)
   - **Lazy Recovery**: Cada requisição dispara verificação de jobs travados (>10 min)

#### Por que VM e não Autoscale?

| Aspecto | Autoscale | VM |
|---------|-----------|-----|
| Consumo | 11M+ units/dia (pings) | Fixo e previsível |
| Latência | Delay ao acordar | Resposta instantânea |
| WebSocket | Reconecta a cada 5 min | Conexões estáveis |
| Custo | Variável e imprevisível | Fixo mensal |

---

## Componentes Principais

### 1. Aplicação Flask (`app.py`)

Arquivo principal com ~2200 linhas contendo:

- Configuração do Flask e SocketIO
- Endpoints da API
- Lógica de processamento
- Worker thread
- Sistema de métricas

### 2. Dashboard Web (`templates/dashboard.html` + `static/js/dashboard.js`)

Interface de monitoramento com:

- Status em tempo real via WebSocket
- Métricas de requisições
- Logs de processamento
- Estatísticas do worker

### 3. Schema do Banco (`schema.sql`)

Definições das tabelas:

- `requests` - Requisições e respostas
- `api_keys` - Chaves de API externa
- `api_requests` - Auditoria de requisições

### 4. Gerador de API Keys (`generate_api_key.py`)

Script para criar novas chaves de API com:

- Hash SHA-256 seguro
- Rate limiting configurável
- Metadata personalizável

---

## Endpoints da API

### Endpoints Internos (Docklinkapp)

#### `POST /api/receive`

Endpoint principal para receber requisições do Docklinkapp.

**Request Body:**

```json
{
  "prompt": "Resuma este documento médico",
  "text_content": "Texto opcional a ser analisado",
  "file_url": "https://example.com/documento.pdf",
  "file_urls": ["https://example.com/doc1.pdf", "https://example.com/doc2.pdf"],
  "audio_url": "https://example.com/gravacao.mp3",
  "audio_urls": ["https://example.com/audio1.mp3", "https://example.com/audio2.mp3"],
  "callback_url": "https://docklinkapp.com/api/callback",
  "metadata": {
    "medicoId": "med_123",
    "pacienteId": "pac_456"
  }
}
```

**Response (202 Accepted):**

```json
{
  "message": "Requisição recebida e será processada",
  "request_id": 123,
  "status": "pending"
}
```

#### `GET /api/status/<id>`

Verifica o status de uma requisição.

**Response:**

```json
{
  "id": 123,
  "status": "completed",
  "created_at": "2025-01-14T10:30:00Z",
  "processing_started_at": "2025-01-14T10:30:01Z",
  "processing_completed_at": "2025-01-14T10:30:15Z",
  "openai_response": "Resumo gerado pela IA...",
  "callback_sent": true
}
```

#### `GET /api/requests`

Lista requisições recentes com filtros.

**Query Parameters:**

- `status` - Filtrar por status (pending, processing, completed, error)
- `limit` - Número de resultados (default: 50)
- `offset` - Paginação

#### `GET /api/logs`

Retorna logs de processamento em tempo real.

#### `GET /api/metrics`

Retorna métricas detalhadas do sistema:

- Total de requisições
- Taxa de sucesso
- Tempo médio de processamento
- Distribuição por endpoint
- Estatísticas do worker

---

## Processamento de Arquivos

### Tipos Suportados

#### Documentos

| Extensão | Método de Extração |
|----------|-------------------|
| `.pdf` | pypdf com OCR fallback (PyMuPDF + Tesseract) |
| `.docx` | python-docx |
| `.doc` | python-docx (conversão) |

#### Imagens

| Extensão | OCR Engine |
|----------|------------|
| `.png`, `.jpg`, `.jpeg` | Tesseract (pt + en) |
| `.gif`, `.bmp`, `.tiff` | Tesseract (pt + en) |

#### Áudio

| Extensão | Transcrição |
|----------|-------------|
| `.mp3`, `.mp4`, `.wav` | Whisper API |
| `.m4a`, `.mpeg`, `.mpga`, `.webm` | Whisper API |

### Limites de Tamanho

```python
MAX_FILE_SIZE = 50 * 1024 * 1024   # 50MB por arquivo
MAX_AUDIO_SIZE = 25 * 1024 * 1024  # 25MB por áudio (limite Whisper)
```

### Fluxo de Processamento de PDF

```
┌─────────────────┐
│   Download PDF  │
└────────┬────────┘
         │
         ▼
┌─────────────────┐
│  pypdf Extract  │
└────────┬────────┘
         │
    Texto OK? ────► Sim ────► Retorna Texto
         │
         ▼ Não
┌─────────────────┐
│  PyMuPDF (fitz) │
│  Renderiza como │
│     Imagem      │
└────────┬────────┘
         │
         ▼
┌─────────────────┐
│   Tesseract OCR │
│   (pt + en)     │
└────────┬────────┘
         │
         ▼
┌─────────────────┐
│  Deduplicação   │
│  Inteligente    │
└────────┬────────┘
         │
         ▼
     Retorna Texto
```

### Deduplicação Inteligente

O sistema remove automaticamente:

- Headers/footers repetidos
- Linhas duplicadas consecutivas
- Artefatos de OCR

Isso otimiza o uso de tokens da OpenAI.

---

## Sistema de Filas

### Funções Principais

#### `safe_enqueue(request_id)`

Adiciona ID à fila de forma thread-safe:

```python
def safe_enqueue(request_id):
    with queued_ids_lock:
        if request_id not in queued_ids:
            queued_ids.add(request_id)
            request_queue.put(request_id)
            return True
    return False
```

#### `safe_dequeue()`

Remove ID da fila de forma thread-safe:

```python
def safe_dequeue():
    request_id = request_queue.get(block=True)  # Bloqueante
    with queued_ids_lock:
        queued_ids.discard(request_id)
    return request_id
```

### Worker Thread

```python
def process_queue():
    while True:
        request_id = safe_dequeue()  # Bloqueia até haver item
        try:
            process_request(request_id)
        except Exception as e:
            mark_as_error(request_id, str(e))
```

### Recuperação de Jobs

#### 1. Startup Hydration

Ao iniciar, recupera todos os jobs pendentes:

```python
def hydrate_queue_on_startup():
    """Recupera jobs pending/processing com retry exponencial"""
    for attempt in range(3):
        try:
            # Busca jobs não concluídos
            pending_jobs = get_pending_jobs()
            for job in pending_jobs:
                safe_enqueue(job['id'])
            break
        except Exception:
            time.sleep(2 ** attempt)  # Exponential backoff
```

#### 2. Lazy Recovery

A cada nova requisição, verifica jobs travados:

```python
def recover_stuck_jobs():
    """Recupera jobs travados há mais de 10 minutos"""
    stuck_jobs = get_stuck_jobs(timeout_minutes=10)
    for job in stuck_jobs:
        reset_job_status(job['id'])
        safe_enqueue(job['id'])
```

---

## WebSocket e Comunicação em Tempo Real

### Configuração do SocketIO

```python
socketio = SocketIO(
    app, 
    cors_allowed_origins="*", 
    ping_interval=25,   # Ping a cada 25 segundos
    ping_timeout=60     # Timeout de 60 segundos
)
```

### Eventos Emitidos

#### `request_update`

Emitido quando o status de uma requisição muda:

```python
socketio.emit('request_update', {
    'request_id': 123,
    'status': 'completed',
    'openai_response': 'Resumo gerado...',
    'processing_time_ms': 14500
})
```

#### `new_log`

Emitido quando há novo log de processamento:

```python
socketio.emit('new_log', {
    'timestamp': '2025-01-14T10:30:15Z',
    'level': 'INFO',
    'message': 'Requisição 123 processada com sucesso'
})
```

### Cliente WebSocket (Exemplo)

```javascript
const socket = io('https://docklinkai.replit.app');

socket.on('connect', () => {
    console.log('Conectado ao HUB');
});

socket.on('request_update', (data) => {
    if (data.status === 'completed') {
        console.log('Resposta:', data.openai_response);
    }
});

socket.on('disconnect', () => {
    console.log('Desconectado');
});
```

---

## Banco de Dados

### Tabela `requests`

Armazena todas as requisições e suas respostas:

```sql
CREATE TABLE requests (
    id SERIAL PRIMARY KEY,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    
    -- Entrada
    prompt TEXT NOT NULL,
    text_content TEXT,
    file_content TEXT,
    file_url TEXT,
    file_urls JSONB,
    audio_url TEXT,
    audio_urls JSONB,
    metadata JSONB,
    
    -- Status
    status VARCHAR(50) DEFAULT 'pending',
    processing_started_at TIMESTAMP,
    processing_completed_at TIMESTAMP,
    
    -- Saída
    openai_response TEXT,
    error_message TEXT,
    
    -- Callback
    docklinkapp_callback_url TEXT,
    callback_sent BOOLEAN DEFAULT FALSE,
    callback_error_message TEXT,
    callback_attempts INTEGER DEFAULT 0,
    last_callback_attempt TIMESTAMP
);
```

### Tabela `api_keys`

Gerencia chaves de API externa:

```sql
CREATE TABLE api_keys (
    id SERIAL PRIMARY KEY,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    
    -- Chave
    key_hash VARCHAR(64) NOT NULL UNIQUE,
    key_prefix VARCHAR(10) NOT NULL,
    name VARCHAR(255) NOT NULL,
    description TEXT,
    
    -- Status
    is_active BOOLEAN DEFAULT TRUE,
    last_used_at TIMESTAMP,
    
    -- Contadores
    request_count INTEGER DEFAULT 0,
    daily_request_count INTEGER DEFAULT 0,
    daily_reset_at DATE DEFAULT CURRENT_DATE,
    
    -- Rate Limiting
    rate_limit_per_minute INTEGER DEFAULT 100,
    rate_limit_per_day INTEGER DEFAULT 10000,
    
    metadata JSONB
);
```

### Tabela `api_requests`

Auditoria de requisições da API externa:

```sql
CREATE TABLE api_requests (
    id SERIAL PRIMARY KEY,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    api_key_id INTEGER REFERENCES api_keys(id),
    endpoint VARCHAR(255) NOT NULL,
    method VARCHAR(10) NOT NULL,
    request_body JSONB,
    response_body JSONB,
    status_code INTEGER,
    ip_address VARCHAR(45),
    user_agent TEXT,
    processing_time_ms INTEGER,
    error_message TEXT,
    request_id INTEGER REFERENCES requests(id)
);
```

### Tabelas de Métricas

O sistema também utiliza tabelas adicionais para métricas (criadas automaticamente se não existirem):

#### `request_metrics`

Métricas de cada requisição HTTP:

```sql
CREATE TABLE request_metrics (
    id SERIAL PRIMARY KEY,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    endpoint VARCHAR(255),
    method VARCHAR(10),
    ip_address VARCHAR(45),
    user_agent TEXT,
    response_status INTEGER,
    response_time_ms INTEGER,
    request_size_bytes INTEGER,
    metadata JSONB
);
```

#### `processing_metrics`

Métricas de cada etapa de processamento:

```sql
CREATE TABLE processing_metrics (
    id SERIAL PRIMARY KEY,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    request_id INTEGER REFERENCES requests(id),
    stage VARCHAR(100),
    duration_ms INTEGER,
    details JSONB
);
```

### Índices

```sql
CREATE INDEX idx_requests_status ON requests(status);
CREATE INDEX idx_requests_created_at ON requests(created_at DESC);
CREATE INDEX idx_api_keys_key_hash ON api_keys(key_hash);
CREATE INDEX idx_api_keys_is_active ON api_keys(is_active);
CREATE INDEX idx_api_requests_api_key_id ON api_requests(api_key_id);
CREATE INDEX idx_api_requests_created_at ON api_requests(created_at DESC);
```

---

## Segurança

### Validação de URLs

#### Callback URL

```python
def validate_callback_url(url):
    """
    Valida URL de callback:
    - Deve ser HTTPS
    - Não pode apontar para localhost
    - Não pode apontar para IPs privados (SSRF protection)
    """
    parsed = urlparse(url)
    
    # Deve ser HTTPS
    if parsed.scheme != 'https':
        return False
    
    # Bloqueia localhost e IPs privados
    blocked = ['localhost', '127.0.0.1', '0.0.0.0', '10.', '172.16.', '192.168.']
    if any(parsed.netloc.startswith(b) for b in blocked):
        return False
    
    return True
```

#### File/Audio URLs

```python
def validate_file_url(url):
    """
    Valida URL de arquivo:
    - Extensão permitida
    - Tamanho dentro do limite
    - Não é IP privado
    """
    # Verifica extensão
    ext = get_extension(url)
    if ext not in ALLOWED_EXTENSIONS:
        return False, f"Extensão {ext} não permitida"
    
    return True, "OK"
```

### Proteção SSRF

O sistema bloqueia requisições para:

- `localhost` e `127.0.0.1`
- IPs privados (10.x.x.x, 172.16.x.x, 192.168.x.x)
- Links de metadata de cloud (169.254.169.254)

### API Key Authentication

```python
def require_api_key(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        # Extrai API Key do header Authorization
        auth_header = request.headers.get('Authorization', '')
        
        if not auth_header.startswith('Bearer '):
            return jsonify({'error': 'API Key não fornecida. Use header Authorization: Bearer YOUR_API_KEY'}), 401
        
        api_key = auth_header[7:]  # Remove "Bearer "
        
        # Hash da chave para comparação
        key_hash = hashlib.sha256(api_key.encode()).hexdigest()
        
        # Busca no banco
        key_data = get_api_key_by_hash(key_hash)
        
        if not key_data or not key_data['is_active']:
            return jsonify({'error': 'Invalid API key'}), 401
        
        # Rate limiting
        if is_rate_limited(key_data):
            return jsonify({'error': 'Rate limit exceeded'}), 429
        
        request.api_key_data = key_data
        return f(*args, **kwargs)
    
    return decorated
```

### Rate Limiting

```python
# Limites padrão
rate_limit_per_minute = 100
rate_limit_per_day = 10000

# Cache em memória para performance
rate_limit_cache = defaultdict(lambda: {
    'minute': {'count': 0, 'reset_at': datetime.now()}, 
    'day': {'count': 0, 'reset_at': date.today()}
})
```

---

## API Externa V1

### Visão Geral

A API V1 é destinada a integrações de terceiros e requer autenticação via API Key.

### Autenticação

Todas as requisições devem incluir o header:

```
Authorization: Bearer YOUR_API_KEY
```

### Endpoints

#### `POST /api/v1/summary`

Gera resumo de textos usando GPT-4o.

**Request:**

```json
{
  "usuario": {
    "id": "user_123",
    "nome": "Sistema Externo XYZ"
  },
  "paciente": {
    "id": "patient_456",
    "nome": "João Silva",
    "cpf": "123.456.789-00"
  },
  "textos": [
    "Consulta em 10/01/2025: Paciente apresenta...",
    "Exame de sangue: Hemoglobina 14.5..."
  ],
  "prompt": "Resuma este histórico médico de forma concisa"
}
```

**Response:**

```json
{
  "usuario": {
    "id": "user_123",
    "nome": "Sistema Externo XYZ"
  },
  "paciente": {
    "id": "patient_456",
    "nome": "João Silva",
    "cpf": "123.456.789-00"
  },
  "texto_resumido": "Resumo gerado pela IA...",
  "request_id": 123,
  "processado_em": "2025-01-14T10:30:15Z"
}
```

**Nota:** Os campos `clinica` e `idade` **NÃO** são incluídos na resposta.

#### `POST /api/v1/transcribe`

Transcreve áudio usando Whisper API (sem análise de IA).

**Request:**

```json
{
  "audio_url": "https://example.com/gravacao.mp3"
}
```

**Response:**

```json
{
  "transcricao": "Texto transcrito do áudio...",
  "duracao_segundos": 125,
  "request_id": 124,
  "processado_em": "2025-01-14T10:31:00Z"
}
```

#### `GET /api/v1/status/<id>`

Verifica status de requisição da API externa.

**Response:**

```json
{
  "request_id": 123,
  "status": "completed",
  "created_at": "2025-01-14T10:30:00Z",
  "completed_at": "2025-01-14T10:30:15Z"
}
```

### Chaves de API Configuradas

| Nome | Uso | Rate Limit |
|------|-----|------------|
| Transcription API | Transcrição de áudio | 100/min, 10000/dia |
| DocLink External API | Resumos e análises | 100/min, 10000/dia |

---

## Métricas e Monitoramento

### Métricas Coletadas

#### Request Metrics

```python
log_request_metric(
    endpoint='/api/receive',
    method='POST',
    ip_address='203.0.113.50',
    user_agent='Docklinkapp/1.0',
    status_code=202,
    response_time_ms=45,
    request_size=2048,
    metadata={'medicoId': 'med_123'}
)
```

#### Processing Metrics

```python
log_processing_metric(
    request_id=123,
    stage='pdf_extraction',
    duration_ms=1500,
    details={'pages': 10, 'method': 'ocr'}
)
```

### Dashboard

Disponível em `/` com:

- Status de requisições em tempo real
- Gráficos de requisições por hora
- Logs de processamento ao vivo
- Estatísticas do worker

### Worker Stats

```python
worker_stats = {
    'requests_processed': 1523,
    'last_processed_at': '2025-01-14T10:30:15Z',
    'worker_started_at': '2025-01-14T00:00:00Z',
    'currently_processing': False
}
```

---

## Deploy e Infraestrutura

### Ambiente

- **Plataforma:** Replit
- **URL:** https://docklinkai.replit.app
- **Deploy:** VM (sempre ligado)

### Variáveis de Ambiente

| Variável | Descrição |
|----------|-----------|
| `DATABASE_URL` | URL de conexão PostgreSQL |
| `OPENAI_API_KEY` | Chave da API OpenAI |

**Nota:** As API Keys para acesso externo são armazenadas na tabela `api_keys` do banco de dados, não como variáveis de ambiente.

### Workflow

```yaml
name: Server
command: python app.py
```

### Por que VM?

1. **Resposta Instantânea:** Sem delay de cold start
2. **WebSocket Estável:** Conexões persistentes sem reconexões
3. **Custo Previsível:** Sem variação por número de wakes
4. **Simplicidade:** Sem necessidade de recovery loops complexos

---

## Troubleshooting

### Problemas Comuns

#### 1. Requisição travada em "processing"

**Causa:** Worker falhou durante processamento.

**Solução:** O Lazy Recovery detecta automaticamente em 10 minutos. Para recuperação imediata, reinicie o workflow.

#### 2. WebSocket desconecta frequentemente

**Causa:** Configuração de ping incorreta.

**Solução:** SocketIO está configurado com `ping_interval=25`, `ping_timeout=60` para estabilidade.

#### 3. Erro de OCR em PDF

**Causa:** PDF é imagem escaneada.

**Solução:** O sistema automaticamente faz fallback para PyMuPDF + Tesseract.

#### 4. Rate limit exceeded

**Causa:** Excedeu limite de requisições por minuto ou dia.

**Solução:** Aguarde o reset (1 minuto ou próximo dia) ou solicite aumento de limite.

#### 5. Callback não enviado

**Causa:** URL de callback inválida ou servidor destino indisponível.

**Solução:** Verifique se a URL é HTTPS e acessível. O sistema faz até 3 tentativas.

### Logs

Logs estão disponíveis em:

- **Dashboard:** `/` (tempo real via WebSocket)
- **API:** `GET /api/logs`
- **Console:** Saída padrão do workflow

### Contato

Para suporte técnico, entre em contato com a equipe de desenvolvimento do Docklinkapp.

---

## Apêndice

### Estrutura de Arquivos

```
/
├── app.py                 # Aplicação principal Flask
├── schema.sql             # Schema do banco de dados
├── generate_api_key.py    # Gerador de API Keys
├── replit.md              # Documentação do projeto
├── swe.md                 # Esta documentação técnica
├── templates/
│   └── dashboard.html     # Template do dashboard
├── static/
│   └── js/
│       └── dashboard.js   # JavaScript do dashboard
└── pyproject.toml         # Dependências Python
```

### Dependências Python

- Flask
- Flask-CORS
- Flask-SocketIO
- psycopg2
- openai
- pypdf
- PyMuPDF (fitz)
- python-docx
- Pillow
- pytesseract

### Changelog

| Data | Versão | Mudanças |
|------|--------|----------|
| 2025-01-14 | 2.0 | Migração para VM, remoção do recovery_loop |
| 2025-01-13 | 1.5 | Otimização SocketIO (ping_interval=25s) |
| 2025-01-12 | 1.4 | API Externa V1 (summary, transcribe) |
| 2025-01-10 | 1.3 | Suporte a múltiplos arquivos/áudios |
| 2025-01-08 | 1.2 | OCR com fallback PyMuPDF |
| 2025-01-05 | 1.1 | WebSocket para atualizações tempo real |
| 2025-01-01 | 1.0 | Versão inicial |
