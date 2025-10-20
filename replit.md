# HUB OpenAI - Sistema de Processamento de Requisições

## Visão Geral
Sistema HUB para receber requisições do Docklinkapp, processar com OpenAI API e enviar respostas de volta via endpoints.

## Funcionalidades
- **Endpoint de Recepção**: `/api/receive` - Recebe prompt + textos/arquivos
- **Processamento Assíncrono**: Fila de processamento com thread dedicada
- **Integração OpenAI**: Análise de conteúdo usando GPT-4o
- **Callback Automático**: Envia respostas de volta para o Docklinkapp
- **Dashboard Web**: Interface visual para monitorar fila e histórico
- **Estatísticas**: Métricas em tempo real de processamento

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
- Status (pending, processing, completed, error)
- Resposta OpenAI, erros
- URL de callback e status de envio

## API Endpoints

### POST /api/receive
Recebe nova requisição para processamento
```json
{
  "prompt": "Analise este texto",
  "text_content": "Texto opcional",
  "file_content": "Conteúdo de arquivo opcional",
  "callback_url": "https://seu-app.com/callback"
}
```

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
- **Frontend**: HTML/CSS/JavaScript vanilla

## Data: 20 de outubro de 2025
