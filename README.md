# 🤖 HUB OpenAI - Sistema de Processamento de Requisições

Sistema HUB para receber requisições via endpoint, processar com OpenAI API e enviar respostas de volta automaticamente.

## 🎯 Funcionalidades

- ✅ **Recepção de Requisições**: Endpoint REST para receber prompts + textos/arquivos
- ✅ **Fila de Processamento**: Sistema de fila assíncrona com thread dedicada
- ✅ **Integração OpenAI**: Processamento inteligente usando GPT-4o
- ✅ **Callback Automático**: Envio automático de respostas para URL de callback
- ✅ **Dashboard Web**: Interface visual em tempo real para monitoramento
- ✅ **Estatísticas**: Métricas detalhadas de processamento e performance
- ✅ **Banco de Dados**: PostgreSQL para armazenamento persistente

## 🚀 Como Usar

### Acessar o Dashboard

Acesse a URL do seu Repl para visualizar o dashboard em tempo real com:
- Estatísticas de processamento
- Fila de requisições
- Histórico completo
- Documentação da API

### Enviar Requisição (do Docklinkapp)

**Endpoint:** `POST /api/receive`

#### Opção 1: Com texto direto

```json
{
  "prompt": "Analise este texto e resuma os pontos principais",
  "text_content": "Texto opcional para análise",
  "file_content": "Conteúdo de arquivo opcional",
  "callback_url": "https://seu-docklinkapp.com/callback"
}
```

#### Opção 2: Com arquivo único de URL (PDF, Word, Imagem)

```json
{
  "prompt": "Analise o conteúdo deste documento e resuma os principais pontos",
  "file_url": "https://exemplo.com/documento.pdf",
  "callback_url": "https://seu-docklinkapp.com/callback"
}
```

#### Opção 3: Com múltiplos arquivos de URLs (Recomendado para exames médicos)

```json
{
  "prompt": "Analise estes exames médicos e faça um resumo completo do quadro clínico",
  "file_urls": [
    "https://exemplo.com/hemograma.pdf",
    "https://exemplo.com/raio-x.jpg",
    "https://exemplo.com/ultrassom.pdf"
  ],
  "callback_url": "https://seu-docklinkapp.com/callback",
  "metadata": {
    "conversationId": 105,
    "sequenceId": "seq_abc123",
    "messageIds": [1, 2, 3]
  }
}
```

> **Nota**: O campo `metadata` é opcional e será retornado intacto no callback. Use-o para rastrear conversas, sequências ou qualquer contexto adicional.

**Tipos de arquivo suportados:**
- 📄 PDFs (`.pdf`)
- 📝 Word (`.docx`, `.doc`)
- 🖼️ Imagens (`.png`, `.jpg`, `.jpeg`, `.gif`, `.bmp`, `.tiff`) - com OCR

**Limites de arquivo:**
- Tamanho máximo: 50MB por arquivo
- Múltiplos arquivos: sem limite de quantidade
- URL deve ser HTTP/HTTPS pública (não localhost ou IPs privados)
- Pode misturar diferentes formatos no mesmo array

**Resposta:**
```json
{
  "success": true,
  "request_id": 123,
  "message": "Requisição recebida e adicionada à fila"
}
```

### 📤 Callback (Resposta Automática)

Quando o processamento é concluído, o HUB envia automaticamente a resposta para o `callback_url`:

```json
{
  "request_id": 123,
  "response": "Aqui está um resumo detalhado dos exames...",
  "status": "completed",
  "timestamp": "2025-10-21T15:43:32.123456",
  "metadata": {
    "conversationId": 105,
    "sequenceId": "seq_abc123",
    "messageIds": [1, 2, 3]
  }
}
```

> **Importante**: O `metadata` enviado na requisição será retornado intacto no callback.

### Consultar Status

**Endpoint:** `GET /api/status/{request_id}`

```json
{
  "id": 123,
  "status": "completed",
  "prompt": "Analise este texto...",
  "openai_response": "Resumo: O texto aborda...",
  "created_at": "2025-10-20T17:30:00",
  "processing_completed_at": "2025-10-20T17:30:05"
}
```

### Callback (Resposta Automática)

Quando a requisição é processada, o HUB envia automaticamente um callback para a URL fornecida:

```json
{
  "request_id": 123,
  "response": "Resumo gerado pela OpenAI...",
  "status": "completed",
  "timestamp": "2025-10-20T17:30:05"
}
```

## 📊 API Endpoints

| Método | Endpoint | Descrição |
|--------|----------|-----------|
| GET | `/` | Dashboard web |
| POST | `/api/receive` | Enviar nova requisição |
| GET | `/api/status/{id}` | Consultar status |
| GET | `/api/requests` | Listar todas as requisições |
| GET | `/api/stats` | Estatísticas do sistema |

## 🔧 Configuração

### Variáveis de Ambiente

As seguintes variáveis já estão configuradas automaticamente:

- `OPENAI_API_KEY` - Chave da API OpenAI
- `DATABASE_URL` - URL do PostgreSQL
- `PGHOST`, `PGPORT`, `PGUSER`, `PGPASSWORD`, `PGDATABASE` - Configurações do banco

## 🗃️ Estrutura do Banco de Dados

Tabela `requests`:
- `id` - ID único da requisição
- `created_at` - Data/hora de criação
- `updated_at` - Data/hora de atualização
- `prompt` - Prompt enviado
- `text_content` - Texto adicional (opcional)
- `file_content` - Conteúdo de arquivo (opcional)
- `file_url` - URL de arquivo único para download e processamento (opcional)
- `file_urls` - Array de URLs de arquivos para processamento em lote (opcional)
- `metadata` - Objeto JSON com dados de contexto (conversationId, sequenceId, etc.) - será retornado no callback (opcional)
- `status` - Status (pending, processing, completed, error)
- `openai_response` - Resposta da OpenAI
- `error_message` - Mensagem de erro (se houver)
- `docklinkapp_callback_url` - URL para callback
- `callback_sent` - Flag indicando se callback foi enviado
- `callback_attempts` - Número de tentativas de callback
- `callback_error_message` - Erro no callback (se houver)
- `last_callback_attempt` - Última tentativa de callback
- `processing_started_at` - Início do processamento
- `processing_completed_at` - Fim do processamento

## 🧪 Teste

Execute o script de teste:

```bash
python test_api.py
```

Este script demonstra:
1. Como enviar uma requisição com texto
2. Como enviar uma requisição com arquivo de URL
3. Como consultar o status
4. Como obter estatísticas

**Tipos de teste disponíveis:**
- Texto simples
- Arquivo de URL (PDF, Word, Imagem)
- Ambos

## 💡 Fluxo de Funcionamento

1. **Docklinkapp** envia requisição via POST para `/api/receive`
2. **HUB** salva no banco de dados com status "pending"
3. **Thread de processamento** pega próxima requisição pendente
4. **Se houver file_urls**: Baixa todos os arquivos e extrai texto (PDF/Word/OCR)
5. **OpenAI API** processa todo o conteúdo junto (contexto completo)
6. **HUB** atualiza status para "completed" e salva resposta
7. **HUB** envia callback automático para Docklinkapp (se URL fornecida)
8. **Dashboard** mostra tudo em tempo real

## 🛠️ Tecnologias

- **Backend**: Flask (Python 3.11)
- **Banco de Dados**: PostgreSQL
- **IA**: OpenAI API (GPT-4o)
- **Frontend**: HTML, CSS, JavaScript
- **Bibliotecas Python**:
  - `psycopg2-binary` - Conexão PostgreSQL
  - `openai` - Cliente OpenAI API
  - `flask-cors` - CORS para API REST
  - `pypdf` - Extração de texto de PDFs
  - `python-docx` - Extração de texto de arquivos Word
  - `Pillow` - Processamento de imagens
  - `pytesseract` - OCR para extração de texto de imagens
  - `requests` - Download de arquivos via HTTP

## 📝 Status da Fila

- **pending** - Na fila aguardando processamento
- **processing** - Sendo processado no momento
- **completed** - Processamento concluído com sucesso
- **error** - Erro durante processamento

## ⚡ Performance

- Processamento assíncrono em thread dedicada
- Auto-refresh do dashboard a cada 5 segundos
- Indexação otimizada no banco de dados
- Paginação automática nas listagens
