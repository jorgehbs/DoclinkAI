import os
import json
from datetime import datetime
from flask import Flask, request, jsonify, render_template
from flask_cors import CORS
import psycopg2
from psycopg2.extras import RealDictCursor
from openai import OpenAI
import threading
import time

app = Flask(__name__)
CORS(app)

# Configuração OpenAI
openai_client = OpenAI(api_key=os.getenv('OPENAI_API_KEY'))

# Configuração do banco de dados
DATABASE_URL = os.getenv('DATABASE_URL')

def get_db_connection():
    """Cria conexão com o banco de dados"""
    return psycopg2.connect(DATABASE_URL, cursor_factory=RealDictCursor)

def process_queue():
    """Thread que processa a fila de requisições pendentes"""
    while True:
        try:
            conn = get_db_connection()
            cur = conn.cursor()
            
            # Busca próxima requisição pendente
            cur.execute("""
                UPDATE requests 
                SET status = 'processing', 
                    processing_started_at = %s,
                    updated_at = %s
                WHERE id = (
                    SELECT id FROM requests 
                    WHERE status = 'pending' 
                    ORDER BY created_at ASC 
                    LIMIT 1
                    FOR UPDATE SKIP LOCKED
                )
                RETURNING *
            """, (datetime.now(), datetime.now()))
            
            request_data = cur.fetchone()
            conn.commit()
            
            if request_data:
                try:
                    # Processa com OpenAI
                    messages = [{"role": "user", "content": request_data['prompt']}]
                    
                    # Adiciona conteúdo de texto se houver
                    if request_data['text_content']:
                        messages.append({
                            "role": "user", 
                            "content": f"Texto adicional para análise:\n{request_data['text_content']}"
                        })
                    
                    # Adiciona conteúdo de arquivo se houver
                    if request_data['file_content']:
                        messages.append({
                            "role": "user",
                            "content": f"Conteúdo do arquivo:\n{request_data['file_content']}"
                        })
                    
                    # Chama OpenAI API
                    # the newest OpenAI model is "gpt-5" which was released August 7, 2025.
                    # do not change this unless explicitly requested by the user
                    response = openai_client.chat.completions.create(
                        model="gpt-4o",
                        messages=messages
                    )
                    
                    openai_response = response.choices[0].message.content
                    
                    # Atualiza com sucesso
                    cur.execute("""
                        UPDATE requests 
                        SET status = 'completed',
                            openai_response = %s,
                            processing_completed_at = %s,
                            updated_at = %s
                        WHERE id = %s
                    """, (openai_response, datetime.now(), datetime.now(), request_data['id']))
                    conn.commit()
                    
                    # Envia callback se houver URL
                    if request_data['docklinkapp_callback_url']:
                        send_callback(request_data['id'], request_data['docklinkapp_callback_url'], openai_response)
                    
                except Exception as e:
                    # Atualiza com erro
                    cur.execute("""
                        UPDATE requests 
                        SET status = 'error',
                            error_message = %s,
                            processing_completed_at = %s,
                            updated_at = %s
                        WHERE id = %s
                    """, (str(e), datetime.now(), datetime.now(), request_data['id']))
                    conn.commit()
            
            cur.close()
            conn.close()
            
        except Exception as e:
            print(f"Erro no processamento da fila: {e}")
        
        # Aguarda 2 segundos antes de verificar novamente
        time.sleep(2)

def validate_callback_url(url):
    """Valida URL de callback para prevenir SSRF"""
    from urllib.parse import urlparse
    
    if not url:
        return False
    
    try:
        parsed = urlparse(url)
        
        # Exige HTTPS
        if parsed.scheme != 'https':
            return False
        
        # Bloqueia IPs privados e localhost
        hostname = parsed.hostname
        if not hostname:
            return False
        
        # Bloqueia localhost, IPs privados
        blocked_hosts = ['localhost', '127.0.0.1', '0.0.0.0', '::1']
        if hostname.lower() in blocked_hosts:
            return False
        
        # Bloqueia ranges privados comuns
        if hostname.startswith('10.') or hostname.startswith('192.168.') or hostname.startswith('172.'):
            return False
        
        return True
    except Exception:
        return False

def send_callback(request_id, callback_url, response_text):
    """Envia callback para o Docklinkapp com validação e tratamento de erros"""
    import requests as http_requests
    
    conn = get_db_connection()
    cur = conn.cursor()
    
    try:
        # Valida URL para prevenir SSRF
        if not validate_callback_url(callback_url):
            error_msg = "URL de callback inválida ou insegura (apenas HTTPS para domínios públicos)"
            cur.execute("""
                UPDATE requests 
                SET callback_error_message = %s,
                    callback_attempts = callback_attempts + 1,
                    last_callback_attempt = %s,
                    updated_at = %s
                WHERE id = %s
            """, (error_msg, datetime.now(), datetime.now(), request_id))
            conn.commit()
            print(f"Callback bloqueado para request {request_id}: {error_msg}")
            return
        
        payload = {
            "request_id": request_id,
            "response": response_text,
            "status": "completed",
            "timestamp": datetime.now().isoformat()
        }
        
        http_response = http_requests.post(
            callback_url,
            json=payload,
            timeout=10
        )
        
        # Verifica se o callback foi bem-sucedido (2xx)
        if 200 <= http_response.status_code < 300:
            cur.execute("""
                UPDATE requests 
                SET callback_sent = TRUE,
                    callback_attempts = callback_attempts + 1,
                    last_callback_attempt = %s,
                    updated_at = %s
                WHERE id = %s
            """, (datetime.now(), datetime.now(), request_id))
            print(f"Callback enviado com sucesso para request {request_id}: {http_response.status_code}")
        else:
            # Callback falhou - armazena erro
            error_msg = f"HTTP {http_response.status_code}: {http_response.text[:200]}"
            cur.execute("""
                UPDATE requests 
                SET callback_error_message = %s,
                    callback_attempts = callback_attempts + 1,
                    last_callback_attempt = %s,
                    updated_at = %s
                WHERE id = %s
            """, (error_msg, datetime.now(), datetime.now(), request_id))
            print(f"Callback falhou para request {request_id}: {error_msg}")
        
        conn.commit()
        
    except Exception as e:
        # Erro na tentativa de callback - armazena erro
        error_msg = str(e)[:500]
        cur.execute("""
            UPDATE requests 
            SET callback_error_message = %s,
                callback_attempts = callback_attempts + 1,
                last_callback_attempt = %s,
                updated_at = %s
            WHERE id = %s
        """, (error_msg, datetime.now(), datetime.now(), request_id))
        conn.commit()
        print(f"Erro ao enviar callback para request {request_id}: {e}")
    
    finally:
        cur.close()
        conn.close()

# Inicia thread de processamento
processing_thread = threading.Thread(target=process_queue, daemon=True)
processing_thread.start()

@app.route('/')
def dashboard():
    """Dashboard principal"""
    return render_template('dashboard.html')

@app.route('/api/receive', methods=['POST'])
def receive_request():
    """Endpoint para receber requisições do Docklinkapp"""
    try:
        data = request.json
        
        # Validação básica
        if not data or 'prompt' not in data:
            return jsonify({'error': 'Prompt é obrigatório'}), 400
        
        # Valida callback URL se fornecida
        callback_url = data.get('callback_url')
        if callback_url and not validate_callback_url(callback_url):
            return jsonify({
                'error': 'URL de callback inválida',
                'details': 'A URL de callback deve ser HTTPS e não pode apontar para endereços privados ou localhost'
            }), 400
        
        # Salva no banco de dados
        conn = get_db_connection()
        cur = conn.cursor()
        
        cur.execute("""
            INSERT INTO requests 
            (prompt, text_content, file_content, docklinkapp_callback_url)
            VALUES (%s, %s, %s, %s)
            RETURNING id
        """, (
            data.get('prompt'),
            data.get('text_content'),
            data.get('file_content'),
            callback_url
        ))
        
        request_id = cur.fetchone()['id']
        conn.commit()
        cur.close()
        conn.close()
        
        return jsonify({
            'success': True,
            'request_id': request_id,
            'message': 'Requisição recebida e adicionada à fila'
        }), 201
        
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/status/<int:request_id>', methods=['GET'])
def get_status(request_id):
    """Consulta status de uma requisição específica"""
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        
        cur.execute("SELECT * FROM requests WHERE id = %s", (request_id,))
        request_data = cur.fetchone()
        
        cur.close()
        conn.close()
        
        if not request_data:
            return jsonify({'error': 'Requisição não encontrada'}), 404
        
        return jsonify(dict(request_data)), 200
        
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/requests', methods=['GET'])
def get_all_requests():
    """Lista todas as requisições"""
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        
        # Paginação
        page = request.args.get('page', 1, type=int)
        per_page = request.args.get('per_page', 50, type=int)
        offset = (page - 1) * per_page
        
        # Filtro de status
        status_filter = request.args.get('status')
        
        if status_filter:
            cur.execute("""
                SELECT * FROM requests 
                WHERE status = %s
                ORDER BY created_at DESC 
                LIMIT %s OFFSET %s
            """, (status_filter, per_page, offset))
        else:
            cur.execute("""
                SELECT * FROM requests 
                ORDER BY created_at DESC 
                LIMIT %s OFFSET %s
            """, (per_page, offset))
        
        requests_data = cur.fetchall()
        
        # Conta total
        cur.execute("SELECT COUNT(*) as total FROM requests")
        total = cur.fetchone()['total']
        
        cur.close()
        conn.close()
        
        return jsonify({
            'requests': [dict(r) for r in requests_data],
            'total': total,
            'page': page,
            'per_page': per_page
        }), 200
        
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/stats', methods=['GET'])
def get_stats():
    """Estatísticas do HUB"""
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        
        # Estatísticas por status
        cur.execute("""
            SELECT 
                status,
                COUNT(*) as count
            FROM requests
            GROUP BY status
        """)
        stats_by_status = {row['status']: row['count'] for row in cur.fetchall()}
        
        # Total de requisições
        cur.execute("SELECT COUNT(*) as total FROM requests")
        total = cur.fetchone()['total']
        
        # Tempo médio de processamento
        cur.execute("""
            SELECT 
                AVG(EXTRACT(EPOCH FROM (processing_completed_at - processing_started_at))) as avg_seconds
            FROM requests
            WHERE status = 'completed' AND processing_completed_at IS NOT NULL
        """)
        avg_time_result = cur.fetchone()
        avg_processing_time = avg_time_result['avg_seconds'] if avg_time_result['avg_seconds'] else 0
        
        cur.close()
        conn.close()
        
        return jsonify({
            'total': total,
            'by_status': stats_by_status,
            'avg_processing_time_seconds': round(avg_processing_time, 2) if avg_processing_time else 0
        }), 200
        
    except Exception as e:
        return jsonify({'error': str(e)}), 500

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=False)
