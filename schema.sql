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
