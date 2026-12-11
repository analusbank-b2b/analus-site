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

import psycopg2
import psycopg2.extras
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, EmailStr, Field

# SDK Oficial do WyzeCash
from wyzecash import WyzeCash, WyzeCashError, verify_webhook

# ===========================================================================
# 1. CONFIGURAÇÕES
# ===========================================================================
BASE_DIR = Path(__file__).resolve().parent
MATERIALS_DIR = BASE_DIR / "materials"
DATABASE_URL = os.getenv("DATABASE_URL", "")

# WyzeCash
WYZECASH_API_KEY = os.getenv("WYZECASH_API_KEY", "")
WYZECASH_WEBHOOK_SECRET = os.getenv("WYZECASH_WEBHOOK_SECRET", "")

# E-mail (SMTP)
SMTP_HOST = os.getenv("SMTP_HOST", "")
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_USER = os.getenv("SMTP_USER", "")
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
SMTP_FROM = os.getenv("SMTP_FROM", "contato@analus.com.br")
SMTP_TLS = os.getenv("SMTP_TLS", "true").lower() == "true"

HTML_ENTRY = BASE_DIR / "index.html"
MATERIALS_DIR.mkdir(parents=True, exist_ok=True)

# Inicializa o cliente do WyzeCash (usando o SDK oficial)
if WYZECASH_API_KEY:
    wyzecash = WyzeCash(WYZECASH_API_KEY)
else:
    wyzecash = None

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
    {
        "slug": "comunicacao-que-fecha", 
        "title": "Comunicação que Fecha", 
        "aliases": ["comunicacao que fecha", "comunicação que fecha", "comunicacao", "comunicação"],
        "pdf_filename": "curso-comunicacao-que-fecha.pdf",
        "modules": [
            {"titulo": "Módulo 01 — Técnicas de Fechamento", "resumo": "Gatilhos mentais e contorno de objeções.", "arquivo": "curso-comunicacao-que-fecha.pdf"},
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
# 3. E-MAIL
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
app = FastAPI(title="ANALUS API", version="5.0.0")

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
    if not wyzecash:
        raise HTTPException(status_code=500, detail="WyzeCash não configurado no servidor.")
    
    try:
        # 1. Gera a referência ANTES de chamar a API
        tx_ref = f"ANALUS{secrets.token_hex(4).upper()}"

        # 2. Cria a cobrança no WyzeCash
        cobranca = wyzecash.payments.create(
            amount=int(payload.valor * 100), # Valor em centavos
            description=f"ANALUS - {payload.curso}",
            reference=tx_ref, 
            metadata={"ref": tx_ref} 
        )
        
        copia_e_cola = cobranca.get("copyPaste")
        qr_code_base64 = cobranca.get("qrCodeImage")

        if not copia_e_cola:
            raise HTTPException(status_code=500, detail="WyzeCash não retornou o código Pix.")

        # 3. Salva o pedido no banco de dados com status PENDING
        course = resolve_course(payload.curso)
        now_iso = datetime.now(timezone.utc).isoformat()
        
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """INSERT INTO orders (ref, nome, email, whatsapp, cpf, curso_slug, curso_titulo, pdf_filename, valor, status, created_at) 
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'PENDING', %s)""",
                    (tx_ref, payload.nome, payload.email, payload.whatsapp, payload.cpf, course["slug"], course["title"], course["pdf_filename"], payload.valor, now_iso)
                )
        
        # 4. Retorna o Pix para o app.js
        return {
            "ref": tx_ref,
            "qr_code": qr_code_base64, 
            "copy_paste": copia_e_cola
        }
        
    except WyzeCashError as e:
        raise HTTPException(status_code=400, detail=f"Erro no WyzeCash: {e.message}")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Erro interno: {str(e)}")

@app.post("/api/wyzecash/webhook")
async def wyzecash_webhook(request: Request):
    payload = await request.body()
    
    # Validação de segurança do Webhook
    if WYZECASH_WEBHOOK_SECRET:
        try:
            # Verifica o cabeçalho novo (x-wyzecash-signature) ou antigo (x-bukio-signature)
            assinatura = request.headers.get("x-wyzecash-signature") or request.headers.get("x-bukio-signature")
            evento = verify_webhook(payload, assinatura, WYZECASH_WEBHOOK_SECRET)
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Assinatura inválida: {str(e)}")
    else:
        # Fallback para testes (quando o segredo não está configurado)
        try:
            evento = json.loads(payload.decode("utf-8"))
        except Exception:
            raise HTTPException(status_code=400, detail="Payload inválido.")

    # Processa o evento de pagamento aprovado
    if evento.get("event") == "payment.paid":
        ref = evento.get("data", {}).get("metadata", {}).get("ref") or evento.get("data", {}).get("reference")
        
        if ref:
            now_iso = datetime.now(timezone.utc).isoformat()
            
            with get_db() as conn:
                with conn.cursor(cursor_factory=psycopg2.extras.DictCursor) as cur:
                    cur.execute("SELECT * FROM orders WHERE ref = %s", (ref,))
                    row = cur.fetchone()
                    
                    # Se o pedido existe e ainda não foi marcado como PAGO
                    if row and row["status"] != "PAID":
                        token = f"ANL-{secrets.token_hex(8).upper()}"
                        pdf_path = MATERIALS_DIR / row["pdf_filename"]
                        
                        # Tenta enviar o e-mail
                        email_status, _, _ = send_course_pdf_email(
                            recipient_email=row["email"],
                            student_name=row["nome"],
                            course_title=row["curso_titulo"],
                            pdf_path=pdf_path,
                            access_token=token,
                            ref_id=ref
                        )
                        
                        # Atualiza o banco com o status do pagamento e do envio do e-mail
                        cur.execute(
                            """UPDATE orders SET status = 'PAID', token = %s, email_status = %s, paid_at = %s WHERE ref = %s""",
                            (token, email_status, now_iso, ref)
                        )
                        print(f"Pagamento confirmado para {ref}. E-mail enviado com status: {email_status}")

    # Sempre retorna 200 OK para a WyzeCash parar de tentar enviar o evento
    return {"status": "success"}

@app.post("/api/portal/access")
def validate_portal_access(payload: PortalAccessIn):
    with get_db() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.DictCursor) as cur:
            cur.execute("SELECT * FROM orders WHERE whatsapp LIKE %s AND status = 'PAID'", (f"%{payload.last_digits}",))
            row = cur.fetchone()
            
    if not row:
        raise HTTPException(status_code=404, detail="Acesso negado. Nenhuma compra ativa encontrada com esses dígitos.")
        
    return {"status": "success", "message": "Acesso liberado", "token": row["token"]}

# ===========================================================================
# 6. ROTAS DE FORMULÁRIOS (Contratos, Newsletter, B2B)
# ===========================================================================
@app.post("/api/contracts")
async def create_contract(request: Request):
    try:
        payload = await request.json()
        protocolo = f"CTR-{secrets.token_hex(3).upper()}"
        print(f"Nova solicitação de contrato: {protocolo} - {payload}")
        return {"status": "success", "protocolo": protocolo}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/newsletter")
async def subscribe_newsletter(request: Request):
    try:
        payload = await request.json()
        print(f"Novo inscrito na newsletter: {payload.get('email')}")
        return {"status": "success", "message": "Cadastro confirmado. Obrigado!"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/b2b")
async def request_b2b(request: Request):
    try:
        payload = await request.json()
        protocolo = f"B2B-{secrets.token_hex(3).upper()}"
        print(f"Nova demanda B2B: {protocolo} - {payload}")
        return {"status": "success", "protocolo": protocolo}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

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
