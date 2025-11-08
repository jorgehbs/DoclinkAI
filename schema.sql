-- Schema para armazenar requisições e respostas do HUB
CREATE TABLE IF NOT EXISTS requests (
    id SERIAL PRIMARY KEY,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    prompt TEXT NOT NULL,
    text_content TEXT,
    file_content TEXT,
    file_url TEXT,
    file_urls JSONB,
    audio_url TEXT,
    audio_urls JSONB,
    metadata JSONB,
    status VARCHAR(50) DEFAULT 'pending',
    openai_response TEXT,
    error_message TEXT,
    docklinkapp_callback_url TEXT,
    callback_sent BOOLEAN DEFAULT FALSE,
    callback_error_message TEXT,
    callback_attempts INTEGER DEFAULT 0,
    last_callback_attempt TIMESTAMP,
    processing_started_at TIMESTAMP,
    processing_completed_at TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_requests_status ON requests(status);
CREATE INDEX IF NOT EXISTS idx_requests_created_at ON requests(created_at DESC);

-- Tabela para gerenciar API Keys externas
CREATE TABLE IF NOT EXISTS api_keys (
    id SERIAL PRIMARY KEY,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    key_hash VARCHAR(64) NOT NULL UNIQUE,
    key_prefix VARCHAR(10) NOT NULL,
    name VARCHAR(255) NOT NULL,
    description TEXT,
    is_active BOOLEAN DEFAULT TRUE,
    last_used_at TIMESTAMP,
    request_count INTEGER DEFAULT 0,
    daily_request_count INTEGER DEFAULT 0,
    daily_reset_at DATE DEFAULT CURRENT_DATE,
    rate_limit_per_minute INTEGER DEFAULT 100,
    rate_limit_per_day INTEGER DEFAULT 10000,
    metadata JSONB
);

-- Tabela para auditoria de requisições da API externa
CREATE TABLE IF NOT EXISTS api_requests (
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

CREATE INDEX IF NOT EXISTS idx_api_keys_key_hash ON api_keys(key_hash);
CREATE INDEX IF NOT EXISTS idx_api_keys_is_active ON api_keys(is_active);
CREATE INDEX IF NOT EXISTS idx_api_requests_api_key_id ON api_requests(api_key_id);
CREATE INDEX IF NOT EXISTS idx_api_requests_created_at ON api_requests(created_at DESC);
