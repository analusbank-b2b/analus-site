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
    
    # Adicionado connect_timeout para não travar o Render
    conn = psycopg2.connect(DATABASE_URL, connect_timeout=10)
    conn.autocommit = True
    try:
        yield conn
    finally:
        conn.close()

# ===========================================================================
# 3. PIX, QR CODE E E-MAIL
# ===========================================================================
def _tlv(tag: str, value: str) -> str:
    return f"{tag}{len(value):02d}{value}"

def _crc16_ccitt(payload: str) -> str:
    crc = 0xFFFF
    for byte in payload.encode("utf-8"):
        crc ^= byte << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return f"{crc:04X}"

def generate_pix_emv(amount: float, tx_ref: str) -> str:
    merchant_account = _tlv("00", "br.gov.bcb.pix") + _tlv("01", PIX_KEY[:77])
    additional_data = _tlv("05", tx_ref[:25])
    raw = (
        _tlv("00", "01") + _tlv("26", merchant_account) + _tlv("52", "0000") +
        _tlv("53", "986") + _tlv("54", f"{amount:.2f}") + _tlv("58", "BR") +
        _tlv("59", PIX_RECEIVER_NAME[:25]) + _tlv("60", PIX_RECEIVER_CITY[:15]) +
        _tlv("62", additional_data) + "6304"
    )
    return raw + _crc16_ccitt(raw)

def generate_qr_data_url(emv: str) -> str:
    qr = qrcode.QRCode(version=None, error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=6, border=2)
    qr.add_data(emv)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#16140f", back_color="#ffffff")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/png;base64,{b64}"

def send_course_pdf_email(recipient_email, student_name, course_title, pdf_path, access_token, pix_ref) -> tuple[str, str, str | None]:
    subject = f"ANALUS — Seu material em PDF: {course_title} ({pix_ref})"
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

def settle_pix_order(pix_ref: str, gateway_tx_id: str | None = None) -> dict[str, Any]:
    now_iso = datetime.now(timezone.utc).isoformat()
    resolved_tx_id = gateway_tx_id or f"GW-{secrets.token_hex(6).upper()}"

    with get_db() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.DictCursor) as cur:
            cur.execute("SELECT * FROM pix_orders WHERE ref = %s", (pix_ref,))
            row = cur.fetchone()
            if not row: raise HTTPException(status_code=404, detail="Cobrança Pix não encontrada.")
            
            order = dict(row)
            token = order["token"] or f"ANL-{secrets.token_hex(8).upper()}"
            pdf_path = MATERIALS_DIR / order["pdf_filename"]

            if order["email_status"] != "SENT":
                email_status, delivery_mode, err_detail = send_course_pdf_email(
                    order["email"], order["nome"], order["curso_titulo"], pdf_path, token, pix_ref
                )
                email_sent_at = now_iso if email_status in {"SENT", "QUEUED_LOCAL"} else None
                cur.execute(
                    """INSERT INTO outbox_emails (pix_ref, recipient_email, subject, attachment_path, delivery_mode, status, error_detail, created_at) 
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                    (pix_ref, order["email"], f"ANALUS — {order['curso_titulo']} ({pix_ref})", str(pdf_path), delivery_mode, email_status, err_detail, now_iso),
                )
            else:
                email_status = order["email_status"]
                email_sent_at = order["email_sent_at"]

            cur.execute(
                """UPDATE pix_orders SET status = 'PAID', token = %s, gateway_tx_id = COALESCE(%s, gateway_tx_id), 
                   gateway_confirmed_at = COALESCE(gateway_confirmed_at, %s), email_status = %s, 
                   email_sent_at = COALESCE(email_sent_at, %s), paid_at = COALESCE(paid_at, %s) WHERE ref = %s""",
                (token, resolved_tx_id, now_iso, email_status, email_sent_at, now_iso, pix_ref),
            )
            cur.execute("SELECT * FROM pix_orders WHERE ref = %s", (pix_ref,))
            updated = dict(cur.fetchone())

    return {
        "ref": updated["ref"], "status": updated["status"], "token": updated["token"],
        "gateway_confirmation": {"confirmed": True, "gateway_tx_id": updated["gateway_tx_id"], "confirmed_at": updated["gateway_confirmed_at"]},
        "email_delivery": {"recipient": updated["email"], "attachment": updated["pdf_filename"], "status": updated["email_status"], "sent_at": updated["email_sent_at"]},
    }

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

class GatewayConfirmIn(BaseModel):
    ref: str
    status: Literal["PAID", "CONFIRMED", "APPROVED"] = "PAID"
    gateway_tx_id: str | None = None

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

@app.post("/api/contracts")
def create_contract(payload: ContractIn) -> dict[str, Any]:
    protocolo = f"ANL-CTR-{datetime.now().strftime('%Y%m%d')}-{secrets.token_hex(3).upper()}"
    now_iso = datetime.now(timezone.utc).isoformat()
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO contracts (protocolo, nome, email, whatsapp, tipo, nivel, urgencia, descricao, created_at) 
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (protocolo, payload.nome.strip(), str(payload.email).strip().lower(), (payload.whatsapp or "").strip(), (payload.tipo or "").strip(), (payload.nivel or "").strip(), (payload.urgencia or "").strip(), (payload.descricao or "").strip(), now_iso),
            )
    return {"ok": True, "protocolo": protocolo}

@app.post("/api/newsletter")
def subscribe_newsletter(payload: NewsletterIn) -> dict[str, Any]:
    now_iso = datetime.now(timezone.utc).isoformat()
    email_norm = str(payload.email).strip().lower()
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO newsletter (nome, email, created_at) VALUES (%s, %s, %s) 
                   ON CONFLICT(email) DO UPDATE SET nome = COALESCE(EXCLUDED.nome, newsletter.nome)""",
                ((payload.nome or "").strip(), email_norm, now_iso),
            )
    return {"ok": True, "message": "Cadastro confirmado com sucesso."}

@app.post("/api/b2b")
def create_b2b_request(payload: B2BIn) -> dict[str, Any]:
    protocolo = f"ANL-B2B-{datetime.now().strftime('%Y%m%d')}-{secrets.token_hex(3).upper()}"
    now_iso = datetime.now(timezone.utc).isoformat()
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO b2b_requests (protocolo, campos_json, created_at) VALUES (%s, %s, %s)",
                (protocolo, json.dumps(payload.campos, ensure_ascii=False), now_iso),
            )
    return {"ok": True, "protocolo": protocolo}

@app.post("/api/pix/create")
def create_pix_order(payload: PixCreateIn) -> dict[str, Any]:
    course = resolve_course(payload.curso)
    tx_ref = f"ANALUS{secrets.token_hex(4).upper()}"
    emv = generate_pix_emv(amount=payload.valor, tx_ref=tx_ref)
    qr_data_url = generate_qr_data_url(emv)
    now_iso = datetime.now(timezone.utc).isoformat()

    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO pix_orders (ref, nome, email, whatsapp, cpf, curso_slug, curso_titulo, pdf_filename, valor, emv, status, created_at) 
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'PENDING', %s)""",
                (tx_ref, payload.nome.strip(), str(payload.email).strip().lower(), (payload.whatsapp or "").strip(), (payload.cpf or "").strip(), course["slug"], course["title"], course["pdf_filename"], float(payload.valor), emv, now_iso),
            )
    return {"ref": tx_ref, "emv": emv, "qr_data_url": qr_data_url, "curso": course["title"], "pdf_filename": course["pdf_filename"], "status": "PENDING"}

@app.get("/api/pix/status/{ref}")
def get_pix_status(ref: str) -> dict[str, Any]:
    with get_db() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.DictCursor) as cur:
            cur.execute("SELECT * FROM pix_orders WHERE ref = %s", (ref,))
            row = cur.fetchone()
    if not row: raise HTTPException(status_code=404, detail="Referência Pix não encontrada.")
    return {"ref": row["ref"], "status": row["status"], "token": row["token"] if row["status"] == "PAID" else None, "gateway_confirmed_at": row["gateway_confirmed_at"], "email_status": row["email_status"]}

@app.post("/api/webhooks/pix")
async def gateway_pix_webhook(request: Request, x_gateway_signature: str | None = Header(default=None)) -> dict[str, Any]:
    raw_body = await request.body()
    expected_sig = hmac.new(GATEWAY_WEBHOOK_SECRET.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    if x_gateway_signature:
        provided = x_gateway_signature.replace("sha256=", "").strip()
        if not hmac.compare_digest(provided, expected_sig):
            raise HTTPException(status_code=401, detail="Assinatura inválida.")
    try:
        data = json.loads(raw_body.decode("utf-8"))
    except Exception as exc:
        raise HTTPException(status_code=400, detail="JSON inválido.") from exc
    ref = data.get("ref") or data.get("reference") or data.get("txid")
    status = str(data.get("status", "")).upper()
    gateway_tx_id = data.get("gateway_tx_id") or data.get("endToEndId")
    if not ref: raise HTTPException(status_code=422, detail="Campo 'ref' obrigatório.")
    if status in {"PAID", "CONFIRMED", "APPROVED", "CONCLUIDA"}:
        result = settle_pix_order(pix_ref=str(ref), gateway_tx_id=gateway_tx_id)
        return {"ok": True, **result}
    return {"ok": True, "ref": ref, "status": status or "IGNORED"}

@app.post("/api/gateway/confirm")
def confirm_payment_in_gateway(payload: GatewayConfirmIn) -> dict[str, Any]:
    return settle_pix_order(pix_ref=payload.ref, gateway_tx_id=payload.gateway_tx_id)

@app.api_route("/api/pix/confirm/{ref}", methods=["GET", "POST"])
def dev_confirm_pix(ref: str) -> dict[str, Any]:
    if not ALLOW_DEV_SETTLE: raise HTTPException(status_code=403, detail="Confirmação direta desabilitada.")
    return settle_pix_order(pix_ref=ref)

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
