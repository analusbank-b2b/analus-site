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
from contextlib import contextmanager
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Literal

import qrcode
import psycopg2
import psycopg2.extras
import stripe
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, EmailStr, Field

# ===========================================================================
# 1. CONFIGURAÇÕES CENTRALIZADAS
# ===========================================================================
BASE_DIR = Path(__file__).resolve().parent
MATERIALS_DIR = BASE_DIR / "materials"
DATABASE_URL = os.getenv("DATABASE_URL", "")
STRIPE_SECRET_KEY = os.getenv("STRIPE_SECRET_KEY", "")
STRIPE_WEBHOOK_SECRET = os.getenv("STRIPE_WEBHOOK_SECRET", "")

HTML_ENTRY = BASE_DIR / "index.html"

GATEWAY_WEBHOOK_SECRET = os.getenv("GATEWAY_WEBHOOK_SECRET", "troque-este-segredo-em-producao")
ALLOW_DEV_SETTLE = os.getenv("ALLOW_DEV_SETTLE", "true").lower() == "true"
PIX_RECEIVER_NAME = os.getenv("PIX_RECEIVER_NAME", "ANALUS EDUCACAO")
PIX_RECEIVER_CITY = os.getenv("PIX_RECEIVER_CITY", "NATAL")
PIX_KEY = os.getenv("PIX_KEY", "financeiro@analus.com.br")

SMTP_HOST = os.getenv("SMTP_HOST", "")
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_USER = os.getenv("SMTP_USER", "")
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
SMTP_FROM = os.getenv("SMTP_FROM", "contato@analus.com.br")
SMTP_TLS = os.getenv("SMTP_TLS", "true").lower() == "true"

if STRIPE_SECRET_KEY:
    stripe.api_key = STRIPE_SECRET_KEY

MATERIALS_DIR.mkdir(parents=True, exist_ok=True)

COURSES_CATALOG: list[dict[str, Any]] = [
    {
        "slug": "oratoria", "title": "Oratória Estratégica", "aliases": ["oratoria", "oratória", "oratória estratégica"],
        "price": 197.00, "pdf_filename": "curso-oratoria.pdf",
        "modules": [
            {"titulo": "Módulo 01 — Estrutura de Argumentação e Presença", "resumo": "Domínio de abertura, tese central, pausas intencionais e controle vocal.", "arquivo": "curso-oratoria.pdf"},
            {"titulo": "Módulo 02 — Apostila Completa em PDF", "resumo": "Roteiros práticos, exercícios de dicção e checklist de apresentação.", "arquivo": "curso-oratoria.pdf"},
        ],
    },
    {
        "slug": "vendas-consultivas", "title": "Vendas Consultivas", "aliases": ["vendas consultivas", "vendas", "consultiva"],
        "price": 297.00, "pdf_filename": "curso-vendas-consultivas.pdf",
        "modules": [
            {"titulo": "Módulo 01 — Diagnóstico de Cenário e SPIN Aplicado", "resumo": "Mapeamento de dor, impacto financeiro e condução de negociações de valor.", "arquivo": "curso-vendas-consultivas.pdf"},
            {"titulo": "Módulo 02 — Playbook e Scripts em PDF", "resumo": "Guia de contorno de objeções, fechamento e acompanhamento comercial.", "arquivo": "curso-vendas-consultivas.pdf"},
        ],
    },
    {
        "slug": "ia-aplicada", "title": "IA Aplicada", "aliases": ["ia aplicada", "ia", "inteligencia artificial", "inteligência artificial"],
        "price": 247.00, "pdf_filename": "curso-ia-aplicada.pdf",
        "modules": [
            {"titulo": "Módulo 01 — Engenharia de Prompts e Fluxos Práticos", "resumo": "Padronização de instruções, análise de dados e automação de rotinas.", "arquivo": "curso-ia-aplicada.pdf"},
            {"titulo": "Módulo 02 — Manual de Prompts e Boas Práticas em PDF", "resumo": "Templates de prompts, revisão crítica de respostas e governança.", "arquivo": "curso-ia-aplicada.pdf"},
        ],
    },
    {
        "slug": "coordenacao-comercial", "title": "Coordenação Comercial de Ativos", "aliases": ["coordenacao comercial", "coordenação comercial", "ativos", "trilateral"],
        "price": 397.00, "pdf_filename": "curso-coordenacao-comercial.pdf",
        "modules": [
            {"titulo": "Módulo 01 — Governança, Repasses e Fluxo Operacional", "resumo": "Estruturação de operações comerciais, controle documental e conformidade.", "arquivo": "curso-coordenacao-comercial.pdf"},
            {"titulo": "Módulo 02 — Guia Operacional em PDF", "resumo": "Modelos de controle, indicadores de performance e rotina de coordenação.", "arquivo": "curso-coordenacao-comercial.pdf"},
        ],
    },
]

# ===========================================================================
# 2. UTILITÁRIOS E BANCO DE DADOS (POSTGRESQL / SUPABASE)
# ===========================================================================
def resolve_course(course_input: str) -> dict[str, Any]:
    normalized = (course_input or "").strip().lower()
    for course in COURSES_CATALOG:
        if normalized == course["slug"] or normalized == course["title"].lower():
            return course
        if any(alias in normalized for alias in course["aliases"]):
            return course
    return COURSES_CATALOG[0]

def ensure_course_pdfs() -> None:
    for course in COURSES_CATALOG:
        pdf_path = MATERIALS_DIR / course["pdf_filename"]
        if not pdf_path.exists():
            print(f"Aviso: PDF {course['pdf_filename']} não encontrado na pasta materials.")

def init_db() -> None:
    if not DATABASE_URL:
        print("ERRO CRÍTICO: DATABASE_URL não configurada.")
        return
    try:
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS contracts (
                        id SERIAL PRIMARY KEY, protocolo TEXT UNIQUE NOT NULL,
                        nome TEXT NOT NULL, email TEXT NOT NULL, whatsapp TEXT, tipo TEXT,
                        nivel TEXT, urgencia TEXT, descricao TEXT, created_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS newsletter (
                        id SERIAL PRIMARY KEY, nome TEXT,
                        email TEXT UNIQUE NOT NULL, created_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS b2b_requests (
                        id SERIAL PRIMARY KEY, protocolo TEXT UNIQUE NOT NULL,
                        campos_json TEXT NOT NULL, created_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS pix_orders (
                        id SERIAL PRIMARY KEY, ref TEXT UNIQUE NOT NULL,
                        nome TEXT NOT NULL, email TEXT NOT NULL, whatsapp TEXT, cpf TEXT,
                        curso_slug TEXT NOT NULL, curso_titulo TEXT NOT NULL, pdf_filename TEXT NOT NULL,
                        valor REAL NOT NULL, emv TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'PENDING',
                        token TEXT UNIQUE, gateway_tx_id TEXT, gateway_confirmed_at TEXT,
                        email_status TEXT NOT NULL DEFAULT 'PENDING', email_sent_at TEXT,
                        created_at TEXT NOT NULL, paid_at TEXT
                    );
                    CREATE TABLE IF NOT EXISTS outbox_emails (
                        id SERIAL PRIMARY KEY, pix_ref TEXT NOT NULL,
                        recipient_email TEXT NOT NULL, subject TEXT NOT NULL, attachment_path TEXT NOT NULL,
                        delivery_mode TEXT NOT NULL, status TEXT NOT NULL, error_detail TEXT, created_at TEXT NOT NULL
                    );
                """)
        print("Banco de dados inicializado com sucesso.")
    except Exception as e:
        print(f"AVISO: Não foi possível conectar ao banco de dados na inicialização: {e}")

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

# ===========================================================================
# 3. E-MAIL
# ===========================================================================
def send_course_pdf_email(recipient_email: str, student_name: str, course_title: str, pdf_path: Path, access_token: str, ref_id: str) -> tuple[str, str, str | None]:
    subject = f"ANALUS — Seu material em PDF: {course_title} ({ref_id})"
    body = f"Olá, {student_name},\n\nSeu pagamento para o curso '{course_title}' foi confirmado.\nSeu token de acesso: {access_token}\n\nEquipe ANALUS"
    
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
# 4. SCHEMAS E APLICAÇÃO FASTAPI
# ===========================================================================
class ContractIn(BaseModel):
    nome: str = Field(..., min_length=2, max_length=160)
    email: EmailStr
    whatsapp: str | None = None
    tipo: str | None = None
    nivel: str | None = None
    urgencia: str | None = None
    descricao: str | None = None

class NewsletterIn(BaseModel):
    nome: str | None = None
    email: EmailStr

class B2BIn(BaseModel):
    campos: list[dict[str, Any]] = Field(default_factory=list)

class PixCreateIn(BaseModel):
    nome: str = Field(..., min_length=2)
    email: EmailStr
    whatsapp: str | None = None
    cpf: str | None = None
    curso: str = Field(..., min_length=2)
    valor: float = Field(..., gt=0)

app = FastAPI(title="ANALUS API", version="1.0.0")

app.add_middleware(
    CORSMiddleware, allow_origins=["*"], allow_credentials=False, allow_methods=["*"], allow_headers=["*"]
)

@app.on_event("startup")
def on_startup() -> None:
    init_db()
    ensure_course_pdfs()

@app.get("/", response_class=HTMLResponse)
def serve_home() -> HTMLResponse:
    for filename in ["index.html", "ANALUS_Site_v7_creme.html"]:
        file_path = BASE_DIR / filename
        if file_path.exists():
            return HTMLResponse(content=file_path.read_text(encoding="utf-8"))
    return HTMLResponse(content="<h1>ANALUS API online</h1>")

@app.get("/api/status")
def api_status():
    return {"status": "online", "empresa": "ANALUS", "versao": "1.0.0"}

# --- ROTAS DA STRIPE (O Novo Fluxo) ---
@app.post("/api/webhooks/stripe")
async def stripe_webhook(request: Request):
    payload = await request.body()
    sig_header = request.headers.get("stripe-signature")
    
    if not STRIPE_WEBHOOK_SECRET:
        raise HTTPException(status_code=500, detail="Webhook secret não configurado.")

    try:
        event = stripe.Webhook.construct_event(
            payload, sig_header, STRIPE_WEBHOOK_SECRET
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

    # Se o pagamento foi concluído com sucesso
    if event['type'] == 'checkout.session.completed':
        session = event['data']['object']
        customer_email = session.get('customer_email')
        session_id = session.get('id')
        
        # Como o Payment Link não envia o "curso" facilmente, o padrão será oratória
        # Se você criar links para cada curso, pode checar o valor (amount_total) e decidir
        course = COURSES_CATALOG[0] 
        pdf_path = MATERIALS_DIR / course["pdf_filename"]
        token = f"ANL-{secrets.token_hex(8).upper()}"
        
        print(f"[STRIPE] Pagamento confirmado para {customer_email}. Enviando PDF...")
        
        # Envia o e-mail
        status, mode, err = send_course_pdf_email(customer_email, "Cliente Stripe", course["title"], pdf_path, token, session_id)
        
        # Salva no banco (opcional, mas recomendado)
        try:
            with get_db() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """INSERT INTO pix_orders (ref, nome, email, curso_slug, curso_titulo, pdf_filename, valor, emv, status, token, email_status, created_at) 
                           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'PAID', %s, %s, %s)""",
                        (session_id, "Cliente Stripe", customer_email, course["slug"], course["title"], course["pdf_filename"], 97.00, "STRIPE", token, status, datetime.now(timezone.utc).isoformat())
                    )
        except Exception as db_err:
            print(f"Erro ao salvar no banco após Stripe: {db_err}")

    return {"status": "success"}

@app.get("/api/portal/{token}")
def get_student_portal(token: str) -> dict[str, Any]:
    with get_db() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.DictCursor) as cur:
            cur.execute("SELECT * FROM pix_orders WHERE token = %s AND status = 'PAID'", (token,))
            row = cur.fetchone()
    if not row: raise HTTPException(status_code=404, detail="Token inválido ou pagamento pendente.")
    course = resolve_course(row["curso_slug"])
    return {"curso_titulo": row["curso_titulo"], "aluno_nome": row["nome"], "modulos": course["modules"]}

@app.get("/api/materials")
def list_materials() -> dict[str, Any]:
    items = []
    for course in COURSES_CATALOG:
        pdf_path = MATERIALS_DIR / course["pdf_filename"]
        items.append({"slug": course["slug"], "title": f"{course['title']} — Material em PDF", "filename": course["pdf_filename"], "available": pdf_path.exists() and pdf_path.is_file()})
    return {"items": items}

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


