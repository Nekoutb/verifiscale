"""Optional AI reading of documents through the Claude API.

Off by default. When it is off, or the ``anthropic`` package or the API key is
missing, every feature still works by hand: the AI only pre-fills fields that
the auditor then checks. Each call is written to the audit log by the caller.

Configuration (system parameters, set from Settings by a system admin):

- ``verifiscale.ai_enabled``: "True" to enable
- ``verifiscale.ai_api_key``: the Anthropic API key
- ``verifiscale.ai_model``: model id, default ``claude-opus-5-5``
"""

import base64
import json
import logging

_logger = logging.getLogger(__name__)

DEFAULT_MODEL = "claude-opus-5-5"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
MAX_TOKENS = 16000
SYSTEM = (
    "You read documents for a Cameroonian tax audit (CGI 2025, SYSCOHADA Révisé). "
    "Copy what the document says; never guess. Leave a field empty (empty string or 0) "
    "when it is not on the document. Amounts are in FCFA, without separators. "
    "Dates are ISO (YYYY-MM-DD)."
)


class AIError(Exception):
    """The AI reading could not be done; the message is shown to the user."""


# ------------------------------------------------------------------ schemas
def _obj(props, required=None):
    return {
        "type": "object",
        "properties": props,
        "required": required or list(props),
        "additionalProperties": False,
    }


STR = {"type": "string"}
NUM = {"type": "number"}

RETURN_SCHEMA = _obj(
    {
        "tax_type": {
            "type": "string",
            "enum": [
                "tva",
                "is",
                "is_instalment",
                "irpp",
                "withholding",
                "tsr",
                "excise",
                "cnps",
                "cfc",
                "fne",
                "rav",
                "rent_withholding",
                "ircm",
                "patente",
                "foncier",
                "stamp",
                "other",
            ],
        },
        "document_kind": {"type": "string", "enum": ["monthly", "dmm", "annual", "notice"]},
        "period": STR,
        "base": NUM,
        "tax_due": NUM,
        "vat_collected": NUM,
        "vat_deductible": NUM,
        "vat_deductible_assets": NUM,
        "vat_credit_forward": NUM,
        "date_filed": STR,
        "reference": STR,
    }
)

INVOICE_SCHEMA = _obj(
    {
        "supplier_name": STR,
        "supplier_niu": STR,
        "supplier_address": STR,
        "supplier_rccm": STR,
        "customer_name": STR,
        "customer_niu": STR,
        "dgi_reference": STR,
        "invoice_number": STR,
        "invoice_date": STR,
        "description": STR,
        "amount_untaxed": NUM,
        "amount_vat": NUM,
        "amount_total": NUM,
    }
)


def mapping_schema(targets):
    return _obj(
        {
            "columns": {
                "type": "array",
                "items": _obj(
                    {
                        "index": {"type": "integer"},
                        "field": {"type": "string", "enum": [*targets, ""]},
                    }
                ),
            }
        }
    )


# ------------------------------------------------------------------ config
def config(env):
    icp = env["ir.config_parameter"].sudo()
    return {
        "enabled": icp.get_param("verifiscale.ai_enabled") == "True",
        "api_key": icp.get_param("verifiscale.ai_api_key") or "",
        "model": icp.get_param("verifiscale.ai_model") or DEFAULT_MODEL,
    }


def available(env):
    cfg = config(env)
    return cfg["enabled"] and bool(cfg["api_key"])


# ------------------------------------------------------------------ call
def _document_block(content, filename):
    """A PDF becomes a document block, an image an image block."""
    name = (filename or "").lower()
    data = base64.standard_b64encode(content).decode()
    if name.endswith(".pdf") or content[:4] == b"%PDF":
        return {
            "type": "document",
            "source": {"type": "base64", "media_type": "application/pdf", "data": data},
        }
    for ext, media in ((".png", "image/png"), (".jpg", "image/jpeg"), (".jpeg", "image/jpeg")):
        if name.endswith(ext):
            return {
                "type": "image",
                "source": {"type": "base64", "media_type": media, "data": data},
            }
    raise AIError("Only PDF, PNG and JPEG files can be read by the AI.")


def _call(cfg, content, schema):
    """Send one request and return the parsed JSON answer.

    Tests replace this function; it is the only place that talks to the API.
    """
    try:
        import anthropic  # noqa: PLC0415 - optional dependency
    except ImportError as exc:
        raise AIError("The 'anthropic' Python package is not installed on the server.") from exc
    client = anthropic.Anthropic(api_key=cfg["api_key"], timeout=120.0)
    try:
        response = client.beta.messages.create(
            model=cfg["model"],
            max_tokens=MAX_TOKENS,
            system=SYSTEM,
            messages=[{"role": "user", "content": content}],
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema}},
            betas=[FALLBACK_BETA],
            fallbacks="default",
        )
    except anthropic.AuthenticationError as exc:
        raise AIError("The AI API key was refused.") from exc
    except anthropic.RateLimitError as exc:
        raise AIError("The AI service is busy; try again in a minute.") from exc
    except anthropic.APIStatusError as exc:
        raise AIError(f"The AI service returned an error ({exc.status_code}).") from exc
    except anthropic.APIConnectionError as exc:
        raise AIError("The AI service could not be reached.") from exc
    if response.stop_reason == "refusal":
        raise AIError("The AI declined to read this document.")
    text = next((b.text for b in response.content if b.type == "text"), "")
    try:
        return json.loads(text)
    except ValueError as exc:
        raise AIError("The AI answer could not be read.") from exc


def _run(env, content, schema):
    cfg = config(env)
    if not cfg["enabled"]:
        raise AIError("AI reading is turned off in the VeriFiscale settings.")
    if not cfg["api_key"]:
        raise AIError("No AI API key is set in the VeriFiscale settings.")
    return _call(cfg, content, schema)


# ------------------------------------------------------------------ tasks
def read_return(env, content, filename):
    """Read a monthly return, DMM or annual return into tax.return values."""
    block = _document_block(content, filename)
    prompt = (
        "Extract the declaration. tax_type: the tax declared; document_kind: dmm for a "
        "Déclaration Mensuelle Multi-impôts; period: first day of the month declared. "
        "For VAT, vat_collected is the TVA collectée, vat_deductible the TVA récupérable "
        "on goods and services, vat_deductible_assets the TVA récupérable on fixed "
        "assets and vat_credit_forward the credit brought forward; use 0 when absent."
    )
    return _run(env, [block, {"type": "text", "text": prompt}], RETURN_SCHEMA)


def read_invoice(env, content, filename):
    """Read a supplier invoice into supplier.invoice values."""
    block = _document_block(content, filename)
    prompt = (
        "Extract the supplier invoice. supplier_niu is the supplier's Numéro "
        "d'Identifiant Unique (one letter, 12 digits, one letter), copied as printed; "
        "customer_niu is the "
        "buyer's NIU; dgi_reference is the reference of the DGI electronic invoicing "
        "system printed on the invoice. Use an empty string for anything not printed."
    )
    return _run(env, [block, {"type": "text", "text": prompt}], INVOICE_SCHEMA)


def suggest_mapping(env, headers, samples, targets):
    """Propose a target field for each column of an uploaded table.

    ``targets`` maps field keys to labels. Returns ``{column_index: field}``.
    """
    lines = [
        f"{i}: {h!r} samples: {samples[i] if i < len(samples) else ''}"
        for i, h in enumerate(headers)
    ]
    prompt = (
        "Map each column of this accounting file to one target field, or to an empty "
        "string when none fits. Use each target at most once.\nTargets:\n"
        + "\n".join(f"- {k}: {v}" for k, v in targets.items())
        + "\nColumns:\n"
        + "\n".join(lines)
    )
    answer = _run(env, [{"type": "text", "text": prompt}], mapping_schema(list(targets)))
    result, used = {}, set()
    for col in answer.get("columns", []):
        field, index = col.get("field"), col.get("index")
        if field in targets and field not in used and 0 <= index < len(headers):
            result[index] = field
            used.add(field)
    return result


def clean_date(value):
    """An ISO date string from the AI, or False."""
    value = (value or "").strip()
    if len(value) >= 10 and value[4] == "-" and value[7] == "-":
        return value[:10]
    return False
