#!/usr/bin/env python3
"""
Script para gerar e registrar uma nova API Key no sistema HUB
"""
import os
import sys
import json
import hashlib
import secrets
import psycopg2
from psycopg2.extras import RealDictCursor
from datetime import datetime

# Configuração do banco de dados
DATABASE_URL = os.getenv('DATABASE_URL')

def generate_api_key():
    """Gera uma nova API Key segura"""
    # Gera 32 bytes aleatórios (256 bits de entropia)
    raw_key = secrets.token_urlsafe(32)
    # Prefixo para identificação fácil
    prefix = "hub_" + raw_key[:6]
    # Hash da key para armazenar no banco
    key_hash = hashlib.sha256(raw_key.encode()).hexdigest()
    
    return raw_key, prefix, key_hash

def save_api_key(name, description, rate_limit_per_minute=100, rate_limit_per_day=10000):
    """Salva uma nova API Key no banco de dados"""
    try:
        # Gera a API Key
        raw_key, prefix, key_hash = generate_api_key()
        
        # Conecta ao banco
        conn = psycopg2.connect(DATABASE_URL, cursor_factory=RealDictCursor)
        cur = conn.cursor()
        
        # Insere a API Key
        cur.execute("""
            INSERT INTO api_keys 
            (key_hash, key_prefix, name, description, rate_limit_per_minute, rate_limit_per_day, created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, NOW(), NOW())
            RETURNING id
        """, (
            key_hash,
            prefix,
            name,
            description,
            rate_limit_per_minute,
            rate_limit_per_day
        ))
        
        api_key_id = cur.fetchone()['id']
        conn.commit()
        
        cur.close()
        conn.close()
        
        print(f"\n✅ API Key criada com sucesso!")
        print(f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")
        print(f"Nome: {name}")
        print(f"ID: {api_key_id}")
        print(f"Prefixo: {prefix}")
        print(f"Limites: {rate_limit_per_minute} req/min, {rate_limit_per_day} req/dia")
        print(f"\n🔑 API KEY (GUARDE COM SEGURANÇA - NÃO SERÁ MOSTRADA NOVAMENTE):")
        print(f"   {raw_key}")
        print(f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")
        print(f"\n📝 Como usar:")
        print(f"   curl -X POST https://docklinkai.replit.app/api/v1/summary \\")
        print(f"     -H 'Authorization: Bearer {raw_key}' \\")
        print(f"     -H 'Content-Type: application/json' \\")
        print(f"     -d '{{\"usuario\": {{...}}, \"paciente\": {{...}}, \"textos\": [...], \"prompt\": \"...\"}}'")
        print()
        
        return raw_key
        
    except Exception as e:
        print(f"❌ Erro ao criar API Key: {str(e)}")
        return None

def list_api_keys():
    """Lista todas as API Keys existentes"""
    try:
        conn = psycopg2.connect(DATABASE_URL, cursor_factory=RealDictCursor)
        cur = conn.cursor()
        
        cur.execute("""
            SELECT id, name, description, key_prefix, is_active, 
                   rate_limit_per_minute, rate_limit_per_day,
                   request_count, daily_request_count, last_used_at
            FROM api_keys 
            ORDER BY created_at DESC
        """)
        
        keys = cur.fetchall()
        
        cur.close()
        conn.close()
        
        if not keys:
            print("📭 Nenhuma API Key encontrada no sistema")
            return
        
        print("\n📋 API Keys cadastradas:")
        print("━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")
        
        for key in keys:
            status = "✅ Ativa" if key['is_active'] else "❌ Inativa"
            last_used = key['last_used_at'].strftime('%d/%m/%Y %H:%M') if key['last_used_at'] else "Nunca usada"
            
            print(f"\nID: {key['id']} | Prefixo: {key['key_prefix']} | {status}")
            print(f"Nome: {key['name']}")
            print(f"Descrição: {key['description']}")
            print(f"Limites: {key['rate_limit_per_minute']} req/min, {key['rate_limit_per_day']} req/dia")
            print(f"Uso: {key['request_count']} total, {key['daily_request_count']} hoje")
            print(f"Último uso: {last_used}")
            print("─" * 56)
        
    except Exception as e:
        print(f"❌ Erro ao listar API Keys: {str(e)}")

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("\n🔧 Gerenciador de API Keys - HUB OpenAI")
        print("━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")
        print("\nUso:")
        print("  python generate_api_key.py create <nome> <descrição> [rate_min] [rate_dia]")
        print("  python generate_api_key.py list")
        print("\nExemplos:")
        print("  python generate_api_key.py create 'DocLink Prod' 'API Key para produção do DocLink'")
        print("  python generate_api_key.py create 'Sistema X' 'Integração com Sistema X' 50 5000")
        print("  python generate_api_key.py list")
        sys.exit(1)
    
    command = sys.argv[1].lower()
    
    if command == "create":
        if len(sys.argv) < 4:
            print("❌ Erro: Nome e descrição são obrigatórios")
            print("   Uso: python generate_api_key.py create <nome> <descrição>")
            sys.exit(1)
        
        name = sys.argv[2]
        description = sys.argv[3]
        rate_min = int(sys.argv[4]) if len(sys.argv) > 4 else 100
        rate_dia = int(sys.argv[5]) if len(sys.argv) > 5 else 10000
        
        save_api_key(name, description, rate_min, rate_dia)
        
    elif command == "list":
        list_api_keys()
        
    else:
        print(f"❌ Comando desconhecido: {command}")
        print("   Comandos disponíveis: create, list")