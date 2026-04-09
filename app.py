import io
import json
import os
import queue
import sys
import threading
import time
import uuid
import zipfile
from datetime import datetime, timedelta
from urllib.parse import unquote, urlparse

import pdfplumber
import requests
from flask import Flask, Response, jsonify, render_template, request, send_file
from openai import OpenAI

from config import load_config, save_config, is_configured, DEFAULT_MODEL

# Resolve base directory: inside .app bundle or normal project folder
if getattr(sys, "frozen", False):
    BASE_DIR = os.environ.get("RESOURCEPATH", os.path.dirname(os.path.abspath(sys.executable)))
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

app = Flask(
    __name__,
    template_folder=os.path.join(BASE_DIR, "templates"),
    static_folder=os.path.join(BASE_DIR, "static"),
)
app.config["MAX_CONTENT_LENGTH"] = 50 * 1024 * 1024  # 50MB max upload


# --- Lazy configuration (loaded from Application Support) ---

_config_cache = {}


def _get_config() -> dict:
    if not _config_cache:
        cfg = load_config() or {}
        _config_cache.update(cfg)
    return _config_cache


def _clear_config_cache():
    _config_cache.clear()


def get_gemini_client() -> OpenAI:
    return OpenAI(
        api_key=_get_config().get("gemini_api_key", ""),
        base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
    )


def get_fic_api_key() -> str:
    return _get_config().get("fic_api_key", "")


def get_fic_base_url() -> str:
    account_id = _get_config().get("fic_account_id", "")
    return f"https://api-v2.fattureincloud.it/c/{account_id}"


def get_model() -> str:
    return _get_config().get("model", DEFAULT_MODEL)


def get_prompt() -> str:
    custom = _get_config().get("prompt", "").strip()
    if custom:
        return custom
    return _DEFAULT_PROMPT


def mask_key(key: str) -> str:
    if not key or len(key) < 10:
        return "****" if key else ""
    return key[:4] + "*" * (len(key) - 8) + key[-4:]


_DEFAULT_PROMPT = open(os.path.join(BASE_DIR, "prompt.md"), "r", encoding="utf-8").read()

# In-memory store for upload jobs: job_id -> { status, logs[], result }
jobs = {}


# --- Logging helper ---

def job_log(job_id: str, message: str, level: str = "info", data: dict | None = None):
    """Append a log entry to the job and print to console."""
    entry = {"time": datetime.now().isoformat(), "level": level, "message": message}
    if data:
        entry["data"] = data
    jobs[job_id]["logs"].append(entry)
    icon = {"info": "ℹ️", "success": "✅", "warn": "⚠️", "error": "❌", "tool": "🔧", "ai": "🤖"}.get(level, "•")
    print(f"[{job_id[:8]}] {icon} {message}")


# --- PDF Text Extraction ---

def extract_text_from_pdf(pdf_bytes: bytes, job_id: str) -> str:
    job_log(job_id, "Estrazione testo dal PDF...")
    text_parts = []
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        job_log(job_id, f"PDF aperto: {len(pdf.pages)} pagine")
        for i, page in enumerate(pdf.pages):
            page_text = page.extract_text(x_tolerance=3, y_tolerance=3)
            if page_text:
                text_parts.append(page_text)
                job_log(job_id, f"Pagina {i+1}: {len(page_text)} caratteri estratti")
    full_text = "\n".join(text_parts)
    job_log(job_id, f"Testo totale estratto: {len(full_text)} caratteri", "success")
    return full_text


# --- Banca d'Italia Currency Conversion ---

def get_cambio_euro(date_str: str, currency: str, job_id: str, attempts: int = 0) -> float | None:
    if attempts > 10:
        job_log(job_id, f"Cambio {currency}: troppi tentativi, fallito", "error")
        return None
    url = (
        "https://tassidicambio.bancaditalia.it"
        "/terzevalute-wf-web/rest/v1.0/dailyRates"
    )
    resp = requests.get(url, params={
        "referenceDate": date_str,
        "baseCurrencyIsoCode": currency,
        "currencyIsoCode": "EUR",
    }, headers={"Accept": "application/json"})
    if resp.ok:
        data = resp.json()
        rates = data.get("rates", [])
        if not rates:
            job_log(job_id, f"Cambio {currency} non disponibile per {date_str}, provo giorno prima...", "warn")
            prev = datetime.strptime(date_str, "%Y-%m-%d") - timedelta(days=1)
            return get_cambio_euro(prev.strftime("%Y-%m-%d"), currency, job_id, attempts + 1)
        rate = float(rates[0].get("avgRate"))
        job_log(job_id, f"Cambio EUR/{currency} al {date_str}: {rate}", "tool")
        return rate
    job_log(job_id, f"Errore API Banca d'Italia: {resp.status_code}", "error")
    return None


def convert_to_eur(value: float, date: str, currency: str, job_id: str) -> float | None:
    if currency == "EUR":
        return float(value)
    rate = get_cambio_euro(date, currency, job_id)
    if rate is None:
        return None
    result = float(value) / float(rate)
    job_log(job_id, f"Convertito {value} {currency} → {result:.2f} EUR", "tool")
    return result


# --- Gemini AI Integration ---

CONVERT_TOOL = {
    "type": "function",
    "function": {
        "name": "convert_to_eur",
        "description": "Converte un valore in una valuta specifica in Euro, in base al cambio EUR/<currency> alla data di riferimento",
        "parameters": {
            "type": "object",
            "properties": {
                "value": {"type": "number", "description": "Valore da convertire"},
                "date": {"type": "string", "description": "Data di riferimento (AAAA-MM-GG)"},
                "currency": {"type": "string", "description": "isoCurrency (es. USD) - NON PUO' ESSERE EUR"},
            },
            "required": ["value", "date", "currency"],
            "additionalProperties": False,
        },
        "strict": True,
    },
}


def generate_autofattura_json(extracted_text: str, job_id: str) -> dict | None:
    job_log(job_id, "Invio testo a Gemini AI...", "ai")

    model = get_model()
    prompt = get_prompt()
    job_log(job_id, f"Modello: {model}", "ai")

    messages = [
        {"role": "system", "content": prompt},
        {"role": "user", "content": extracted_text},
    ]

    max_iterations = 10
    current_tool_choice = "required"

    for iteration in range(max_iterations):
        job_log(job_id, f"Chiamata AI #{iteration + 1} (tool_choice={current_tool_choice})", "ai")
        try:
            response = get_gemini_client().chat.completions.create(
                model=model,
                messages=messages,
                temperature=0.2,
                top_p=0.1,
                tools=[CONVERT_TOOL],
                tool_choice=current_tool_choice,
            )
        except Exception as e:
            job_log(job_id, f"Errore chiamata Gemini: {e}", "error")
            raise

        choice = response.choices[0]

        # If tool calls requested, handle them
        if choice.message.tool_calls:
            messages.append(choice.message)
            for tc in choice.message.tool_calls:
                args = json.loads(tc.function.arguments)
                job_log(job_id, f"Tool call: convert_to_eur({args.get('value')} {args.get('currency')}, {args.get('date')})", "tool")
                result = convert_to_eur(
                    value=args["value"],
                    date=args["date"],
                    currency=args["currency"],
                    job_id=job_id,
                )
                messages.append({
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": json.dumps({"converted_value": result}),
                })
            current_tool_choice = "auto"
            continue

        # Final text response
        content = choice.message.content
        if not content or "{" not in content:
            job_log(job_id, f"Risposta AI non contiene JSON valido", "error")
            return None

        job_log(job_id, f"Risposta JSON ricevuta ({len(content)} car.)", "success")
        start = content.index("{")
        end = content.rindex("}") + 1
        parsed = json.loads(content[start:end])

        # Log some key info from the generated autofattura
        data = parsed.get("data", {})
        entity = data.get("entity", {})
        job_log(job_id, f"Autofattura generata: {entity.get('name', '?')} | {data.get('date', '?')} | €{data.get('amount_gross', '?')}", "success",
                data={"type": data.get("ei_raw", {}).get("FatturaElettronicaBody", {}).get("DatiGenerali", {}).get("DatiGeneraliDocumento", {}).get("TipoDocumento", "?")})
        return parsed

    job_log(job_id, "Max iterazioni AI raggiunte senza risposta", "error")
    return None


# --- Fatture in Cloud API ---

def fic_headers():
    return {"Authorization": f"Bearer {get_fic_api_key()}"}


def build_curl(method: str, url: str, json_body: dict | None = None) -> str:
    """Generate a copy-pasteable cURL command with auth headers."""
    parts = [f"curl -X {method}"]
    parts.append(f"  '{url}'")
    parts.append(f"  -H 'Authorization: Bearer {get_fic_api_key()}'")
    if json_body is not None:
        parts.append("  -H 'Content-Type: application/json'")
        body_str = json.dumps(json_body, ensure_ascii=False)
        parts.append(f"  -d '{body_str}'")
    return " \\\n".join(parts)


def fic_create_invoice(autofattura: dict, job_id: str) -> tuple[str | None, str | None, str | None]:
    url = f"{get_fic_base_url()}/issued_documents"
    job_log(job_id, "Creazione autofattura su Fatture in Cloud...")
    job_log(job_id, f"cURL POST (crea fattura)", "curl",
            data={"curl": build_curl("POST", url, autofattura)})

    resp = requests.post(url, json=autofattura,
                         headers={**fic_headers(), "Content-Type": "application/json"})
    if not resp.ok:
        error_text = resp.text[:300]
        job_log(job_id, f"Errore FiC ({resp.status_code}): {error_text}", "error")
        return None, None, None
    data = resp.json().get("data", {})
    inv_id = str(data.get("id", ""))
    numeration = str(data.get("number", "")) + str(data.get("numeration", ""))
    receipt_date = data.get("date", "")
    job_log(job_id, f"Fattura creata! ID: {inv_id}, Num: {numeration}, Data: {receipt_date}", "success")

    # Log useful cURLs for editing this invoice
    edit_url = f"{get_fic_base_url()}/issued_documents/{inv_id}"
    job_log(job_id, "cURL GET (leggi fattura)", "curl",
            data={"curl": build_curl("GET", edit_url)})
    job_log(job_id, "cURL PUT (modifica fattura)", "curl",
            data={"curl": build_curl("PUT", edit_url, {"data": {"notes": "Modificato"}})})
    job_log(job_id, "cURL DELETE (elimina fattura)", "curl",
            data={"curl": build_curl("DELETE", edit_url)})

    return inv_id, numeration, receipt_date


def fic_attach_pdf(invoice_id: str, numeration: str, pdf_bytes: bytes, filename: str, job_id: str) -> bool:
    attach_name = f"{numeration}_{filename}"
    job_log(job_id, f"Upload allegato: {attach_name}...")

    # Step 1: Upload attachment
    resp = requests.post(
        f"{get_fic_base_url()}/issued_documents/attachment",
        files={"attachment": (attach_name, pdf_bytes, "application/pdf")},
        data={"filename": attach_name},
        headers=fic_headers(),
    )
    if not resp.ok:
        job_log(job_id, f"Errore upload allegato: {resp.text[:200]}", "error")
        return False
    token = resp.json().get("data", {}).get("attachment_token")
    if not token:
        job_log(job_id, "Token allegato non trovato", "error")
        return False
    job_log(job_id, "Allegato caricato, collegamento alla fattura...")

    # Step 2: Get current invoice
    resp2 = requests.get(
        f"{get_fic_base_url()}/issued_documents/{invoice_id}",
        headers=fic_headers(),
    )
    if not resp2.ok:
        job_log(job_id, f"Errore recupero fattura: {resp2.status_code}", "error")
        return False
    invoice_data = resp2.json()
    invoice_data["data"]["attachment_token"] = token

    # Step 3: Update invoice with attachment
    resp3 = requests.put(
        f"{get_fic_base_url()}/issued_documents/{invoice_id}",
        json=invoice_data,
        headers={**fic_headers(), "Content-Type": "application/json"},
    )
    if resp3.ok:
        job_log(job_id, "Allegato collegato alla fattura", "success")
    else:
        job_log(job_id, f"Errore collegamento allegato: {resp3.text[:200]}", "error")
    return resp3.ok


def fic_list_self_invoices() -> list[dict]:
    all_invoices = []
    page = 1
    while True:
        resp = requests.get(
            f"{get_fic_base_url()}/issued_documents",
            params={"type": "self_supplier_invoice", "per_page": 50, "page": page},
            headers=fic_headers(),
        )
        if not resp.ok:
            break
        data = resp.json()
        items = data.get("data", [])
        if not items:
            break
        all_invoices.extend(items)
        total_pages = data.get("last_page", 1)
        if page >= total_pages:
            break
        page += 1
    return all_invoices


def fic_get_document_urls(invoice_id: str) -> dict:
    """Get fresh download URLs (url + attachment_url) for a specific invoice."""
    resp = requests.get(
        f"{get_fic_base_url()}/issued_documents/{invoice_id}",
        params={"fields": "url,attachment_url"},
        headers=fic_headers(),
    )
    if resp.ok:
        return resp.json().get("data", {})
    return {}


def fic_download_file(url: str) -> bytes | None:
    """Download a file from a FiC URL (PDF or attachment)."""
    if not url:
        return None
    resp = requests.get(url)  # FiC URLs are pre-signed, no auth needed
    if resp.ok:
        return resp.content
    # Retry with auth header in case
    resp = requests.get(url, headers=fic_headers())
    if resp.ok:
        return resp.content
    return None


# --- ZIP Builder (with SSE progress) ---

# In-memory store for zip jobs: zip_job_id -> { status, progress[], zip_bytes, label, error }
zip_jobs = {}


def build_zip_async(zip_job_id: str, month: str | None = None):
    """Build ZIP in a background thread, pushing progress to zip_jobs[id]['progress'] queue."""
    job = zip_jobs[zip_job_id]
    q = job["queue"]  # thread-safe queue for SSE events

    def emit(event: str, data: dict):
        q.put({"event": event, "data": data})

    try:
        emit("status", {"message": "Recupero lista autofatture da Fatture in Cloud..."})
        invoices = fic_list_self_invoices()

        if month:
            invoices = [inv for inv in invoices if (inv.get("date") or "").startswith(month)]
            label = month
        else:
            label = "tutte"

        total = len(invoices)
        emit("status", {"message": f"Trovate {total} autofatture", "total": total})

        if total == 0:
            emit("done", {"message": "Nessuna autofattura trovata", "total": 0})
            job["status"] = "done"
            job["zip_bytes"] = None
            return

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for idx, inv in enumerate(invoices):
                inv_id = inv.get("id")
                number = str(inv.get("number", ""))
                numeration = str(inv.get("numeration", ""))
                date = inv.get("date", "")
                year = date[:4] if date else ""
                supplier = inv.get("entity", {}).get("name", "unknown")
                safe_supplier = "".join(c if c.isalnum() or c in " -_" else "_" for c in supplier)[:40]

                inv_month = date[:7] if date else "sconosciuto"
                # Nomenclatura: Autofattura-{num}-AF_{anno}-{Fornitore}.pdf
                af_name = f"Autofattura-{number}-AF_{year}-{safe_supplier}.pdf"
                short_label = f"{number}{numeration} - {supplier}"

                emit("progress", {
                    "current": idx + 1, "total": total,
                    "invoice": short_label,
                    "step": "urls",
                    "message": f"[{idx+1}/{total}] {short_label} — recupero URL..."
                })

                urls = fic_get_document_urls(str(inv_id))

                # 1. PDF autofattura (generata da FiC)
                fic_pdf_url = urls.get("url") or inv.get("url")
                if fic_pdf_url:
                    emit("progress", {
                        "current": idx + 1, "total": total,
                        "invoice": short_label,
                        "step": "autofattura",
                        "message": f"[{idx+1}/{total}] {short_label} — scarico autofattura PDF..."
                    })
                    pdf_data = fic_download_file(fic_pdf_url)
                    if pdf_data:
                        zf.writestr(f"{inv_month}/{af_name}", pdf_data)

                # 2. Allegato originale — usa il filename dall'URL di attachment
                attachment_url = urls.get("attachment_url")
                if attachment_url:
                    # Estrai il nome file originale dall'URL S3
                    try:
                        att_filename = unquote(urlparse(attachment_url).path.split("/")[-1])
                    except Exception:
                        att_filename = f"{number}-AF_allegato.pdf"
                    # Prefisso I_ come nella tua nomenclatura
                    att_name = f"I_{number}-AF_{att_filename}" if not att_filename.startswith("I_") else att_filename

                    emit("progress", {
                        "current": idx + 1, "total": total,
                        "invoice": short_label,
                        "step": "allegato",
                        "message": f"[{idx+1}/{total}] {short_label} — scarico {att_filename}..."
                    })
                    att_data = fic_download_file(attachment_url)
                    if att_data:
                        zf.writestr(f"{inv_month}/{att_name}", att_data)

                time.sleep(0.15)

        buf.seek(0)
        job["zip_bytes"] = buf.getvalue()
        job["label"] = label
        job["status"] = "done"
        emit("done", {"message": f"ZIP pronto! {total} autofatture scaricate", "total": total})

    except Exception as e:
        job["status"] = "error"
        job["error"] = str(e)
        emit("error", {"message": f"Errore: {e}"})


# --- Process a job (runs in the request thread) ---

def process_job(job_id: str, pdf_bytes: bytes, filename: str):
    job = jobs[job_id]
    job["status"] = "processing"
    job["filename"] = filename

    # Step 1: Extract text
    try:
        text = extract_text_from_pdf(pdf_bytes, job_id)
        if not text.strip():
            job_log(job_id, "Nessun testo estratto dal PDF", "error")
            job["status"] = "error"
            job["error"] = "Nessun testo estratto dal PDF"
            job["step"] = "extraction"
            return
    except Exception as e:
        job_log(job_id, f"Errore estrazione: {e}", "error")
        job["status"] = "error"
        job["error"] = str(e)
        job["step"] = "extraction"
        return

    # Step 2: Generate autofattura
    try:
        autofattura = generate_autofattura_json(text, job_id)
        if not autofattura:
            job["status"] = "error"
            job["error"] = "Errore nella generazione dell'autofattura"
            job["step"] = "ai"
            return
    except Exception as e:
        job_log(job_id, f"Errore AI: {e}", "error")
        job["status"] = "error"
        job["error"] = str(e)
        job["step"] = "ai"
        return

    # Step 3: Upload to FiC
    try:
        inv_id, numeration, receipt_date = fic_create_invoice(autofattura, job_id)
        if not inv_id:
            job["status"] = "error"
            job["error"] = "Errore creazione fattura su Fatture in Cloud"
            job["step"] = "fic_create"
            return
    except Exception as e:
        job_log(job_id, f"Errore FiC: {e}", "error")
        job["status"] = "error"
        job["error"] = str(e)
        job["step"] = "fic_create"
        return

    # Step 4: Attach PDF
    attached = False
    try:
        attached = fic_attach_pdf(inv_id, numeration, pdf_bytes, filename, job_id)
    except Exception as e:
        job_log(job_id, f"Errore allegato: {e}", "warn")

    job_log(job_id, "Processo completato!", "success")
    job["status"] = "done"
    job["result"] = {
        "invoice_id": inv_id,
        "numeration": numeration,
        "date": receipt_date,
        "attached": attached,
        "autofattura": autofattura,
    }


# --- Flask Routes ---

@app.route("/")
def index():
    return render_template("index.html")


@app.route("/settings")
def get_settings():
    cfg = load_config() or {}
    return jsonify(
        configured=is_configured(),
        gemini_api_key=mask_key(cfg.get("gemini_api_key", "")),
        fic_api_key=mask_key(cfg.get("fic_api_key", "")),
        fic_account_id=cfg.get("fic_account_id", ""),
        model=cfg.get("model", DEFAULT_MODEL),
        prompt=cfg.get("prompt", ""),
        default_prompt=_DEFAULT_PROMPT,
    )


@app.route("/settings", methods=["POST"])
def post_settings():
    data = request.json or {}
    current = load_config() or {}
    for key in ("gemini_api_key", "fic_api_key", "fic_account_id", "model", "prompt"):
        val = data.get(key)
        if val is not None:
            val_s = val.strip() if isinstance(val, str) else val
            if val_s or key in ("prompt",):  # prompt can be empty (= use default)
                current[key] = val_s
    save_config(current)
    _clear_config_cache()
    return jsonify(success=True)


@app.route("/upload", methods=["POST"])
def upload():
    if "file" not in request.files:
        return jsonify(success=False, error="Nessun file inviato"), 400

    file = request.files["file"]
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        return jsonify(success=False, error="Il file deve essere un PDF"), 400

    pdf_bytes = file.read()
    filename = file.filename

    job_id = str(uuid.uuid4())
    jobs[job_id] = {"status": "queued", "logs": [], "result": None, "error": None, "step": None}

    # Process synchronously but with logging
    process_job(job_id, pdf_bytes, filename)

    job = jobs[job_id]
    if job["status"] == "done":
        return jsonify(success=True, job_id=job_id, logs=job["logs"], **job["result"])
    else:
        return jsonify(success=False, job_id=job_id, logs=job["logs"], error=job["error"], step=job["step"]), 500


@app.route("/available-months")
def available_months():
    """Return list of months that have autofatture, with count."""
    try:
        invoices = fic_list_self_invoices()
        months = {}
        for inv in invoices:
            date = inv.get("date", "")
            if date and len(date) >= 7:
                m = date[:7]  # "YYYY-MM"
                months[m] = months.get(m, 0) + 1
        result = sorted(months.items(), reverse=True)
        return jsonify(success=True, months=[{"value": m, "count": c} for m, c in result])
    except Exception as e:
        return jsonify(success=False, error=str(e)), 500


@app.route("/invoices")
def list_invoices():
    """Return invoices for a given month, with summary info."""
    month = request.args.get("month")  # "YYYY-MM"
    try:
        invoices = fic_list_self_invoices()
        if month:
            invoices = [inv for inv in invoices if (inv.get("date") or "").startswith(month)]

        # Build compact summary for each invoice
        result = []
        for inv in invoices:
            entity = inv.get("entity") or {}
            result.append({
                "id": inv.get("id"),
                "number": str(inv.get("number", "")) + str(inv.get("numeration", "")),
                "date": inv.get("date", ""),
                "entity_name": entity.get("name", ""),
                "entity_country": entity.get("country", ""),
                "entity_vat": entity.get("vat_number", ""),
                "amount_net": inv.get("amount_net"),
                "amount_vat": inv.get("amount_vat"),
                "amount_gross": inv.get("amount_gross"),
                "has_attachment": bool(inv.get("attachment_url")),
                "tipo_documento": (inv.get("ei_raw") or {})
                    .get("FatturaElettronicaBody", {})
                    .get("DatiGenerali", {})
                    .get("DatiGeneraliDocumento", {})
                    .get("TipoDocumento", ""),
                "url": f"https://secure.fattureincloud.it/invoices-detail-self_supplier_invoice/{inv.get('id')}",
            })

        # Totals
        total_net = sum(i["amount_net"] or 0 for i in result)
        total_vat = sum(i["amount_vat"] or 0 for i in result)
        total_gross = sum(i["amount_gross"] or 0 for i in result)

        return jsonify(
            success=True,
            invoices=result,
            totals={"net": round(total_net, 2), "vat": round(total_vat, 2), "gross": round(total_gross, 2)},
            count=len(result),
        )
    except Exception as e:
        return jsonify(success=False, error=str(e)), 500


@app.route("/zip-start", methods=["POST"])
def zip_start():
    """Start building ZIP in background, return job_id for SSE tracking."""
    month = request.json.get("month") if request.is_json else request.args.get("month")
    zip_job_id = str(uuid.uuid4())
    zip_jobs[zip_job_id] = {
        "status": "building",
        "queue": queue.Queue(),
        "zip_bytes": None,
        "label": month or "tutte",
        "error": None,
    }
    thread = threading.Thread(target=build_zip_async, args=(zip_job_id, month), daemon=True)
    thread.start()
    return jsonify(success=True, job_id=zip_job_id)


@app.route("/zip-progress/<job_id>")
def zip_progress(job_id):
    """SSE stream of zip build progress."""
    if job_id not in zip_jobs:
        return jsonify(success=False, error="Job not found"), 404

    def generate():
        job = zip_jobs[job_id]
        q = job["queue"]
        while True:
            try:
                event = q.get(timeout=30)
                yield f"data: {json.dumps(event)}\n\n"
                if event["event"] in ("done", "error"):
                    break
            except queue.Empty:
                # Send keepalive
                yield f"data: {json.dumps({'event': 'keepalive', 'data': {}})}\n\n"

    return Response(generate(), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.route("/zip-download/<job_id>")
def zip_download(job_id):
    """Download the completed ZIP."""
    if job_id not in zip_jobs:
        return jsonify(success=False, error="Job not found"), 404
    job = zip_jobs[job_id]
    if job["status"] != "done" or job["zip_bytes"] is None:
        return jsonify(success=False, error="ZIP non pronto o vuoto"), 400
    label = job["label"]
    filename = f"autofatture_{label.replace('-', '')}_{datetime.now().strftime('%Y%m%d')}.zip"
    zip_bytes = job["zip_bytes"]
    # Clean up job
    del zip_jobs[job_id]
    return send_file(io.BytesIO(zip_bytes), mimetype="application/zip",
                     as_attachment=True, download_name=filename)


if __name__ == "__main__":
    app.run(debug=True, port=5000)
