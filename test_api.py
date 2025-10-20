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
    
    # Envia uma requisição
    request_id = test_send_request()
    
    if request_id:
        # Aguarda alguns segundos para processamento
        print("\n⏳ Aguardando processamento...")
        time.sleep(5)
        
        # Verifica o status
        check_status(request_id)
        
        # Obtém estatísticas
        get_stats()
    
    print("\n" + "=" * 50)
    print("\n💡 Acesse o dashboard em: http://localhost:5000")
