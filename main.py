"""
ANALUS — RecargaPay (Pix estático) + Confirmação via WhatsApp + Entrega automática.
"""
from __future__ import annotations

import json
import logging
import os
import re
import secrets
import urllib.request
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
load_dotenv()

import psycopg2
import psycopg2.extras
from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse
from pydantic import BaseModel, EmailStr, Field

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("analus")

# ===========================================================================
# 1. CONFIGURAÇÕES
# ===========================================================================
BASE_DIR = Path(__file__).resolve().parent
MATERIALS_DIR = BASE_DIR / "materials"
MATERIALS_DIR.mkdir(parents=True, exist_ok=True)

DATABASE_URL = os.getenv("DATABASE_URL", "")

# WhatsApp — API oficial da Meta
WHATSAPP_TOKEN = os.getenv("WHATSAPP_TOKEN", "")
WHATSAPP_PHONE_NUMBER_ID = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "")
WHATSAPP_VERIFY_TOKEN = os.getenv("WHATSAPP_VERIFY_TOKEN", "")

# Admin (confirmação manual do RecargaPay)
ADMIN_TOKEN = os.getenv("ADMIN_TOKEN", "")

# URL pública do site (para montar o link protegido do PDF)
SITE_URL = os.getenv("SITE_URL", "").rstrip("/")

# Preço SOMENTE no servidor, em centavos
COURSES = {
    "oratoria": {"title": "Oratória Estratégica", "amount_cents": 3233, "pdf": "curso-oratoria.pdf"},
    "vendas-consultivas": {"title": "Vendas Consultivas", "amount_cents": 3233, "pdf": "curso-vendas-consultivas.pdf"},
    "ia-aplicada": {"title": "IA Aplicada", "amount_cents": 3233, "pdf": "curso-ia-aplicada.pdf"},
    "comunicacao-que-fecha": {"title": "Comunicação que Fecha", "amount_cents": 9700, "pdf": "curso-comunicacao-que-fecha.pdf"},
}


def resolve_course(slug: str) -> dict:
    course = COURSES.get((slug or "").strip().lower())
    if not course:
        raise HTTPException(400, "Curso inválido. Use: " + ", ".join(COURSES))
    return course


def normalize_whatsapp(raw: str) -> str:
    digits = re.sub(r"\D", "", raw or "")
    if digits.startswith("0"):
        digits = digits.lstrip("0")
    if len(digits) in (10, 11):
        digits = "55" + digits
    return digits


# ===========================================================================
# 2. BANCO DE DADOS
# ===========================================================================
@contextmanager
def get_db():
    if not DATABASE_URL:
        raise HTTPException(500, "Banco de dados não configurado.")
    conn = psycopg2.connect(DATABASE_URL, connect_timeout=10)
    conn.autocommit = True
    try:
        yield conn
    finally:
        conn.close()


def init_db() -> None:
    if not DATABASE_URL:
        log.error("DATABASE_URL não configurada.")
        return
    with get_db() as conn, conn.cursor() as cur:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS orders (
                id SERIAL PRIMARY KEY,
                ref TEXT UNIQUE NOT NULL,
                nome TEXT NOT NULL,
                email TEXT NOT NULL,
                whatsapp TEXT NOT NULL,
                cpf TEXT,
                curso_slug TEXT NOT NULL,
                curso_titulo TEXT NOT NULL,
                pdf_filename TEXT NOT NULL,
                valor_cents INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'PENDING',
                payment_method TEXT,
                whatsapp_confirmed_at TEXT,
                token TEXT UNIQUE,
                whatsapp_status TEXT NOT NULL DEFAULT 'PENDING',
                delivery_error TEXT,
                created_at TEXT NOT NULL,
                paid_at TEXT,
                delivered_at TEXT
            )
            """
        )
    log.info("Banco de dados inicializado.")


def fetch_order(cur, ref: str):
    cur.execute("SELECT * FROM orders WHERE ref=%s", (ref,))
    return cur.fetchone()


# ===========================================================================
# 3. ENTREGA NO WHATSAPP
# ===========================================================================
def protected_link(row) -> str:
    base = SITE_URL or ""
    return f"{base}/materials/{row['pdf_filename']}?token={row['token']}"


def send_whatsapp_product(row) -> tuple[str, str | None]:
    """Envia o link protegido do PDF para o WhatsApp do cliente."""
    if not (WHATSAPP_TOKEN and WHATSAPP_PHONE_NUMBER_ID):
        return "NOT_CONFIGURED", "WHATSAPP_TOKEN/WHATSAPP_PHONE_NUMBER_ID ausentes"
    to = normalize_whatsapp(row["whatsapp"])
    link = protected_link(row)
    text = (
        f"Olá, {row['nome']}! Pagamento confirmado. 🎉\n\n"
        f"Seu produto ANALUS — {row['curso_titulo']} — está aqui:\n{link}\n\n"
        f"Guarde este link: ele é pessoal. Pedido {row['ref']}.\n"
        "Qualquer dúvida, responda por aqui. Equipe ANALUS"
    )
    payload = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": to,
        "type": "text",
        "text": {"preview_url": False, "body": text},
    }
    url = f"https://graph.facebook.com/v21.0/{WHATSAPP_PHONE_NUMBER_ID}/messages"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {WHATSAPP_TOKEN}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            body = resp.read().decode("utf-8", "replace")
            if resp.status >= 300:
                return "FAILED", f"Meta {resp.status}: {body[:300]}"
        return "SENT", None
    except Exception as exc:
        detail = getattr(exc, "read", None)
        msg = str(exc)
        if callable(detail):
            try:
                msg += " " + detail().decode("utf-8", "replace")[:300]
            except Exception:
                pass
        return "FAILED", msg


def deliver_if_ready(ref: str) -> dict:
    """Entrega automática quando: pago + cliente confirmou no WhatsApp."""
    with get_db() as conn, conn.cursor(cursor_factory=psycopg2.extras.DictCursor) as cur:
        cur.execute("SELECT * FROM orders WHERE ref=%s FOR UPDATE", (ref,))
        row = cur.fetchone()
        if not row:
            raise HTTPException(404, "Pedido não encontrado.")
        if row["status"] == "DELIVERED":
            return {"ref": ref, "status": "DELIVERED", "already_delivered": True}
        if row["status"] != "PAID":
            return {"ref": ref, "status": row["status"], "waiting": "pagamento"}
        if not row["whatsapp_confirmed_at"]:
            return {"ref": ref, "status": "PAID", "waiting": "confirmacao_whatsapp"}
        if not row["token"]:
            token = f"ANL-{secrets.token_hex(8).upper()}"
            cur.execute("UPDATE orders SET token=%s WHERE ref=%s", (token, ref))
            row = fetch_order(cur, ref)

        wa_status, wa_error = send_whatsapp_product(row)
        delivered = wa_status == "SENT"
        now = datetime.now(timezone.utc).isoformat()
        cur.execute(
            """UPDATE orders
               SET whatsapp_status=%s, delivery_error=%s,
                   status=%s, delivered_at=%s
               WHERE ref=%s""",
            (
                wa_status, wa_error,
                "DELIVERED" if delivered else "PAID",
                now if delivered else None,
                ref,
            ),
        )
        if wa_error:
            log.error("Entrega %s: whatsapp=%s erro=%s", ref, wa_status, wa_error)
        return {
            "ref": ref,
            "status": "DELIVERED" if delivered else "PAID",
            "whatsapp_status": wa_status,
        }


def mark_paid(ref: str, method: str) -> dict:
    """Marca pago (idempotente) e tenta entregar se já houver confirmação."""
    now = datetime.now(timezone.utc).isoformat()
    with get_db() as conn, conn.cursor(cursor_factory=psycopg2.extras.DictCursor) as cur:
        cur.execute("SELECT * FROM orders WHERE ref=%s FOR UPDATE", (ref,))
        row = cur.fetchone()
        if not row:
            raise HTTPException(404, "Pedido não encontrado.")
        if row["status"] == "PENDING":
            token = row["token"] or f"ANL-{secrets.token_hex(8).upper()}"
            cur.execute(
                "UPDATE orders SET status='PAID', payment_method=%s, token=%s, paid_at=%s WHERE ref=%s",
                (method, token, now, ref),
            )
    return deliver_if_ready(ref)


# ===========================================================================
# 4. SCHEMAS
# ===========================================================================
class CheckoutIn(BaseModel):
    nome: str = Field(..., min_length=2)
    email: EmailStr
    whatsapp: str = Field(..., min_length=8)
    cpf: str | None = None
    curso_slug: str


class AdminConfirmIn(BaseModel):
    ref: str
    valor_cents: int


# ===========================================================================
# 5. APLICAÇÃO
# ===========================================================================
app = FastAPI(title="ANALUS API", version="8.0.0-recargapay-whatsapp")
app.add_middleware(
    CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"]
)


@app.on_event("startup")
def startup() -> None:
    init_db()


@app.get("/", response_class=HTMLResponse)
def home():
    f = BASE_DIR / "index.html"
    return (
        HTMLResponse(f.read_text(encoding="utf-8"))
        if f.exists()
        else HTMLResponse("<h1>ANALUS API online</h1>")
    )


@app.post("/api/orders")
def create_order_route(p: CheckoutIn):
    """Cria pedido para pagamento Pix estático (RecargaPay)."""
    course = resolve_course(p.curso_slug)
    ref = f"ANALUS{secrets.token_hex(4).upper()}"
    now = datetime.now(timezone.utc).isoformat()
    with get_db() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO orders
               (ref, nome, email, whatsapp, cpf, curso_slug, curso_titulo,
                pdf_filename, valor_cents, status, created_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'PENDING',%s)""",
            (
                ref, p.nome, p.email, normalize_whatsapp(p.whatsapp), p.cpf,
                p.curso_slug.strip().lower(), course["title"], course["pdf"],
                course["amount_cents"], now,
            ),
        )
    return {
        "ref": ref,
        "curso": course["title"],
        "amount_cents": course["amount_cents"],
        "whatsapp_confirm_text": f"CONFIRMAR {ref}",
    }


@app.post("/api/admin/confirm-recargapay")
def admin_confirm_recargapay(
    p: AdminConfirmIn, x_admin_token: str = Header(default="")
):
    """Arthur confere o Pix no RecargaPay e confirma aqui.
    Header obrigatório: x-admin-token: <ADMIN_TOKEN>
    """
    if not ADMIN_TOKEN or not secrets.compare_digest(x_admin_token, ADMIN_TOKEN):
        raise HTTPException(401, "Token admin inválido.")
    with get_db() as conn, conn.cursor(cursor_factory=psycopg2.extras.DictCursor) as cur:
        row = fetch_order(cur, p.ref)
        if not row:
            raise HTTPException(404, "Pedido não encontrado.")
        if p.valor_cents != row["valor_cents"]:
            raise HTTPException(400, "Valor conferido diverge do pedido.")
    return mark_paid(p.ref, "recargapay_manual")


# ---------------------------------------------------------------------------
# Webhook de entrada do WhatsApp (Meta): cliente confirma a compra.
# Configure na Meta: URL {SITE_URL}/api/whatsapp/webhook
# Verify token = WHATSAPP_VERIFY_TOKEN. Assine o campo "messages".
# ---------------------------------------------------------------------------
@app.get("/api/whatsapp/webhook")
def whatsapp_verify(
    hub_mode: str = Query(default="", alias="hub.mode"),
    hub_verify_token: str = Query(default="", alias="hub.verify_token"),
    hub_challenge: str = Query(default="", alias="hub.challenge"),
):
    if hub_mode == "subscribe" and WHATSAPP_VERIFY_TOKEN and hub_verify_token == WHATSAPP_VERIFY_TOKEN:
        return PlainTextResponse(hub_challenge)
    raise HTTPException(403, "Verificação recusada.")


REF_RE = re.compile(r"ANALUS[0-9A-F]{8}", re.IGNORECASE)


@app.post("/api/whatsapp/webhook")
async def whatsapp_inbound(request: Request):
    """Recebe mensagens do cliente. Se contiver a referência do pedido,
    registra a confirmação e entrega automaticamente se já estiver pago.
    """
    try:
        payload = await request.json()
    except Exception:
        return {"status": "ignored"}
    results = []
    for entry in payload.get("entry", []) or []:
        for change in entry.get("changes", []) or []:
            value = change.get("value", {}) or {}
            for message in value.get("messages", []) or []:
                sender = normalize_whatsapp(message.get("from", ""))
                text = ((message.get("text") or {}).get("body") or "").strip()
                match = REF_RE.search(text)
                if not match:
                    continue
                ref = match.group(0).upper()
                with get_db() as conn, conn.cursor(cursor_factory=psycopg2.extras.DictCursor) as cur:
                    row = fetch_order(cur, ref)
                    if not row:
                        continue
                    if normalize_whatsapp(row["whatsapp"]) != sender:
                        log.warning("Confirmação %s de número divergente", ref)
                        continue
                    if not row["whatsapp_confirmed_at"]:
                        cur.execute(
                            "UPDATE orders SET whatsapp_confirmed_at=%s WHERE ref=%s",
                            (datetime.now(timezone.utc).isoformat(), ref),
                        )
                results.append(deliver_if_ready(ref))
    return {"status": "success", "results": results}


@app.get("/api/orders/{ref}/status")
def order_status(ref: str):
    with get_db() as conn, conn.cursor(cursor_factory=psycopg2.extras.DictCursor) as cur:
        row = fetch_order(cur, ref)
    if not row:
        raise HTTPException(404, "Pedido não encontrado.")
    return {
        "ref": ref,
        "status": row["status"],
        "curso": row["curso_titulo"],
        "valor_cents": row["valor_cents"],
        "payment_method": row["payment_method"],
        "whatsapp_confirmed": bool(row["whatsapp_confirmed_at"]),
        "whatsapp_status": row["whatsapp_status"],
    }


@app.get("/materials/{filename}")
def download_material(filename: str, token: str = ""):
    safe = Path(filename).name
    if safe != filename or not safe.lower().endswith(".pdf") or not token:
        raise HTTPException(403, "Acesso negado.")
    with get_db() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT 1 FROM orders
               WHERE token=%s AND pdf_filename=%s AND status IN ('PAID','DELIVERED')""",
            (token, safe),
        )
        if not cur.fetchone():
            raise HTTPException(403, "Acesso negado.")
    target = (MATERIALS_DIR / safe).resolve()
    if MATERIALS_DIR.resolve() not in target.parents or not target.is_file():
        raise HTTPException(404, "PDF não encontrado.")
    return FileResponse(target, media_type="application/pdf", filename=safe)


@app.post("/api/contracts")
async def create_contract(request: Request):
    payload = await request.json()
    protocolo = f"CTR-{secrets.token_hex(3).upper()}"
    log.info("Contrato %s: %s", protocolo, payload)
    return {"status": "success", "protocolo": protocolo}


@app.post("/api/newsletter")
async def subscribe_newsletter(request: Request):
    payload = await request.json()
    log.info("Newsletter: %s", payload.get("email"))
    return {"status": "success", "message": "Cadastro confirmado. Obrigado!"}


@app.post("/api/b2b")
async def request_b2b(request: Request):
    payload = await request.json()
    protocolo = f"B2B-{secrets.token_hex(3).upper()}"
    log.info("B2B %s: %s", protocolo, payload)
    return {"status": "success", "protocolo": protocolo}
