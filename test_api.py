"""
Script de teste para a API do HUB OpenAI
Este script demonstra como o Docklinkapp pode enviar requisições
"""
import requests
import json
import time

# URL base do HUB (ajuste conforme necessário)
BASE_URL = "http://localhost:5000"

def test_send_request():
    """Envia uma requisição de teste para o HUB"""
    
    payload = {
        "prompt": "Analise o seguinte texto e resuma os pontos principais",
        "text_content": "A inteligência artificial está transformando o mundo dos negócios. Empresas estão usando IA para automatizar processos, melhorar a experiência do cliente e tomar decisões mais informadas baseadas em dados.",
        "callback_url": "https://seu-docklinkapp.com/callback"
    }
    
    print("📤 Enviando requisição para o HUB...")
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    
    response = requests.post(f"{BASE_URL}/api/receive", json=payload)
    
    if response.status_code == 201:
        result = response.json()
        print(f"\n✅ Requisição criada com sucesso!")
        print(f"ID da requisição: {result['request_id']}")
        return result['request_id']
    else:
        print(f"\n❌ Erro ao criar requisição: {response.text}")
        return None

def test_file_url_request():
    """Envia uma requisição de teste com arquivo de URL (PDF, Word ou Imagem)"""
    
    payload = {
        "prompt": "Analise o conteúdo deste documento e resuma os principais pontos",
        "file_url": "https://www.w3.org/WAI/ER/tests/xhtml/testfiles/resources/pdf/dummy.pdf",
        "callback_url": "https://seu-docklinkapp.com/callback"
    }
    
    print("📄 Enviando requisição com arquivo de URL para o HUB...")
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    
    response = requests.post(f"{BASE_URL}/api/receive", json=payload)
    
    if response.status_code == 201:
        result = response.json()
        print(f"\n✅ Requisição criada com sucesso!")
        print(f"ID da requisição: {result['request_id']}")
        print("🔄 O HUB irá baixar e processar o arquivo automaticamente...")
        return result['request_id']
    else:
        print(f"\n❌ Erro ao criar requisição: {response.text}")
        return None

def check_status(request_id):
    """Verifica o status de uma requisição"""
    
    print(f"\n🔍 Verificando status da requisição {request_id}...")
    
    response = requests.get(f"{BASE_URL}/api/status/{request_id}")
    
    if response.status_code == 200:
        data = response.json()
        print(f"\nStatus: {data['status']}")
        
        if data.get('openai_response'):
            print(f"\n📝 Resposta OpenAI:")
            print(data['openai_response'])
        
        if data.get('error_message'):
            print(f"\n⚠️ Erro: {data['error_message']}")
        
        return data
    else:
        print(f"❌ Erro ao verificar status: {response.text}")
        return None

def get_stats():
    """Obtém estatísticas do HUB"""
    
    print("\n📊 Estatísticas do HUB:")
    
    response = requests.get(f"{BASE_URL}/api/stats")
    
    if response.status_code == 200:
        stats = response.json()
        print(f"\nTotal de requisições: {stats['total']}")
        print(f"Por status: {json.dumps(stats['by_status'], indent=2)}")
        print(f"Tempo médio de processamento: {stats['avg_processing_time_seconds']}s")
        return stats
    else:
        print(f"❌ Erro ao obter estatísticas: {response.text}")
        return None

if __name__ == "__main__":
    print("🤖 Teste da API do HUB OpenAI\n")
    print("=" * 50)
    print("\nEscolha o tipo de teste:")
    print("1. Requisição com texto simples")
    print("2. Requisição com arquivo de URL (PDF, Word, Imagem)")
    print("3. Ambos os testes")
    
    choice = input("\nDigite sua escolha (1-3) [padrão: 3]: ").strip() or "3"
    
    request_ids = []
    
    if choice in ["1", "3"]:
        print("\n" + "=" * 50)
        request_id = test_send_request()
        if request_id:
            request_ids.append(request_id)
    
    if choice in ["2", "3"]:
        print("\n" + "=" * 50)
        request_id = test_file_url_request()
        if request_id:
            request_ids.append(request_id)
    
    if request_ids:
        # Aguarda alguns segundos para processamento
        print("\n⏳ Aguardando processamento...")
        time.sleep(10)
        
        # Verifica o status de todas as requisições
        for req_id in request_ids:
            print("\n" + "=" * 50)
            check_status(req_id)
        
        # Obtém estatísticas
        print("\n" + "=" * 50)
        get_stats()
    
    print("\n" + "=" * 50)
    print("\n💡 Acesse o dashboard em: http://localhost:5000")
