from __future__ import annotations

import os
from dotenv import load_dotenv
load_dotenv()

import base64
import hashlib
import hmac
import io
import json
import secrets
import smtplib
import requests
from contextlib import contextmanager
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Literal

import psycopg2
import psycopg2.extras
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, EmailStr, Field

# ===========================================================================
# 1. CONFIGURAÇÕES
# ===========================================================================
BASE_DIR = Path(__file__).resolve().parent
MATERIALS_DIR = BASE_DIR / "materials"
DATABASE_URL = os.getenv("DATABASE_URL", "")

# WyzeCash
WYZECASH_API_KEY = os.getenv("WYZECASH_API_KEY", "")
WYZECASH_WEBHOOK_SECRET = os.getenv("WYZECASH_WEBHOOK_SECRET", "")
WYZECASH_API_URL = "https://api.wyzecash.com/v1/payments"

# E-mail (SMTP)
SMTP_HOST = os.getenv("SMTP_HOST", "")
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_USER = os.getenv("SMTP_USER", "")
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
SMTP_FROM = os.getenv("SMTP_FROM", "contato@analus.com.br")
SMTP_TLS = os.getenv("SMTP_TLS", "true").lower() == "true"

HTML_ENTRY = BASE_DIR / "index.html"
MATERIALS_DIR.mkdir(parents=True, exist_ok=True)

COURSES_CATALOG: list[dict[str, Any]] = [
    {
        "slug": "oratoria", "title": "Oratória Estratégica", "aliases": ["oratoria", "oratória", "oratória estratégica"],
        "pdf_filename": "curso-oratoria.pdf",
        "modules": [
            {"titulo": "Módulo 01 — Estrutura de Argumentação e Presença", "resumo": "Domínio de abertura, tese central, pausas intencionais e controle vocal.", "arquivo": "curso-oratoria.pdf"},
        ],
    },
    {
        "slug": "vendas-consultivas", "title": "Vendas Consultivas", "aliases": ["vendas consultivas", "vendas", "consultiva"],
        "pdf_filename": "curso-vendas-consultivas.pdf",
        "modules": [
            {"titulo": "Módulo 01 — Diagnóstico de Cenário e SPIN Aplicado", "resumo": "Mapeamento de dor, impacto financeiro e condução de negociações de valor.", "arquivo": "curso-vendas-consultivas.pdf"},
        ],
    },
    {
        "slug": "ia-aplicada", "title": "IA Aplicada", "aliases": ["ia aplicada", "ia", "inteligencia artificial", "inteligência artificial"],
        "pdf_filename": "curso-ia-aplicada.pdf",
        "modules": [
            {"titulo": "Módulo 01 — Engenharia de Prompts e Fluxos Práticos", "resumo": "Padronização de instruções, análise de dados e automação de rotinas.", "arquivo": "curso-ia-aplicada.pdf"},
        ],
    },
    {
        "slug": "coordenacao-comercial", "title": "Coordenação Comercial de Ativos", "aliases": ["coordenacao comercial", "coordenação comercial", "ativos", "trilateral"],
        "pdf_filename": "curso-coordenacao-comercial.pdf",
        "modules": [
            {"titulo": "Módulo 01 — Governança, Repasses e Fluxo Operacional", "resumo": "Estruturação de operações comerciais, controle documental e conformidade.", "arquivo": "curso-coordenacao-comercial.pdf"},
        ],
    },
]

# ===========================================================================
# 2. BANCO DE DADOS (SUPABASE / POSTGRESQL)
# ===========================================================================
def resolve_course(course_input: str) -> dict[str, Any]:
    normalized = (course_input or "").strip().lower()
    for course in COURSES_CATALOG:
        if normalized == course["slug"] or normalized == course["title"].lower() or any(alias in normalized for alias in course["aliases"]):
            return course
    return COURSES_CATALOG[0]

@contextmanager
def get_db():
    if not DATABASE_URL:
        raise HTTPException(status_code=500, detail="Banco de dados não configurado.")
    conn = psycopg2.connect(DATABASE_URL, connect_timeout=10)
    conn.autocommit = True
    try:
        yield conn
    finally:
        conn.close()

def init_db() -> None:
    if not DATABASE_URL:
        print("ERRO CRÍTICO: DATABASE_URL não configurada.")
        return
    try:
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS orders (
                        id SERIAL PRIMARY KEY, ref TEXT UNIQUE NOT NULL,
                        nome TEXT NOT NULL, email TEXT NOT NULL, whatsapp TEXT, cpf TEXT,
                        curso_slug TEXT NOT NULL, curso_titulo TEXT NOT NULL, pdf_filename TEXT NOT NULL,
                        valor REAL NOT NULL, status TEXT NOT NULL DEFAULT 'PENDING',
                        token TEXT UNIQUE, email_status TEXT NOT NULL DEFAULT 'PENDING', 
                        created_at TEXT NOT NULL, paid_at TEXT
                    );
                """)
        print("Banco de dados inicializado com sucesso.")
    except Exception as e:
        print(f"AVISO: Erro no banco de dados na inicialização: {e}")

# ===========================================================================
# 3. E-MAIL E GERAÇÃO DE PDF
# ===========================================================================
def send_course_pdf_email(recipient_email: str, student_name: str, course_title: str, pdf_path: Path, access_token: str, ref_id: str) -> tuple[str, str, str | None]:
    subject = f"ANALUS — Seu material em PDF: {course_title} ({ref_id})"
    body = f"Olá, {student_name},\n\nSeu pagamento para o curso '{course_title}' foi confirmado.\nSeu token de acesso ao Portal do Aluno: {access_token}\n\nAtenciosamente,\nEquipe ANALUS"
    
    if not pdf_path.exists():
        return ("FAILED", "missing_file", f"PDF não encontrado: {pdf_path}")

    if SMTP_HOST and SMTP_USER and SMTP_PASSWORD:
        try:
            msg = EmailMessage()
            msg["From"] = SMTP_FROM
            msg["To"] = recipient_email
            msg["Subject"] = subject
            msg.set_content(body)
            msg.add_attachment(pdf_path.read_bytes(), maintype="application", subtype="pdf", filename=pdf_path.name)
            with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=20) as server:
                if SMTP_TLS: server.starttls()
                server.login(SMTP_USER, SMTP_PASSWORD)
                server.send_message(msg)
            return ("SENT", "smtp", None)
        except Exception as exc:
            return ("FAILED", "smtp", str(exc))
    return ("QUEUED_LOCAL", "local_outbox", None)

# ===========================================================================
# 4. SCHEMAS (PYDANTIC)
# ===========================================================================
class WyzeCheckoutIn(BaseModel):
    nome: str = Field(..., min_length=2)
    email: EmailStr
    whatsapp: str = Field(..., min_length=8)
    cpf: str | None = None
    curso: str
    valor: float

class PortalAccessIn(BaseModel):
    last_digits: str = Field(..., min_length=4, max_length=4)

# ===========================================================================
# 5. APLICAÇÃO FASTAPI
# ===========================================================================
app = FastAPI(title="ANALUS API", version="4.0.0")

app.add_middleware(
    CORSMiddleware, allow_origins=["*"], allow_credentials=False, allow_methods=["*"], allow_headers=["*"]
)

@app.on_event("startup")
def on_startup() -> None:
    init_db()

@app.get("/", response_class=HTMLResponse)
def serve_home() -> HTMLResponse:
    file_path = BASE_DIR / "index.html"
    if file_path.exists():
        return HTMLResponse(content=file_path.read_text(encoding="utf-8"))
    return HTMLResponse(content="<h1>ANALUS API online</h1>")

@app.post("/api/wyzecash/create")
def create_wyze_payment(payload: WyzeCheckoutIn):
    if not WYZECASH_API_KEY:
        raise HTTPException(status_code=500, detail="Chave do WyzeCash não configurada no servidor.")
    
    headers = {
        "Authorization": f"Bearer {WYZECASH_API_KEY}",
        "Content-Type": "application/json"
    }
    
    # Monta o payload que o WyzeCash espera
    body = {
        "amount": int(payload.valor * 100), # Valor em centavos
        "description": f"ANALUS - {payload.curso}",
        "customer": {
            "name": payload.nome,
            "email": payload.email,
            "phone": payload.whatsapp
        }
    }
    
    try:
        # Faz a chamada para a API do WyzeCash
        response = requests.post(WYZECASH_API_URL, json=body, headers=headers, timeout=15)
        response.raise_for_status()
        data = response.json()
        
        # Salva o pedido no banco como PENDENTE
        course = resolve_course(payload.curso)
        tx_ref = f"ANALUS{secrets.token_hex(4).upper()}"
        now_iso = datetime.now(timezone.utc).isoformat()
        
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """INSERT INTO orders (ref, nome, email, whatsapp, cpf, curso_slug, curso_titulo, pdf_filename, valor, status, created_at) 
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'PENDING', %s)""",
                    (tx_ref, payload.nome, payload.email, payload.whatsapp, payload.cpf, course["slug"], course["title"], course["pdf_filename"], payload.valor, now_iso)
                )
        
        # Retorna os dados do WyzeCash para o frontend
        return {
            "ref": tx_ref,
            "qr_code": data.get("qrCodeImage"), 
            "copy_paste": data.get("copyPaste"),
            "checkout_url": data.get("checkoutUrl")
        }
        
    except requests.exceptions.RequestException as e:
        raise HTTPException(status_code=400, detail=f"Erro no gateway WyzeCash: {str(e)}")

@app.post("/api/wyzecash/webhook")
async def wyzecash_webhook(request: Request):
    payload = await request.body()
    
    # (Opcional) Validação da assinatura do WyzeCash
    # Se eles fornecerem um segredo, você pode validar aqui. Por enquanto, vamos confiar no payload.
    
    try:
        data = json.loads(payload.decode("utf-8"))
    except Exception:
        raise HTTPException(status_code=400, detail="Payload inválido.")

    # O evento de pagamento confirmado no WyzeCash geralmente é "payment.paid"
    if data.get("event") == "payment.paid":
        # Pega a referência que enviamos ao criar o pedido (tx_ref)
        ref = data.get("data", {}).get("metadata", {}).get("ref") or data.get("data", {}).get("reference")
        
        if ref:
            now_iso = datetime.now(timezone.utc).isoformat()
            
            with get_db() as conn:
                with conn.cursor(cursor_factory=psycopg2.extras.DictCursor) as cur:
                    # Busca o pedido no banco
                    cur.execute("SELECT * FROM orders WHERE ref = %s", (ref,))
                    row = cur.fetchone()
                    
                    if row and row["status"] != "PAID":
                        # Gera um token de acesso
                        token = f"ANL-{secrets.token_hex(8).upper()}"
                        pdf_path = MATERIALS_DIR / row["pdf_filename"]
                        
                        # Envia o e-mail
                        email_status, _, _ = send_course_pdf_email(
                            recipient_email=row["email"],
                            student_name=row["nome"],
                            course_title=row["curso_titulo"],
                            pdf_path=pdf_path,
                            access_token=token,
                            ref_id=ref
                        )
                        
                        # Atualiza o status no banco
                        cur.execute(
                            """UPDATE orders SET status = 'PAID', token = %s, email_status = %s, paid_at = %s WHERE ref = %s""",
                            (token, email_status, now_iso, ref)
                        )
                        print(f"Pagamento confirmado para {ref}. E-mail enviado com status: {email_status}")

    return {"status": "success"}

@app.post("/api/portal/access")
def validate_portal_access(payload: PortalAccessIn):
    # Busca no banco se existe um pedido PAGO com esse final de celular
    with get_db() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.DictCursor) as cur:
            # O LIKE '%1234' busca qualquer número que termine com 1234
            cur.execute("SELECT * FROM orders WHERE whatsapp LIKE %s AND status = 'PAID'", (f"%{payload.last_digits}",))
            row = cur.fetchone()
            
    if not row:
        raise HTTPException(status_code=404, detail="Acesso negado. Nenhuma compra ativa encontrada com esses dígitos.")
        
    return {"status": "success", "message": "Acesso liberado", "token": row["token"]}

@app.get("/materials/{filename}")
def download_material(filename: str) -> FileResponse:
    safe_name = Path(filename).name
    if safe_name != filename or not safe_name.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Nome de arquivo inválido.")
    target = (MATERIALS_DIR / safe_name).resolve()
    if not str(target).startswith(str(MATERIALS_DIR.resolve())):
        raise HTTPException(status_code=403, detail="Acesso negado.")
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="PDF do curso não encontrado.")
    return FileResponse(path=target, media_type="application/pdf", filename=safe_name)
