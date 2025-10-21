# HUB OpenAI - Sistema de Processamento de Requisições

## Visão Geral
Sistema HUB para receber requisições do Docklinkapp, processar com OpenAI API e enviar respostas de volta via endpoints.

## Funcionalidades
- **Endpoint de Recepção**: `/api/receive` - Recebe prompt + textos/arquivos/URLs
- **Processamento de Arquivos**: Suporte para PDF, Word e Imagens via URL
- **Extração de Texto**: PDFs (pypdf), Word (python-docx), Imagens com OCR (pytesseract)
- **Processamento Assíncrono**: Fila de processamento com thread dedicada
- **Integração OpenAI**: Análise de conteúdo usando GPT-4o
- **Callback Automático**: Envia respostas de volta para o Docklinkapp
- **Dashboard Web**: Interface visual para monitorar fila e histórico
- **Estatísticas**: Métricas em tempo real de processamento
- **Segurança**: Validação de URLs, proteção SSRF, limite de 50MB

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
- file_url para arquivos remotos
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

**Com arquivo de URL:**
```json
{
  "prompt": "Analise este documento",
  "file_url": "https://exemplo.com/documento.pdf",
  "callback_url": "https://seu-app.com/callback"
}
```

**Tipos de arquivo suportados via file_url:**
- PDFs (.pdf)
- Word (.docx, .doc)
- Imagens (.png, .jpg, .jpeg, .gif, .bmp, .tiff) com OCR

### GET /api/status/{request_id}
Consulta status de requisição específica

### GET /api/requests
Lista todas as requisições (suporta filtros e paginação)

### GET /api/stats
Estatísticas do sistema

## Tecnologias
- **Backend**: Flask + Python 3.11
- **Banco de Dados**: PostgreSQL
- **IA**: OpenAI API (GPT-4o)
- **Processamento de Arquivos**: pypdf, python-docx, Pillow, pytesseract
- **Frontend**: HTML/CSS/JavaScript vanilla

## Últimas Mudanças
- **21/10/2025**: Adicionado suporte para processamento de arquivos via URL (file_url)
  - Download seguro com validação SSRF
  - Extração de texto de PDFs, Word e Imagens (OCR)
  - Limite de 50MB por arquivo
  - Integrado ao fluxo de processamento OpenAI
