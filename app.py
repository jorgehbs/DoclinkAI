import os
import json
import queue
from datetime import datetime, date, timedelta
from flask import Flask, request, jsonify, render_template
from flask_cors import CORS
from flask_socketio import SocketIO, emit
import psycopg2
from psycopg2.extras import RealDictCursor
from openai import OpenAI
import threading
import time
import requests as http_requests
from urllib.parse import urlparse
from io import BytesIO
from pypdf import PdfReader
from docx import Document
from PIL import Image
import pytesseract
import fitz
import hashlib
import secrets
from functools import wraps
from collections import defaultdict

# Fila bloqueante para processar requisições - elimina polling contínuo
request_queue = queue.Queue()
queued_ids = set()  # Rastreia IDs atualmente na fila para evitar duplicatas
queued_ids_lock = threading.Lock()  # Lock para acesso thread-safe

def safe_enqueue(request_id):
    """Adiciona ID à fila de forma thread-safe, evitando duplicatas"""
    with queued_ids_lock:
        if request_id not in queued_ids:
            queued_ids.add(request_id)
            request_queue.put(request_id)
            return True
    return False

def safe_dequeue():
    """Remove ID da fila de forma thread-safe"""
    request_id = request_queue.get(block=True)
    with queued_ids_lock:
        queued_ids.discard(request_id)
    return request_id

app = Flask(__name__)
CORS(app)
socketio = SocketIO(app, cors_allowed_origins="*")

# Configuração OpenAI
openai_client = OpenAI(api_key=os.getenv('OPENAI_API_KEY'))

# Configuração do banco de dados
DATABASE_URL = os.getenv('DATABASE_URL')

# Configurações de processamento de arquivos
MAX_FILE_SIZE = 50 * 1024 * 1024  # 50MB
MAX_AUDIO_SIZE = 25 * 1024 * 1024  # 25MB (limite da Whisper API)
ALLOWED_EXTENSIONS = {'.pdf', '.docx', '.doc', '.png', '.jpg', '.jpeg', '.gif', '.bmp', '.tiff'}
ALLOWED_AUDIO_EXTENSIONS = {'.mp3', '.mp4', '.mpeg', '.mpga', '.m4a', '.wav', '.webm'}

# Sistema de logging em memória
processing_logs = []
MAX_LOGS = 200

# Rate limiting em memória
rate_limit_cache = defaultdict(lambda: {'minute': {'count': 0, 'reset_at': datetime.now()}, 
                                        'day': {'count': 0, 'reset_at': date.today()}})

# Estatísticas do worker (substitui polling_stats antigo)
worker_stats = {
    'requests_processed': 0,
    'last_processed_at': None,
    'worker_started_at': None,
    'currently_processing': False
}

def log_request_metric(endpoint, method, ip_address, user_agent, status_code, response_time_ms, request_size=0, metadata=None):
    """Registra métrica de requisição HTTP no banco"""
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO request_metrics 
            (endpoint, method, ip_address, user_agent, response_status, response_time_ms, request_size_bytes, metadata)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """, (endpoint, method, ip_address, user_agent, status_code, response_time_ms, request_size, json.dumps(metadata) if metadata else None))
        conn.commit()
        cur.close()
        conn.close()
    except Exception as e:
        print(f"[METRICS] Erro ao salvar métrica: {e}")

def log_processing_metric(request_id, stage, duration_ms, details=None):
    """Registra métrica de etapa de processamento"""
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO processing_metrics (request_id, stage, duration_ms, details)
            VALUES (%s, %s, %s, %s)
        """, (request_id, stage, duration_ms, json.dumps(details) if details else None))
        conn.commit()
        cur.close()
        conn.close()
    except Exception as e:
        print(f"[METRICS] Erro ao salvar métrica de processamento: {e}")

def hydrate_queue():
    """Carrega requisições pendentes e travadas em 'processing' no startup (com retry)"""
    max_retries = 3
    for attempt in range(max_retries):
        try:
            conn = get_db_connection()
            cur = conn.cursor()
            
            # No startup, recupera TODAS em 'processing' (assumindo que app reiniciou)
            # Isso é seguro pois o startup significa que worker anterior morreu
            cur.execute("""
                SELECT id, status FROM requests 
                WHERE status IN ('pending', 'processing')
                ORDER BY created_at ASC
            """)
            rows = cur.fetchall()
            
            # Reseta status das que estão em 'processing' antes de enfileirar
            processing_ids = [r['id'] for r in rows if r['status'] == 'processing']
            if processing_ids:
                cur.execute("""
                    UPDATE requests 
                    SET status = 'pending', processing_started_at = NULL, updated_at = %s
                    WHERE id = ANY(%s)
                """, (datetime.now(), processing_ids))
                conn.commit()
                print(f"[WORKER] Recuperadas {len(processing_ids)} requisições que estavam em 'processing' (startup)")
            
            cur.close()
            conn.close()
            
            for row in rows:
                safe_enqueue(row['id'])
            
            if rows:
                print(f"[WORKER] Hidratação: {len(rows)} requisições carregadas na fila")
            return len(rows)
        except Exception as e:
            print(f"[WORKER] Erro ao hidratar fila (tentativa {attempt+1}/{max_retries}): {e}")
            if attempt < max_retries - 1:
                time.sleep(2 ** attempt)  # Backoff exponencial: 1s, 2s, 4s
            else:
                print("[WORKER] Hidratação falhou após todas tentativas - recovery loop irá recuperar")
    return 0

def recover_stuck_jobs():
    """Recupera jobs travados em 'processing' > 10 min"""
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        
        cur.execute("""
            SELECT id FROM requests 
            WHERE status = 'processing' 
              AND processing_started_at < NOW() - INTERVAL '10 minutes'
        """)
        stuck = cur.fetchall()
        
        if stuck:
            stuck_ids = [r['id'] for r in stuck]
            cur.execute("""
                UPDATE requests 
                SET status = 'pending', processing_started_at = NULL, updated_at = %s
                WHERE id = ANY(%s) AND status = 'processing'
            """, (datetime.now(), stuck_ids))
            conn.commit()
            
            for row in stuck:
                safe_enqueue(row['id'])
            
            print(f"[RECOVERY] Recuperadas {len(stuck)} requisições travadas")
        
        cur.close()
        conn.close()
        return len(stuck) if stuck else 0
    except Exception as e:
        print(f"[RECOVERY] Erro: {e}")
        return 0

def recover_orphan_pending():
    """Recupera jobs pending órfãos (não estão na fila em memória)"""
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        
        cur.execute("""
            SELECT id FROM requests 
            WHERE status = 'pending'
            ORDER BY created_at ASC
        """)
        pending = cur.fetchall()
        
        cur.close()
        conn.close()
        
        recovered = 0
        if pending:
            for row in pending:
                if safe_enqueue(row['id']):  # Só conta se não estava já na fila
                    recovered += 1
            if recovered > 0:
                print(f"[RECOVERY] Re-enfileiradas {recovered} requisições pending órfãs")
        
        return recovered
    except Exception as e:
        print(f"[RECOVERY] Erro ao recuperar pending órfãs: {e}")
        return 0

def recovery_loop():
    """Loop autônomo de recuperação - roda a cada 5 min para garantir que nenhum job fique travado
    Impacto no Autoscale: ~288 wakes/dia vs ~43200/dia do polling antigo = 99.3% de redução"""
    while True:
        time.sleep(300)  # 5 minutos
        
        # Recupera jobs travados em 'processing' > 10 min
        recovered_stuck = recover_stuck_jobs()
        if recovered_stuck > 0:
            print(f"[RECOVERY-LOOP] Recuperadas {recovered_stuck} requisições travadas")
        
        # Recupera jobs pending órfãos (falha de hidratação)
        recovered_orphan = recover_orphan_pending()
        if recovered_orphan > 0:
            print(f"[RECOVERY-LOOP] Re-enfileiradas {recovered_orphan} requisições órfãs")



def add_log(message, level="INFO"):
    """Adiciona log ao sistema de logging em memória"""
    log_entry = {
        "timestamp": datetime.now().isoformat(),
        "level": level,
        "message": message
    }
    processing_logs.append(log_entry)
    if len(processing_logs) > MAX_LOGS:
        processing_logs.pop(0)
    print(f"[{level}] {message}")  # Também imprime no console

def get_db_connection():
    """Cria conexão com o banco de dados"""
    return psycopg2.connect(DATABASE_URL, cursor_factory=RealDictCursor)

def generate_api_key():
    """Gera uma nova API Key segura"""
    # Gera 32 bytes aleatórios (256 bits de entropia)
    raw_key = secrets.token_urlsafe(32)
    # Prefixo para identificação fácil
    prefix = "hub_" + raw_key[:6]
    # Hash da key para armazenar no banco
    key_hash = hashlib.sha256(raw_key.encode()).hexdigest()
    
    return raw_key, prefix, key_hash

def verify_api_key(provided_key):
    """Verifica se a API Key é válida e ativa"""
    try:
        # Calcula hash da key fornecida
        key_hash = hashlib.sha256(provided_key.encode()).hexdigest()
        
        conn = get_db_connection()
        cur = conn.cursor()
        
        # Busca a API Key no banco
        cur.execute("""
            SELECT * FROM api_keys 
            WHERE key_hash = %s AND is_active = TRUE
        """, (key_hash,))
        
        api_key_data = cur.fetchone()
        
        if not api_key_data:
            cur.close()
            conn.close()
            return None, "API Key inválida ou inativa"
        
        # Atualiza last_used_at
        cur.execute("""
            UPDATE api_keys 
            SET last_used_at = NOW()
            WHERE id = %s
        """, (api_key_data['id'],))
        
        conn.commit()
        cur.close()
        conn.close()
        
        return api_key_data, None
        
    except Exception as e:
        add_log(f"Erro ao verificar API Key: {str(e)}", "ERROR")
        return None, "Erro ao verificar API Key"

def check_rate_limit(api_key_data):
    """Verifica rate limiting para a API Key"""
    try:
        api_key_id = api_key_data['id']
        now = datetime.now()
        today = date.today()
        
        conn = get_db_connection()
        cur = conn.cursor()
        
        # Verifica se precisa resetar contador diário
        if api_key_data['daily_reset_at'] < today:
            cur.execute("""
                UPDATE api_keys 
                SET daily_request_count = 0, daily_reset_at = %s
                WHERE id = %s
            """, (today, api_key_id))
            api_key_data['daily_request_count'] = 0
        
        # Verifica rate limit diário
        if api_key_data['daily_request_count'] >= api_key_data['rate_limit_per_day']:
            cur.close()
            conn.close()
            return False, f"Limite diário excedido ({api_key_data['rate_limit_per_day']} requisições/dia)"
        
        # Verifica rate limit por minuto usando cache em memória
        cache = rate_limit_cache[api_key_id]
        if (now - cache['minute']['reset_at']).total_seconds() > 60:
            cache['minute'] = {'count': 0, 'reset_at': now}
        
        if cache['minute']['count'] >= api_key_data['rate_limit_per_minute']:
            cur.close()
            conn.close()
            return False, f"Limite por minuto excedido ({api_key_data['rate_limit_per_minute']} requisições/minuto)"
        
        # Incrementa contadores
        cache['minute']['count'] += 1
        
        cur.execute("""
            UPDATE api_keys 
            SET request_count = request_count + 1,
                daily_request_count = daily_request_count + 1
            WHERE id = %s
        """, (api_key_id,))
        
        conn.commit()
        cur.close()
        conn.close()
        
        return True, None
        
    except Exception as e:
        add_log(f"Erro ao verificar rate limit: {str(e)}", "ERROR")
        return False, "Erro ao verificar limite de requisições"

def require_api_key(f):
    """Decorator para endpoints que requerem API Key"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        # Extrai API Key do header Authorization
        auth_header = request.headers.get('Authorization', '')
        
        if not auth_header.startswith('Bearer '):
            return jsonify({'error': 'API Key não fornecida. Use header Authorization: Bearer YOUR_API_KEY'}), 401
        
        api_key = auth_header.replace('Bearer ', '').strip()
        
        # Verifica se a API Key é válida
        api_key_data, error = verify_api_key(api_key)
        if not api_key_data:
            return jsonify({'error': error}), 401
        
        # Verifica rate limiting
        allowed, error = check_rate_limit(api_key_data)
        if not allowed:
            return jsonify({'error': error}), 429
        
        # Adiciona dados da API Key ao request
        request.api_key_data = api_key_data
        
        return f(*args, **kwargs)
    
    return decorated_function

def log_api_request(api_key_id, endpoint, method, request_body, response_body, status_code, 
                   processing_time_ms, error_message=None, request_id=None):
    """Registra requisição da API externa para auditoria"""
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        
        ip_address = request.remote_addr or request.headers.get('X-Forwarded-For', 'unknown')
        user_agent = request.headers.get('User-Agent', 'unknown')
        
        cur.execute("""
            INSERT INTO api_requests 
            (api_key_id, endpoint, method, request_body, response_body, status_code, 
             ip_address, user_agent, processing_time_ms, error_message, request_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (
            api_key_id,
            endpoint,
            method,
            json.dumps(request_body) if request_body else None,
            json.dumps(response_body) if response_body else None,
            status_code,
            ip_address,
            user_agent,
            processing_time_ms,
            error_message,
            request_id
        ))
        
        conn.commit()
        cur.close()
        conn.close()
        
    except Exception as e:
        add_log(f"Erro ao registrar requisição API: {str(e)}", "ERROR")

def validate_file_url(url):
    """Valida URL de arquivo para download seguro"""
    if not url:
        return False, "URL não fornecida"
    
    try:
        parsed = urlparse(url)
        
        if parsed.scheme not in ['https', 'http']:
            return False, "Apenas URLs HTTP/HTTPS são permitidas"
        
        hostname = parsed.hostname
        if not hostname:
            return False, "URL inválida"
        
        blocked_hosts = ['localhost', '127.0.0.1', '0.0.0.0', '::1']
        if hostname.lower() in blocked_hosts:
            return False, "URLs localhost não são permitidas"
        
        if hostname.startswith('10.') or hostname.startswith('192.168.') or hostname.startswith('172.'):
            return False, "IPs privados não são permitidos"
        
        return True, "OK"
    except Exception as e:
        return False, f"Erro ao validar URL: {str(e)}"

def download_file_from_url(url):
    """Baixa arquivo de URL com validação de segurança"""
    is_valid, message = validate_file_url(url)
    if not is_valid:
        raise ValueError(f"URL inválida: {message}")
    
    try:
        response = http_requests.get(url, timeout=30, stream=True)
        response.raise_for_status()
        
        content_length = response.headers.get('content-length')
        if content_length and int(content_length) > MAX_FILE_SIZE:
            raise ValueError(f"Arquivo muito grande. Máximo permitido: {MAX_FILE_SIZE / (1024*1024)}MB")
        
        file_data = BytesIO()
        downloaded = 0
        
        for chunk in response.iter_content(chunk_size=8192):
            downloaded += len(chunk)
            if downloaded > MAX_FILE_SIZE:
                raise ValueError(f"Arquivo muito grande. Máximo permitido: {MAX_FILE_SIZE / (1024*1024)}MB")
            file_data.write(chunk)
        
        file_data.seek(0)
        
        file_extension = os.path.splitext(urlparse(url).path)[1].lower()
        if file_extension not in ALLOWED_EXTENSIONS:
            content_type = response.headers.get('content-type', '').lower()
            if 'pdf' in content_type:
                file_extension = '.pdf'
            elif 'word' in content_type or 'document' in content_type:
                file_extension = '.docx'
            elif 'image' in content_type:
                file_extension = '.png'
            else:
                raise ValueError(f"Tipo de arquivo não suportado. Permitidos: {', '.join(ALLOWED_EXTENSIONS)}")
        
        return file_data, file_extension
        
    except http_requests.exceptions.RequestException as e:
        raise ValueError(f"Erro ao baixar arquivo: {str(e)}")

def deduplicate_ocr_text(text, num_pages=1):
    """
    Remove duplicações comuns em PDFs médicos:
    - Cabeçalhos/rodapés repetidos em todas as páginas
    - Metadados redundantes (paciente, data, convênio, etc)
    - Assinaturas digitais duplicadas
    - Linhas completamente idênticas
    """
    try:
        add_log(f"🧹 Iniciando deduplicação de texto OCR ({len(text)} caracteres, {num_pages} páginas)...")
        original_length = len(text)
        
        lines = text.split('\n')
        add_log(f"  📄 Total de linhas: {len(lines)}")
        
        # 1. Detecta e remove linhas que aparecem em todas as páginas (cabeçalhos/rodapés)
        if num_pages > 1:
            line_counts = {}
            for line in lines:
                stripped = line.strip()
                if len(stripped) > 10:  # Ignora linhas muito curtas
                    line_counts[stripped] = line_counts.get(stripped, 0) + 1
            
            # Linhas que aparecem exatamente num_pages vezes = cabeçalho/rodapé
            repeated_headers = {line for line, count in line_counts.items() if count >= num_pages}
            
            if repeated_headers:
                add_log(f"  🔍 Detectados {len(repeated_headers)} cabeçalhos/rodapés repetidos")
                # Mantém só primeira ocorrência
                seen_headers = set()
                deduplicated_lines = []
                for line in lines:
                    stripped = line.strip()
                    if stripped in repeated_headers:
                        if stripped not in seen_headers:
                            deduplicated_lines.append(line)
                            seen_headers.add(stripped)
                    else:
                        deduplicated_lines.append(line)
                lines = deduplicated_lines
                add_log(f"  ✓ {len(repeated_headers) * (num_pages - 1)} linhas de cabeçalho/rodapé removidas")
        
        # 2. Remove linhas duplicadas consecutivas (ex: assinatura digital repetida)
        deduplicated_lines = []
        prev_line = None
        consecutive_removed = 0
        for line in lines:
            stripped = line.strip()
            if stripped != prev_line or len(stripped) == 0:
                deduplicated_lines.append(line)
                prev_line = stripped
            else:
                consecutive_removed += 1
        lines = deduplicated_lines
        if consecutive_removed > 0:
            add_log(f"  ✓ {consecutive_removed} linhas consecutivas duplicadas removidas")
        
        # 3. Consolida metadados médicos comuns (aparecem múltiplas vezes)
        metadata_patterns = [
            'Paciente:', 'Data:', 'Convênio:', 'Sexo:', 'Idade:', 
            'Data de Nascimento:', 'Solicitante:', 'CRM', 'CPF:'
        ]
        
        metadata_lines = {}
        non_metadata_lines = []
        
        for line in lines:
            is_metadata = False
            for pattern in metadata_patterns:
                if pattern in line and len(line.strip()) < 200:  # Metadados são curtos
                    if pattern not in metadata_lines:
                        metadata_lines[pattern] = line
                    is_metadata = True
                    break
            if not is_metadata:
                non_metadata_lines.append(line)
        
        if metadata_lines:
            add_log(f"  ✓ {len(metadata_lines)} tipos de metadados consolidados")
            # Reconstrói: metadados primeiro, depois conteúdo
            lines = list(metadata_lines.values()) + [''] + non_metadata_lines
        
        # 4. Remove assinaturas digitais repetidas (mantém só última)
        signature_indices = []
        for i, line in enumerate(lines):
            if 'assinado eletronicamente' in line.lower() or 'assinatura eletrônica' in line.lower():
                signature_indices.append(i)
        
        if len(signature_indices) > 1:
            add_log(f"  ✓ {len(signature_indices) - 1} assinaturas digitais duplicadas removidas")
            # Remove todas menos a última
            lines = [line for i, line in enumerate(lines) if i not in signature_indices[:-1]]
        
        # Reconstrói texto
        deduplicated_text = '\n'.join(lines).strip()
        final_length = len(deduplicated_text)
        reduction = ((original_length - final_length) / original_length * 100) if original_length > 0 else 0
        
        add_log(f"✅ DEDUPLICAÇÃO CONCLUÍDA!", "SUCCESS")
        add_log(f"  📊 Antes: {original_length} caracteres")
        add_log(f"  📊 Depois: {final_length} caracteres")
        add_log(f"  📊 Redução: {reduction:.1f}% ({original_length - final_length} caracteres removidos)")
        
        return deduplicated_text
        
    except Exception as e:
        add_log(f"⚠️ Erro na deduplicação (usando texto original): {str(e)}", "WARNING")
        return text

def extract_text_from_pdf(file_data):
    """Extrai texto de arquivo PDF com fallback automático para OCR"""
    try:
        add_log("🔍 Iniciando extração de PDF...")
        
        # Primeira tentativa: pypdf (rápido, funciona com PDFs de texto real)
        file_data.seek(0)
        pdf = PdfReader(file_data)
        num_pages = len(pdf.pages)
        text = ""
        for page in pdf.pages:
            text += page.extract_text() + "\n"
        text = text.strip()
        
        add_log(f"📄 pypdf extraiu {len(text)} caracteres de {num_pages} páginas")
        
        # Se extraiu texto suficiente, retorna (threshold aumentado para detectar PDFs com só cabeçalhos)
        if len(text) > 800:
            add_log(f"✓ PDF extraído com pypdf ({len(text)} caracteres) - texto suficiente, OCR não necessário", "SUCCESS")
            # Aplica deduplicação mesmo em PDFs de texto
            text = deduplicate_ocr_text(text, num_pages)
            return text
        
        # Se texto vazio ou muito curto, usa OCR (PDFs digitalizados)
        add_log(f"⚠ PDF com pouco texto ({len(text)} chars), APLICANDO OCR AUTOMÁTICO...", "WARNING")
        file_data.seek(0)
        
        # Abre PDF com PyMuPDF e converte páginas em imagens
        add_log("🖼 Convertendo PDF em imagens com PyMuPDF...")
        pdf_document = fitz.open(stream=file_data.read(), filetype="pdf")
        num_pages = len(pdf_document)
        add_log(f"📑 PDF tem {num_pages} página(s)")
        
        ocr_text = ""
        for page_num in range(num_pages):
            add_log(f"  🔍 OCR na página {page_num + 1}/{num_pages}...")
            page = pdf_document[page_num]
            
            # Renderiza página como imagem em alta resolução
            pix = page.get_pixmap(matrix=fitz.Matrix(300/72, 300/72))
            img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
            add_log(f"    Imagem renderizada: {pix.width}x{pix.height} pixels")
            
            # Aplica OCR
            add_log(f"    Aplicando Tesseract OCR (português + inglês)...")
            page_text = pytesseract.image_to_string(img, lang='por+eng')
            add_log(f"    ✓ Página {page_num + 1}: {len(page_text)} caracteres extraídos")
            ocr_text += page_text + "\n"
        
        pdf_document.close()
        
        ocr_text = ocr_text.strip()
        add_log(f"✅ OCR CONCLUÍDO! Total extraído: {len(ocr_text)} caracteres de {num_pages} páginas", "SUCCESS")
        
        # Aplica deduplicação no texto OCR
        ocr_text = deduplicate_ocr_text(ocr_text, num_pages)
        
        add_log(f"📝 Primeiros 200 chars finais: {ocr_text[:200]}...")
        
        return ocr_text if ocr_text else text
        
    except Exception as e:
        add_log(f"❌ ERRO ao extrair texto do PDF: {str(e)}", "ERROR")
        raise ValueError(f"Erro ao extrair texto do PDF: {str(e)}")

def extract_text_from_docx(file_data):
    """Extrai texto de arquivo Word"""
    try:
        doc = Document(file_data)
        text = ""
        for paragraph in doc.paragraphs:
            text += paragraph.text + "\n"
        return text.strip()
    except Exception as e:
        raise ValueError(f"Erro ao extrair texto do Word: {str(e)}")

def extract_text_from_image(file_data):
    """Extrai texto de imagem usando OCR"""
    try:
        image = Image.open(file_data)
        text = pytesseract.image_to_string(image, lang='por+eng')
        return text.strip()
    except Exception as e:
        raise ValueError(f"Erro ao extrair texto da imagem (OCR): {str(e)}")

def process_file_from_url(file_url):
    """Processa arquivo de URL e extrai texto"""
    file_data, file_extension = download_file_from_url(file_url)
    
    if file_extension == '.pdf':
        return extract_text_from_pdf(file_data)
    elif file_extension in ['.docx', '.doc']:
        return extract_text_from_docx(file_data)
    elif file_extension in ['.png', '.jpg', '.jpeg', '.gif', '.bmp', '.tiff']:
        return extract_text_from_image(file_data)
    else:
        raise ValueError(f"Tipo de arquivo não suportado: {file_extension}")

def process_multiple_files_from_urls(file_urls):
    """Processa múltiplos arquivos de URLs e combina os textos extraídos"""
    if not file_urls or not isinstance(file_urls, list):
        raise ValueError("file_urls deve ser uma lista de URLs")
    
    combined_text = ""
    
    for index, file_url in enumerate(file_urls, 1):
        try:
            print(f"Processando arquivo {index}/{len(file_urls)}: {file_url}")
            extracted_text = process_file_from_url(file_url)
            
            # Adiciona identificação do arquivo
            combined_text += f"\n{'='*60}\n"
            combined_text += f"ARQUIVO {index} ({file_url.split('/')[-1]})\n"
            combined_text += f"{'='*60}\n\n"
            combined_text += extracted_text + "\n\n"
            
            print(f"✓ Arquivo {index} processado com sucesso ({len(extracted_text)} caracteres)")
            
        except Exception as e:
            error_msg = f"Erro ao processar arquivo {index} ({file_url}): {str(e)}"
            print(f"✗ {error_msg}")
            combined_text += f"\n{'='*60}\n"
            combined_text += f"ARQUIVO {index} - ERRO\n"
            combined_text += f"{'='*60}\n"
            combined_text += f"Não foi possível processar: {str(e)}\n\n"
    
    return combined_text.strip()

def validate_audio_url(url):
    """Valida URL de áudio para download seguro"""
    if not url:
        return False, "URL não fornecida"
    
    try:
        parsed = urlparse(url)
        
        if parsed.scheme not in ['https', 'http']:
            return False, "Apenas URLs HTTP/HTTPS são permitidas"
        
        hostname = parsed.hostname
        if not hostname:
            return False, "URL inválida"
        
        blocked_hosts = ['localhost', '127.0.0.1', '0.0.0.0', '::1']
        if hostname.lower() in blocked_hosts:
            return False, "URLs localhost não são permitidas"
        
        if hostname.startswith('10.') or hostname.startswith('192.168.') or hostname.startswith('172.'):
            return False, "IPs privados não são permitidos"
        
        # Verifica extensão do arquivo
        path = parsed.path.lower()
        file_extension = None
        for ext in ALLOWED_AUDIO_EXTENSIONS:
            if path.endswith(ext):
                file_extension = ext
                break
        
        if not file_extension:
            return False, f"Formato de áudio não suportado. Formatos aceitos: {', '.join(ALLOWED_AUDIO_EXTENSIONS)}"
        
        return True, "OK"
    except Exception as e:
        return False, f"Erro ao validar URL: {str(e)}"

def transcribe_audio_from_url(url):
    """Baixa áudio de URL e transcreve usando Whisper API"""
    is_valid, message = validate_audio_url(url)
    if not is_valid:
        raise ValueError(f"URL de áudio inválida: {message}")
    
    try:
        print(f"Baixando áudio de: {url}")
        response = http_requests.get(url, timeout=30, stream=True)
        response.raise_for_status()
        
        # Verifica tamanho do arquivo
        content_length = response.headers.get('content-length')
        if content_length and int(content_length) > MAX_AUDIO_SIZE:
            raise ValueError(f"Arquivo de áudio muito grande. Máximo: {MAX_AUDIO_SIZE / (1024*1024)}MB")
        
        # Baixa o áudio
        audio_data = BytesIO()
        downloaded = 0
        
        for chunk in response.iter_content(chunk_size=8192):
            downloaded += len(chunk)
            if downloaded > MAX_AUDIO_SIZE:
                raise ValueError(f"Arquivo de áudio muito grande. Máximo: {MAX_AUDIO_SIZE / (1024*1024)}MB")
            audio_data.write(chunk)
        
        audio_data.seek(0)
        
        # Detecta extensão do arquivo
        path = urlparse(url).path.lower()
        file_extension = '.mp3'  # padrão
        for ext in ALLOWED_AUDIO_EXTENSIONS:
            if path.endswith(ext):
                file_extension = ext
                break
        
        # Define nome do arquivo temporário
        audio_data.name = f"audio{file_extension}"
        
        print(f"Áudio baixado ({downloaded / (1024*1024):.2f}MB), iniciando transcrição com Whisper...")
        
        # Transcreve com Whisper API
        transcript = openai_client.audio.transcriptions.create(
            model="whisper-1",
            file=audio_data
        )
        
        transcribed_text = transcript.text
        print(f"✓ Transcrição concluída ({len(transcribed_text)} caracteres)")
        
        return transcribed_text
        
    except Exception as e:
        raise ValueError(f"Erro ao transcrever áudio: {str(e)}")

def process_multiple_audios_from_urls(audio_urls):
    """Processa múltiplos áudios de URLs e combina as transcrições"""
    if not audio_urls or not isinstance(audio_urls, list):
        raise ValueError("audio_urls deve ser uma lista de URLs")
    
    combined_transcriptions = ""
    
    for index, audio_url in enumerate(audio_urls, 1):
        try:
            print(f"Processando áudio {index}/{len(audio_urls)}: {audio_url}")
            transcribed_text = transcribe_audio_from_url(audio_url)
            
            # Adiciona identificação do áudio
            combined_transcriptions += f"\n{'='*60}\n"
            combined_transcriptions += f"ÁUDIO {index}\n"
            combined_transcriptions += f"{'='*60}\n\n"
            combined_transcriptions += transcribed_text + "\n\n"
            
            print(f"✓ Áudio {index} transcrito com sucesso ({len(transcribed_text)} caracteres)")
            
        except Exception as e:
            error_msg = f"Erro ao processar áudio {index} ({audio_url}): {str(e)}"
            print(f"✗ {error_msg}")
            combined_transcriptions += f"\n{'='*60}\n"
            combined_transcriptions += f"ÁUDIO {index} - ERRO\n"
            combined_transcriptions += f"{'='*60}\n"
            combined_transcriptions += f"Não foi possível transcrever: {str(e)}\n\n"
    
    return combined_transcriptions.strip()

def process_queue():
    """Worker bloqueante que processa requisições da fila - NÃO faz polling"""
    global worker_stats
    
    worker_stats['worker_started_at'] = datetime.now().isoformat()
    print("[WORKER] Iniciado - aguardando requisições na fila (bloqueante, sem polling)")
    
    while True:
        request_id = None
        got_item = False
        
        try:
            # BLOQUEIA aqui até receber um item na fila - NÃO consome CPU
            request_id = safe_dequeue()
            got_item = True
            
            worker_stats['currently_processing'] = True
            print(f"[WORKER] Requisição {request_id} recebida da fila, iniciando processamento")
            
            conn = get_db_connection()
            cur = conn.cursor()
            
            # Busca e marca como processing
            cur.execute("""
                UPDATE requests 
                SET status = 'processing', 
                    processing_started_at = %s,
                    updated_at = %s
                WHERE id = %s AND status = 'pending'
                RETURNING *
            """, (datetime.now(), datetime.now(), request_id))
            
            request_data = cur.fetchone()
            conn.commit()
            
            if request_data:
                # Emite evento WebSocket: requisição iniciando processamento
                socketio.emit('request_update', {
                    'request_id': request_data['id'],
                    'status': 'processing',
                    'timestamp': datetime.now().isoformat(),
                    'metadata': request_data.get('metadata')
                })
                
                try:
                    # Processa com OpenAI
                    messages = [{"role": "user", "content": request_data['prompt']}]
                    
                    # Adiciona conteúdo de texto se houver
                    if request_data['text_content']:
                        messages.append({
                            "role": "user", 
                            "content": f"Texto adicional para análise:\n{request_data['text_content']}"
                        })
                    
                    # Adiciona conteúdo de arquivo se houver (texto direto)
                    if request_data['file_content']:
                        messages.append({
                            "role": "user",
                            "content": f"Conteúdo do arquivo:\n{request_data['file_content']}"
                        })
                    
                    # Processa múltiplos arquivos de URLs se fornecidos
                    if request_data.get('file_urls'):
                        try:
                            file_urls = request_data['file_urls']
                            print(f"Processando {len(file_urls)} arquivo(s)...")
                            extracted_text = process_multiple_files_from_urls(file_urls)
                            messages.append({
                                "role": "user",
                                "content": f"Conteúdo extraído dos arquivos:\n\n{extracted_text}"
                            })
                            print(f"Todos os arquivos processados com sucesso")
                        except Exception as file_error:
                            print(f"Erro ao processar arquivos de URLs: {file_error}")
                            raise ValueError(f"Erro ao processar arquivos: {str(file_error)}")
                    
                    # Processa arquivo único de URL se fornecido (retrocompatibilidade)
                    elif request_data.get('file_url'):
                        try:
                            print(f"Baixando e processando arquivo de: {request_data['file_url']}")
                            extracted_text = process_file_from_url(request_data['file_url'])
                            messages.append({
                                "role": "user",
                                "content": f"Conteúdo extraído do arquivo:\n{extracted_text}"
                            })
                            print(f"Arquivo processado com sucesso ({len(extracted_text)} caracteres)")
                        except Exception as file_error:
                            print(f"Erro ao processar arquivo de URL: {file_error}")
                            raise ValueError(f"Erro ao processar arquivo: {str(file_error)}")
                    
                    # Processa múltiplos áudios de URLs se fornecidos
                    if request_data.get('audio_urls'):
                        try:
                            audio_urls = request_data['audio_urls']
                            print(f"Processando {len(audio_urls)} áudio(s)...")
                            combined_transcriptions = process_multiple_audios_from_urls(audio_urls)
                            messages.append({
                                "role": "user",
                                "content": f"Transcrições dos áudios:\n\n{combined_transcriptions}"
                            })
                            print(f"Todos os áudios transcritos com sucesso")
                        except Exception as audio_error:
                            print(f"Erro ao processar áudios de URLs: {audio_error}")
                            raise ValueError(f"Erro ao transcrever áudios: {str(audio_error)}")
                    
                    # Processa áudio único de URL se fornecido (retrocompatibilidade)
                    elif request_data.get('audio_url'):
                        try:
                            print(f"Processando áudio de: {request_data['audio_url']}")
                            transcribed_text = transcribe_audio_from_url(request_data['audio_url'])
                            messages.append({
                                "role": "user",
                                "content": f"Transcrição do áudio:\n{transcribed_text}"
                            })
                            print(f"Áudio transcrito com sucesso ({len(transcribed_text)} caracteres)")
                        except Exception as audio_error:
                            print(f"Erro ao processar áudio: {audio_error}")
                            raise ValueError(f"Erro ao transcrever áudio: {str(audio_error)}")
                    
                    # Chama OpenAI API
                    # the newest OpenAI model is "gpt-5" which was released August 7, 2025.
                    # do not change this unless explicitly requested by the user
                    req_id = request_data['id']
                    add_log(f"[REQ-{req_id}] Enviando para OpenAI GPT-4o...", "INFO")
                    openai_start = datetime.now()
                    
                    response = openai_client.chat.completions.create(
                        model="gpt-4o",
                        messages=messages
                    )
                    
                    openai_duration = (datetime.now() - openai_start).total_seconds()
                    openai_response = response.choices[0].message.content
                    tokens_used = getattr(response.usage, 'total_tokens', 'N/A') if hasattr(response, 'usage') else 'N/A'
                    add_log(f"[REQ-{req_id}] OpenAI respondeu em {openai_duration:.2f}s | Tokens: {tokens_used} | Resposta: {len(openai_response)} chars", "INFO")
                    
                    # Atualiza com sucesso
                    add_log(f"[REQ-{req_id}] Atualizando status no banco para 'completed'...", "INFO")
                    try:
                        cur.execute("""
                            UPDATE requests 
                            SET status = 'completed',
                                openai_response = %s,
                                processing_completed_at = %s,
                                updated_at = %s
                            WHERE id = %s
                        """, (openai_response, datetime.now(), datetime.now(), req_id))
                        conn.commit()
                        add_log(f"[REQ-{req_id}] Status atualizado no banco com sucesso", "INFO")
                    except Exception as db_error:
                        add_log(f"[REQ-{req_id}] ERRO ao atualizar banco: {str(db_error)}", "ERROR")
                        raise db_error
                    
                    # Emite evento WebSocket: requisição completada
                    add_log(f"[REQ-{req_id}] Emitindo evento WebSocket 'request_update'...", "INFO")
                    try:
                        socketio.emit('request_update', {
                            'request_id': req_id,
                            'status': 'completed',
                            'response': openai_response,
                            'timestamp': datetime.now().isoformat(),
                            'metadata': request_data.get('metadata')
                        })
                        add_log(f"[REQ-{req_id}] WebSocket emitido com sucesso", "INFO")
                    except Exception as ws_error:
                        add_log(f"[REQ-{req_id}] ERRO ao emitir WebSocket: {str(ws_error)}", "ERROR")
                    
                    # Envia callback se houver URL
                    if request_data['docklinkapp_callback_url']:
                        add_log(f"[REQ-{req_id}] Iniciando envio de callback para: {request_data['docklinkapp_callback_url']}", "INFO")
                        send_callback(req_id, request_data['docklinkapp_callback_url'], openai_response)
                    else:
                        add_log(f"[REQ-{req_id}] Nenhum callback_url definido, finalizando", "INFO")
                    
                    # Atualiza estatísticas apenas em sucesso
                    worker_stats['requests_processed'] += 1
                    worker_stats['last_processed_at'] = datetime.now().isoformat()
                    
                except Exception as e:
                    import traceback
                    error_traceback = traceback.format_exc()
                    req_id_err = request_data.get('id', 'UNKNOWN')
                    add_log(f"[REQ-{req_id_err}] ERRO NO PROCESSAMENTO: {type(e).__name__}: {str(e)}", "ERROR")
                    add_log(f"[REQ-{req_id_err}] TRACEBACK COMPLETO:\n{error_traceback}", "ERROR")
                    
                    # Atualiza com erro
                    cur.execute("""
                        UPDATE requests 
                        SET status = 'error',
                            error_message = %s,
                            processing_completed_at = %s,
                            updated_at = %s
                        WHERE id = %s
                    """, (f"{type(e).__name__}: {str(e)}", datetime.now(), datetime.now(), request_data['id']))
                    conn.commit()
                    add_log(f"[REQ-{req_id_err}] Status de erro salvo no banco", "INFO")
                    
                    # Emite evento WebSocket: requisição com erro
                    try:
                        socketio.emit('request_update', {
                            'request_id': request_data['id'],
                            'status': 'error',
                            'error_message': str(e),
                            'timestamp': datetime.now().isoformat(),
                            'metadata': request_data.get('metadata')
                        })
                        add_log(f"[REQ-{req_id_err}] WebSocket de erro emitido", "INFO")
                    except Exception as ws_err:
                        add_log(f"[REQ-{req_id_err}] Falha ao emitir WebSocket de erro: {ws_err}", "ERROR")
            
            else:
                # Requisição não encontrada com status='pending'
                # Pode estar em 'processing' de tentativa anterior - re-enfileira
                cur.execute("SELECT status FROM requests WHERE id = %s", (request_id,))
                row = cur.fetchone()
                if row and row['status'] == 'processing':
                    # Ainda em processing, reseta e re-enfileira imediatamente
                    cur.execute("""
                        UPDATE requests 
                        SET status = 'pending', processing_started_at = NULL, updated_at = %s
                        WHERE id = %s
                    """, (datetime.now(), request_id))
                    conn.commit()
                    print(f"[WORKER] Requisição {request_id} resetada de processing, re-enfileirando")
                    safe_enqueue(request_id)
                else:
                    print(f"[WORKER] Requisição {request_id} não encontrada ou já processada (status: {row['status'] if row else 'inexistente'})")
            
            cur.close()
            conn.close()
            
        except Exception as e:
            print(f"[WORKER] Erro no processamento da requisição {request_id}: {e}")
            # SEMPRE re-enfileira se pegou item da fila (independente de reset de status)
            if request_id is not None:
                # Tenta resetar status para pending no banco (best effort)
                try:
                    retry_conn = get_db_connection()
                    retry_cur = retry_conn.cursor()
                    retry_cur.execute("""
                        UPDATE requests 
                        SET status = 'pending',
                            processing_started_at = NULL,
                            updated_at = %s
                        WHERE id = %s AND status = 'processing'
                    """, (datetime.now(), request_id))
                    retry_conn.commit()
                    retry_cur.close()
                    retry_conn.close()
                    print(f"[WORKER] Status resetado para pending")
                except Exception as reset_err:
                    print(f"[WORKER] Falha ao resetar status (será recuperado na próxima hidratação): {reset_err}")
                
                # Re-enfileira SEMPRE após erro (fora do try de reset)
                print(f"[WORKER] Re-enfileirando {request_id} após erro")
                time.sleep(2)  # Delay antes de retry
                safe_enqueue(request_id)
        finally:
            worker_stats['currently_processing'] = False
            # task_done só se realmente pegou item da fila
            if got_item:
                request_queue.task_done()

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
    
    add_log(f"[REQ-{request_id}] CALLBACK: Iniciando processo de envio", "INFO")
    add_log(f"[REQ-{request_id}] CALLBACK: URL destino: {callback_url}", "INFO")
    add_log(f"[REQ-{request_id}] CALLBACK: Tamanho da resposta: {len(response_text)} chars", "INFO")
    
    conn = get_db_connection()
    cur = conn.cursor()
    
    try:
        # Valida URL para prevenir SSRF
        if not validate_callback_url(callback_url):
            error_msg = "URL de callback inválida ou insegura (apenas HTTPS para domínios públicos)"
            add_log(f"[REQ-{request_id}] CALLBACK ERRO: {error_msg}", "ERROR")
            cur.execute("""
                UPDATE requests 
                SET callback_error_message = %s,
                    callback_attempts = callback_attempts + 1,
                    last_callback_attempt = %s,
                    updated_at = %s
                WHERE id = %s
            """, (error_msg, datetime.now(), datetime.now(), request_id))
            conn.commit()
            return
        
        # Busca metadata do banco
        cur.execute("SELECT metadata FROM requests WHERE id = %s", (request_id,))
        row = cur.fetchone()
        metadata = row['metadata'] if row else None
        
        payload = {
            "request_id": request_id,
            "response": response_text,
            "status": "completed",
            "timestamp": datetime.now().isoformat()
        }
        
        # Adiciona metadata se existir
        if metadata:
            payload["metadata"] = metadata
            add_log(f"[REQ-{request_id}] CALLBACK: Metadata incluída: medicoId={metadata.get('medicoId', 'N/A')}", "INFO")
        
        add_log(f"[REQ-{request_id}] CALLBACK: Enviando POST com timeout=10s...", "INFO")
        callback_start = datetime.now()
        
        http_response = http_requests.post(
            callback_url,
            json=payload,
            timeout=10
        )
        
        callback_duration = (datetime.now() - callback_start).total_seconds()
        add_log(f"[REQ-{request_id}] CALLBACK: Resposta recebida em {callback_duration:.2f}s | Status: {http_response.status_code}", "INFO")
        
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
            add_log(f"[REQ-{request_id}] CALLBACK SUCESSO: Entregue com sucesso (HTTP {http_response.status_code})", "INFO")
            response_body = http_response.text[:200] if http_response.text else "(vazio)"
            add_log(f"[REQ-{request_id}] CALLBACK: Resposta do servidor: {response_body}", "INFO")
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
            add_log(f"[REQ-{request_id}] CALLBACK FALHOU: {error_msg}", "ERROR")
        
        conn.commit()
        add_log(f"[REQ-{request_id}] CALLBACK: Banco atualizado, processo finalizado", "INFO")
        
    except http_requests.exceptions.Timeout as e:
        error_msg = f"TIMEOUT após 10s: {str(e)}"
        add_log(f"[REQ-{request_id}] CALLBACK ERRO: {error_msg}", "ERROR")
        cur.execute("""
            UPDATE requests 
            SET callback_error_message = %s,
                callback_attempts = callback_attempts + 1,
                last_callback_attempt = %s,
                updated_at = %s
            WHERE id = %s
        """, (error_msg, datetime.now(), datetime.now(), request_id))
        conn.commit()
        
    except http_requests.exceptions.ConnectionError as e:
        error_msg = f"ERRO DE CONEXÃO: {str(e)[:300]}"
        add_log(f"[REQ-{request_id}] CALLBACK ERRO: {error_msg}", "ERROR")
        cur.execute("""
            UPDATE requests 
            SET callback_error_message = %s,
                callback_attempts = callback_attempts + 1,
                last_callback_attempt = %s,
                updated_at = %s
            WHERE id = %s
        """, (error_msg, datetime.now(), datetime.now(), request_id))
        conn.commit()
        
    except Exception as e:
        # Erro na tentativa de callback - armazena erro
        error_msg = f"ERRO INESPERADO: {type(e).__name__}: {str(e)[:300]}"
        add_log(f"[REQ-{request_id}] CALLBACK ERRO: {error_msg}", "ERROR")
        cur.execute("""
            UPDATE requests 
            SET callback_error_message = %s,
                callback_attempts = callback_attempts + 1,
                last_callback_attempt = %s,
                updated_at = %s
            WHERE id = %s
        """, (error_msg, datetime.now(), datetime.now(), request_id))
        conn.commit()
    
    finally:
        cur.close()
        conn.close()

# Hidrata a fila com requisições pendentes do banco (durabilidade no restart)
hydrate_queue()

# Inicia worker bloqueante (não faz polling, apenas acorda quando há trabalho)
processing_thread = threading.Thread(target=process_queue, daemon=True)
processing_thread.start()

# Loop autônomo de recuperação (5 min) garante que nenhum job fique travado
# Impacto: ~288 wakes/dia vs ~43200/dia do polling antigo = 99.3% de redução
recovery_thread = threading.Thread(target=recovery_loop, daemon=True)
recovery_thread.start()



# Middleware para registrar métricas de todas as requisições
@app.before_request
def before_request_metrics():
    """Registra início da requisição para medir tempo"""
    request.start_time = time.time()

@app.after_request
def after_request_metrics(response):
    """Registra métricas após cada requisição"""
    try:
        # Ignora endpoints de métricas e estáticos para não criar loop
        if request.path.startswith('/static') or request.path == '/api/metrics':
            return response
        
        response_time_ms = int((time.time() - getattr(request, 'start_time', time.time())) * 1000)
        ip_address = request.headers.get('X-Forwarded-For', request.remote_addr)
        if ip_address and ',' in ip_address:
            ip_address = ip_address.split(',')[0].strip()
        
        user_agent = request.headers.get('User-Agent', 'Unknown')[:500]
        request_size = request.content_length or 0
        
        # Log assíncrono para não atrasar resposta
        threading.Thread(target=log_request_metric, args=(
            request.path, 
            request.method, 
            ip_address, 
            user_agent, 
            response.status_code, 
            response_time_ms,
            request_size,
            {'referrer': request.headers.get('Referer', '')}
        ), daemon=True).start()
        
    except Exception as e:
        print(f"[METRICS] Erro no middleware: {e}")
    
    return response

@app.route('/')
def dashboard():
    """Dashboard principal"""
    return render_template('dashboard.html')

@app.route('/api/receive', methods=['POST'])
def receive_request():
    """Endpoint para receber requisições do Docklinkapp"""
    try:
        # Lazy recovery: recupera jobs travados quando nova requisição chega
        # Isso evita polling contínuo mas garante recuperação
        threading.Thread(target=recover_stuck_jobs, daemon=True).start()
        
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
        
        # Valida file_urls (múltiplos arquivos) se fornecido
        file_urls = data.get('file_urls')
        if file_urls:
            if not isinstance(file_urls, list):
                return jsonify({
                    'error': 'file_urls deve ser uma lista de URLs'
                }), 400
            
            for idx, url in enumerate(file_urls):
                is_valid, message = validate_file_url(url)
                if not is_valid:
                    return jsonify({
                        'error': f'URL de arquivo {idx + 1} inválida',
                        'details': message
                    }), 400
        
        # Valida file_url (arquivo único) se fornecida (retrocompatibilidade)
        file_url = data.get('file_url')
        if file_url:
            is_valid, message = validate_file_url(file_url)
            if not is_valid:
                return jsonify({
                    'error': 'URL de arquivo inválida',
                    'details': message
                }), 400
        
        # Valida audio_urls (múltiplos áudios) se fornecido
        audio_urls = data.get('audio_urls')
        if audio_urls:
            if not isinstance(audio_urls, list):
                return jsonify({
                    'error': 'audio_urls deve ser uma lista de URLs'
                }), 400
            
            for idx, url in enumerate(audio_urls):
                is_valid, message = validate_audio_url(url)
                if not is_valid:
                    return jsonify({
                        'error': f'URL de áudio {idx + 1} inválida',
                        'details': message
                    }), 400
        
        # Valida audio_url (áudio único) se fornecido (retrocompatibilidade)
        audio_url = data.get('audio_url')
        if audio_url:
            is_valid, message = validate_audio_url(audio_url)
            if not is_valid:
                return jsonify({
                    'error': 'URL de áudio inválida',
                    'details': message
                }), 400
        
        # Salva no banco de dados
        conn = get_db_connection()
        cur = conn.cursor()
        
        # Extrai metadata se fornecido
        metadata = data.get('metadata')
        
        cur.execute("""
            INSERT INTO requests 
            (prompt, text_content, file_content, file_url, file_urls, audio_url, audio_urls, docklinkapp_callback_url, metadata)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id
        """, (
            data.get('prompt'),
            data.get('text_content'),
            data.get('file_content'),
            file_url,
            json.dumps(file_urls) if file_urls else None,
            audio_url,
            json.dumps(audio_urls) if audio_urls else None,
            callback_url,
            json.dumps(metadata) if metadata else None
        ))
        
        request_id = cur.fetchone()['id']
        conn.commit()
        cur.close()
        conn.close()
        
        # Enfileira para processamento - acorda o worker bloqueante
        safe_enqueue(request_id)
        print(f"[API] Requisição {request_id} enfileirada para processamento")
        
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

@app.route('/api/logs', methods=['GET'])
def get_logs():
    """Retorna os logs de processamento para debugging"""
    try:
        limit = request.args.get('limit', 100, type=int)
        limit = min(limit, MAX_LOGS)  # Não permite mais que MAX_LOGS
        
        # Retorna os últimos N logs
        recent_logs = processing_logs[-limit:] if processing_logs else []
        
        return jsonify({
            'logs': recent_logs,
            'total': len(processing_logs),
            'showing': len(recent_logs)
        }), 200
        
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/metrics', methods=['GET'])
def get_metrics():
    """
    Retorna métricas detalhadas de consumo e uso do sistema
    
    Parâmetros:
    - hours: Número de horas para análise (default: 24)
    
    URL: /api/metrics?hours=24
    """
    try:
        hours = request.args.get('hours', 24, type=int)
        hours = min(hours, 720)  # Máximo 30 dias
        
        conn = get_db_connection()
        cur = conn.cursor()
        
        # 1. Requisições por endpoint (últimas N horas)
        cur.execute("""
            SELECT 
                endpoint,
                method,
                COUNT(*) as total_requests,
                AVG(response_time_ms)::int as avg_response_time_ms,
                SUM(response_time_ms) as total_time_ms
            FROM request_metrics 
            WHERE timestamp > NOW() - INTERVAL '%s hours'
            GROUP BY endpoint, method
            ORDER BY total_requests DESC
            LIMIT 50
        """, (hours,))
        requests_by_endpoint = [dict(row) for row in cur.fetchall()]
        
        # 2. IPs que mais acessam
        cur.execute("""
            SELECT 
                ip_address,
                COUNT(*) as total_requests,
                COUNT(DISTINCT endpoint) as unique_endpoints,
                MAX(timestamp) as last_access
            FROM request_metrics 
            WHERE timestamp > NOW() - INTERVAL '%s hours'
            GROUP BY ip_address
            ORDER BY total_requests DESC
            LIMIT 20
        """, (hours,))
        top_ips = [dict(row) for row in cur.fetchall()]
        
        # 3. User-agents (identifica bots)
        cur.execute("""
            SELECT 
                LEFT(user_agent, 100) as user_agent,
                COUNT(*) as total_requests
            FROM request_metrics 
            WHERE timestamp > NOW() - INTERVAL '%s hours'
            GROUP BY LEFT(user_agent, 100)
            ORDER BY total_requests DESC
            LIMIT 15
        """, (hours,))
        user_agents = [dict(row) for row in cur.fetchall()]
        
        # 4. Requisições por hora
        cur.execute("""
            SELECT 
                date_trunc('hour', timestamp) as hour,
                COUNT(*) as requests
            FROM request_metrics 
            WHERE timestamp > NOW() - INTERVAL '%s hours'
            GROUP BY date_trunc('hour', timestamp)
            ORDER BY hour DESC
            LIMIT 48
        """, (hours,))
        requests_by_hour = [{'hour': row['hour'].isoformat() if row['hour'] else None, 'requests': row['requests']} for row in cur.fetchall()]
        
        # 5. Estatísticas de processamento
        cur.execute("""
            SELECT 
                stage,
                COUNT(*) as total,
                AVG(duration_ms)::int as avg_duration_ms,
                MAX(duration_ms) as max_duration_ms,
                SUM(duration_ms) as total_time_ms
            FROM processing_metrics 
            WHERE timestamp > NOW() - INTERVAL '%s hours'
            GROUP BY stage
            ORDER BY total_time_ms DESC
        """, (hours,))
        processing_stats = [dict(row) for row in cur.fetchall()]
        
        # 6. Estatísticas do worker (fila bloqueante - substituiu polling)
        worker_info = {
            'queue_size': request_queue.qsize(),
            'requests_processed': worker_stats['requests_processed'],
            'last_processed_at': worker_stats['last_processed_at'],
            'worker_started_at': worker_stats['worker_started_at'],
            'currently_processing': worker_stats['currently_processing'],
            'architecture': 'blocking_queue'  # Indica que NÃO usa polling
        }
        
        # 7. Totais gerais
        cur.execute("""
            SELECT 
                COUNT(*) as total_requests,
                SUM(response_time_ms) as total_response_time_ms,
                AVG(response_time_ms)::int as avg_response_time_ms
            FROM request_metrics 
            WHERE timestamp > NOW() - INTERVAL '%s hours'
        """, (hours,))
        totals = dict(cur.fetchone() or {})
        
        # 8. Requisições suspeitas (muitas de um mesmo IP)
        cur.execute("""
            SELECT 
                ip_address,
                user_agent,
                COUNT(*) as requests,
                MIN(timestamp) as first_access,
                MAX(timestamp) as last_access
            FROM request_metrics 
            WHERE timestamp > NOW() - INTERVAL '%s hours'
            GROUP BY ip_address, user_agent
            HAVING COUNT(*) > 100
            ORDER BY requests DESC
            LIMIT 10
        """, (hours,))
        suspicious = [dict(row) for row in cur.fetchall()]
        
        cur.close()
        conn.close()
        
        return jsonify({
            'period_hours': hours,
            'generated_at': datetime.now().isoformat(),
            'summary': {
                'total_requests': totals.get('total_requests', 0),
                'total_response_time_ms': totals.get('total_response_time_ms', 0),
                'avg_response_time_ms': totals.get('avg_response_time_ms', 0)
            },
            'requests_by_endpoint': requests_by_endpoint,
            'top_ips': top_ips,
            'user_agents': user_agents,
            'requests_by_hour': requests_by_hour,
            'processing_stats': processing_stats,
            'worker_stats': worker_info,
            'suspicious_activity': suspicious
        }), 200
        
    except Exception as e:
        import traceback
        return jsonify({'error': str(e), 'traceback': traceback.format_exc()}), 500

# ============================================================================
# API EXTERNA V1 - ENDPOINTS PARA TERCEIROS
# ============================================================================

@app.route('/api/v1/summary', methods=['POST'])
@require_api_key
def api_v1_summary():
    """
    Endpoint para API externa processar resumos com IA
    
    Estrutura de requisição esperada:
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
        "textos": ["texto1", "texto2", "..."],
        "prompt": "Resuma este histórico médico"
    }
    
    Retorna:
    {
        "usuario": {...},
        "paciente": {...},
        "texto_resumido": "Resumo gerado pela IA...",
        "request_id": 123,
        "processado_em": "2025-11-06T..."
    }
    """
    start_time = datetime.now()
    api_key_data = request.api_key_data
    
    try:
        # Validação do corpo da requisição
        data = request.get_json()
        
        if not data:
            error_msg = "Corpo da requisição vazio"
            log_api_request(api_key_data['id'], '/api/v1/summary', 'POST', 
                          None, {"error": error_msg}, 400,
                          int((datetime.now() - start_time).total_seconds() * 1000),
                          error_msg)
            return jsonify({'error': error_msg}), 400
        
        # Validação de campos obrigatórios
        required_fields = ['usuario', 'paciente', 'textos', 'prompt']
        missing_fields = [field for field in required_fields if field not in data]
        
        if missing_fields:
            error_msg = f"Campos obrigatórios faltando: {', '.join(missing_fields)}"
            log_api_request(api_key_data['id'], '/api/v1/summary', 'POST',
                          data, {"error": error_msg}, 400,
                          int((datetime.now() - start_time).total_seconds() * 1000),
                          error_msg)
            return jsonify({'error': error_msg}), 400
        
        # Validação da estrutura do usuário
        usuario = data.get('usuario', {})
        if not isinstance(usuario, dict) or not usuario.get('id') or not usuario.get('nome'):
            error_msg = "Estrutura de 'usuario' inválida. Deve conter 'id' e 'nome'"
            log_api_request(api_key_data['id'], '/api/v1/summary', 'POST',
                          data, {"error": error_msg}, 400,
                          int((datetime.now() - start_time).total_seconds() * 1000),
                          error_msg)
            return jsonify({'error': error_msg}), 400
        
        # Validação da estrutura do paciente
        paciente = data.get('paciente', {})
        if not isinstance(paciente, dict) or not paciente.get('id') or not paciente.get('nome'):
            error_msg = "Estrutura de 'paciente' inválida. Deve conter 'id', 'nome' e opcionalmente 'cpf'"
            log_api_request(api_key_data['id'], '/api/v1/summary', 'POST',
                          data, {"error": error_msg}, 400,
                          int((datetime.now() - start_time).total_seconds() * 1000),
                          error_msg)
            return jsonify({'error': error_msg}), 400
        
        # Validação dos textos
        textos = data.get('textos', [])
        if not isinstance(textos, list) or len(textos) == 0:
            error_msg = "Campo 'textos' deve ser uma lista não vazia de strings"
            log_api_request(api_key_data['id'], '/api/v1/summary', 'POST',
                          data, {"error": error_msg}, 400,
                          int((datetime.now() - start_time).total_seconds() * 1000),
                          error_msg)
            return jsonify({'error': error_msg}), 400
        
        # Validação do prompt
        prompt = data.get('prompt', '').strip()
        if not prompt:
            error_msg = "Campo 'prompt' não pode estar vazio"
            log_api_request(api_key_data['id'], '/api/v1/summary', 'POST',
                          data, {"error": error_msg}, 400,
                          int((datetime.now() - start_time).total_seconds() * 1000),
                          error_msg)
            return jsonify({'error': error_msg}), 400
        
        # Combina todos os textos em um único conteúdo
        combined_text = "\n\n".join([f"--- Texto {i+1} ---\n{text}" for i, text in enumerate(textos)])
        
        # Cria metadata para rastreabilidade
        metadata = {
            'api_version': 'v1',
            'api_key_id': api_key_data['id'],
            'api_key_name': api_key_data['name'],
            'usuario': usuario,
            'paciente': paciente,
            'source': 'external_api'
        }
        
        # Adiciona registro na tabela de requisições
        conn = get_db_connection()
        cur = conn.cursor()
        
        cur.execute("""
            INSERT INTO requests 
            (prompt, text_content, metadata, status, created_at, updated_at)
            VALUES (%s, %s, %s, 'processing', NOW(), NOW())
            RETURNING id
        """, (
            prompt,
            combined_text,
            json.dumps(metadata)
        ))
        
        request_id = cur.fetchone()['id']
        conn.commit()
        
        # Log de início de processamento
        add_log(f"API V1 - Iniciando processamento da requisição {request_id} para API Key {api_key_data['name']}", "INFO")
        
        # Processa com OpenAI (síncrono para API externa)
        try:
            cur.execute("""
                UPDATE requests 
                SET processing_started_at = NOW()
                WHERE id = %s
            """, (request_id,))
            conn.commit()
            
            # Chama OpenAI
            completion = openai_client.chat.completions.create(
                model="gpt-4o",
                messages=[
                    {"role": "system", "content": "Você é um assistente médico especializado em análise e resumo de documentos médicos. Seja preciso, objetivo e mantenha informações clinicamente relevantes."},
                    {"role": "user", "content": f"{prompt}\n\nTextos para análise:\n{combined_text}"}
                ],
                temperature=0.7,
                max_tokens=4000
            )
            
            resposta = completion.choices[0].message.content
            
            # Atualiza requisição com resposta
            cur.execute("""
                UPDATE requests 
                SET openai_response = %s,
                    status = 'completed',
                    processing_completed_at = NOW(),
                    updated_at = NOW()
                WHERE id = %s
            """, (resposta, request_id))
            conn.commit()
            
            # Prepara resposta
            response_data = {
                'usuario': usuario,
                'paciente': paciente,
                'texto_resumido': resposta,
                'request_id': request_id,
                'processado_em': datetime.now().isoformat()
            }
            
            # Log de sucesso
            processing_time_ms = int((datetime.now() - start_time).total_seconds() * 1000)
            add_log(f"API V1 - Requisição {request_id} processada com sucesso em {processing_time_ms}ms", "INFO")
            
            # Registra na auditoria
            log_api_request(api_key_data['id'], '/api/v1/summary', 'POST',
                          data, response_data, 200,
                          processing_time_ms,
                          None, request_id)
            
            cur.close()
            conn.close()
            
            return jsonify(response_data), 200
            
        except Exception as e:
            error_msg = f"Erro ao processar com OpenAI: {str(e)}"
            add_log(f"API V1 - Erro na requisição {request_id}: {error_msg}", "ERROR")
            
            # Atualiza status de erro
            cur.execute("""
                UPDATE requests 
                SET status = 'error',
                    error_message = %s,
                    updated_at = NOW()
                WHERE id = %s
            """, (error_msg, request_id))
            conn.commit()
            
            cur.close()
            conn.close()
            
            # Registra erro na auditoria
            processing_time_ms = int((datetime.now() - start_time).total_seconds() * 1000)
            log_api_request(api_key_data['id'], '/api/v1/summary', 'POST',
                          data, {"error": error_msg}, 500,
                          processing_time_ms,
                          error_msg, request_id)
            
            return jsonify({'error': 'Erro ao processar resumo. Tente novamente mais tarde.'}), 500
            
    except Exception as e:
        error_msg = f"Erro inesperado: {str(e)}"
        add_log(f"API V1 - Erro crítico: {error_msg}", "ERROR")
        
        # Registra erro na auditoria
        processing_time_ms = int((datetime.now() - start_time).total_seconds() * 1000)
        log_api_request(api_key_data['id'], '/api/v1/summary', 'POST',
                      request.get_json(), {"error": error_msg}, 500,
                      processing_time_ms,
                      error_msg)
        
        return jsonify({'error': 'Erro interno do servidor'}), 500

@app.route('/api/v1/status/<int:request_id>', methods=['GET'])
@require_api_key
def api_v1_status(request_id):
    """Consulta status de uma requisição específica da API V1"""
    api_key_data = request.api_key_data
    
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        
        # Verifica se a requisição pertence a esta API Key
        cur.execute("""
            SELECT * FROM requests 
            WHERE id = %s 
            AND metadata->>'api_key_id' = %s::text
        """, (request_id, api_key_data['id']))
        
        request_data = cur.fetchone()
        
        cur.close()
        conn.close()
        
        if not request_data:
            return jsonify({'error': 'Requisição não encontrada ou não autorizada'}), 404
        
        # Retorna dados resumidos
        return jsonify({
            'request_id': request_data['id'],
            'status': request_data['status'],
            'created_at': request_data['created_at'].isoformat() if request_data['created_at'] else None,
            'completed_at': request_data['processing_completed_at'].isoformat() if request_data['processing_completed_at'] else None,
            'error': request_data['error_message']
        }), 200
        
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/v1/transcribe', methods=['POST'])
@require_api_key
def api_v1_transcribe():
    """
    Endpoint para transcrição de áudio via API externa
    
    Recebe URLs de áudio e retorna a transcrição usando Whisper API.
    Não faz resumo/análise com GPT - apenas transcrição.
    
    Payload esperado:
    {
        "audio_urls": ["https://exemplo.com/audio1.mp3", "https://exemplo.com/audio2.wav"]
    }
    
    Resposta:
    {
        "success": true,
        "transcriptions": [
            {"url": "...", "text": "texto transcrito..."},
            ...
        ],
        "total_files": 2
    }
    """
    api_key_data = request.api_key_data
    start_time = datetime.now()
    
    add_log(f"API V1 Transcribe - Requisição recebida de API Key: {api_key_data['name']}", "INFO")
    
    try:
        data = request.get_json()
        
        if not data:
            error_msg = "Corpo da requisição vazio ou JSON inválido"
            log_api_request(api_key_data['id'], '/api/v1/transcribe', 'POST', 
                          None, {"error": error_msg}, 400,
                          int((datetime.now() - start_time).total_seconds() * 1000),
                          error_msg)
            return jsonify({'success': False, 'error': error_msg}), 400
        
        audio_urls = data.get('audio_urls', [])
        
        if not audio_urls:
            error_msg = "Campo 'audio_urls' é obrigatório e deve conter pelo menos uma URL"
            log_api_request(api_key_data['id'], '/api/v1/transcribe', 'POST',
                          data, {"error": error_msg}, 400,
                          int((datetime.now() - start_time).total_seconds() * 1000),
                          error_msg)
            return jsonify({'success': False, 'error': error_msg}), 400
        
        if not isinstance(audio_urls, list):
            error_msg = "Campo 'audio_urls' deve ser uma lista de URLs"
            log_api_request(api_key_data['id'], '/api/v1/transcribe', 'POST',
                          data, {"error": error_msg}, 400,
                          int((datetime.now() - start_time).total_seconds() * 1000),
                          error_msg)
            return jsonify({'success': False, 'error': error_msg}), 400
        
        if len(audio_urls) > 10:
            error_msg = "Máximo de 10 arquivos de áudio por requisição"
            log_api_request(api_key_data['id'], '/api/v1/transcribe', 'POST',
                          data, {"error": error_msg}, 400,
                          int((datetime.now() - start_time).total_seconds() * 1000),
                          error_msg)
            return jsonify({'success': False, 'error': error_msg}), 400
        
        # Valida todas as URLs antes de processar
        invalid_urls = []
        for url in audio_urls:
            is_valid, message = validate_audio_url(url)
            if not is_valid:
                invalid_urls.append({'url': url, 'error': message})
        
        if invalid_urls:
            error_msg = f"{len(invalid_urls)} URL(s) de áudio inválida(s)"
            log_api_request(api_key_data['id'], '/api/v1/transcribe', 'POST',
                          data, {"error": error_msg, "invalid_urls": invalid_urls}, 400,
                          int((datetime.now() - start_time).total_seconds() * 1000),
                          error_msg)
            return jsonify({
                'success': False, 
                'error': error_msg,
                'invalid_urls': invalid_urls
            }), 400
        
        # Processa cada áudio
        transcriptions = []
        errors = []
        
        for url in audio_urls:
            try:
                add_log(f"API V1 Transcribe - Processando áudio: {url[:100]}...", "INFO")
                
                # Usa a função existente de transcrição
                transcribed_text = transcribe_audio_from_url(url)
                
                transcriptions.append({
                    'url': url,
                    'text': transcribed_text,
                    'success': True
                })
                
                add_log(f"API V1 Transcribe - Áudio transcrito com sucesso: {len(transcribed_text)} caracteres", "INFO")
                
            except Exception as audio_error:
                error_detail = str(audio_error)
                add_log(f"API V1 Transcribe - Erro ao transcrever áudio {url}: {error_detail}", "ERROR")
                
                transcriptions.append({
                    'url': url,
                    'text': None,
                    'success': False,
                    'error': error_detail
                })
                errors.append({'url': url, 'error': error_detail})
        
        # Monta resposta
        processing_time_ms = int((datetime.now() - start_time).total_seconds() * 1000)
        
        response_data = {
            'success': len(errors) == 0,
            'transcriptions': transcriptions,
            'total_files': len(audio_urls),
            'successful': len(audio_urls) - len(errors),
            'failed': len(errors),
            'processing_time_ms': processing_time_ms
        }
        
        if errors:
            response_data['errors'] = errors
        
        # Registra na auditoria
        log_api_request(api_key_data['id'], '/api/v1/transcribe', 'POST',
                      data, response_data, 200 if len(errors) == 0 else 207,
                      processing_time_ms,
                      None if len(errors) == 0 else f"{len(errors)} áudios falharam")
        
        add_log(f"API V1 Transcribe - Concluído em {processing_time_ms}ms: {len(audio_urls) - len(errors)}/{len(audio_urls)} sucesso", "INFO")
        
        # Retorna 207 Multi-Status se houve erros parciais
        status_code = 200 if len(errors) == 0 else 207
        return jsonify(response_data), status_code
        
    except Exception as e:
        error_msg = f"Erro inesperado: {str(e)}"
        add_log(f"API V1 Transcribe - Erro crítico: {error_msg}", "ERROR")
        
        processing_time_ms = int((datetime.now() - start_time).total_seconds() * 1000)
        log_api_request(api_key_data['id'], '/api/v1/transcribe', 'POST',
                      request.get_json(), {"error": error_msg}, 500,
                      processing_time_ms,
                      error_msg)
        
        return jsonify({'success': False, 'error': 'Erro interno do servidor'}), 500


@socketio.on('connect')
def handle_connect():
    """Handler de conexão WebSocket"""
    print(f'Cliente conectado via WebSocket')

@socketio.on('disconnect')
def handle_disconnect():
    """Handler de desconexão WebSocket"""
    print(f'Cliente desconectado do WebSocket')

@socketio.on('subscribe_request')
def handle_subscribe(data):
    """Permite cliente se inscrever para receber atualizações de uma requisição específica"""
    request_id = data.get('request_id')
    print(f'Cliente inscrito para atualizações da requisição {request_id}')

def ensure_api_keys():
    """Garante que as API Keys padrão existam no banco de dados"""
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        
        default_keys = [
            {
                'name': 'DocLink External API',
                'key_hash': 'ca0ac212df1b4eb4eb323480afca6e9e6e8b6c2266e10c034f754fcd25f5438b',
                'key_prefix': 'HWIjox',
                'rate_limit_per_minute': 100,
                'rate_limit_per_day': 10000
            },
            {
                'name': 'Transcription API',
                'key_hash': 'fe6c77a80b1f1a0cc072805614846247eb1a75ffe918cd4efdf8dc1677e2f53d',
                'key_prefix': 'hub_9Ctpvy',
                'rate_limit_per_minute': 50,
                'rate_limit_per_day': 5000
            }
        ]
        
        for key_data in default_keys:
            # Verifica se a key já existe pelo hash
            cur.execute("SELECT id FROM api_keys WHERE key_hash = %s", (key_data['key_hash'],))
            existing = cur.fetchone()
            
            if not existing:
                cur.execute("""
                    INSERT INTO api_keys (name, key_hash, key_prefix, is_active, rate_limit_per_minute, rate_limit_per_day, request_count, daily_request_count, daily_reset_at, created_at)
                    VALUES (%s, %s, %s, TRUE, %s, %s, 0, 0, CURRENT_DATE, NOW())
                """, (key_data['name'], key_data['key_hash'], key_data['key_prefix'], key_data['rate_limit_per_minute'], key_data['rate_limit_per_day']))
                print(f"[INFO] API Key '{key_data['name']}' criada automaticamente")
            else:
                print(f"[INFO] API Key '{key_data['name']}' já existe")
        
        conn.commit()
        cur.close()
        conn.close()
        
    except Exception as e:
        print(f"[ERROR] Erro ao garantir API Keys: {str(e)}")

if __name__ == '__main__':
    ensure_api_keys()
    socketio.run(app, host='0.0.0.0', port=5000, debug=False, allow_unsafe_werkzeug=True)
