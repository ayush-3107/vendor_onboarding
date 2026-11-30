"""Stage 'Document reading': Gemini reads each uploaded file; code compares what it read with the form.

Gemini only *transcribes and classifies*. Every comparison and every consequence is decided here in code.
Documents it cannot read (no key / API error) are reported as skipped and the declared type is accepted,
which the README states as an assumption.
"""
import re
from typing import Callable, Optional

from app.checks.base import Check, fail, info, ok
from app.checks.names import similarity
from app.rules import decision_cfg, doc_label
from app.schemas import Submission


def _tax_key(v: str | None) -> str:
    return re.sub(r"[\s\-]", "", v or "").upper()


def document_checks(sub: Submission, load_file: Optional[Callable], llm) -> list[Check]:
    if not sub.files:
        return [info("Uploaded documents", "no files uploaded; declared documents are taken at face value")]

    t = decision_cfg()["thresholds"]
    checks: list[Check] = []
    for f in sub.files:
        declared = (f.declared_type or "").lower()
        label = doc_label(declared)
        fname = f.filename or f.file_id or "file"
        prefix = f"{label} ({fname})"

        loaded = load_file(f.file_id) if load_file else None
        if not loaded:
            checks.append(fail(prefix, "file could not be found on the server", "DOCUMENT_UNREADABLE",
                               detail=f"We could not open the file you attached as {label}. Please upload it again."))
            continue

        ex, note = llm.read_document(loaded[0], loaded[1], declared)
        if ex is None:
            checks.append(info(prefix, f"not read ({note}); declared type accepted"))
            continue

        if not ex.legible:
            checks.append(fail(prefix, f"Gemini ({note}) could not read this file: {ex.summary}", "DOCUMENT_UNREADABLE",
                               detail=f"The file you attached as {label} is not legible. Please upload a clear copy."))
            continue

        detected = ex.detected_type.value
        if detected != declared:
            shown = "an unrecognised document" if detected == "other" else doc_label(detected)
            checks.append(fail(prefix, f"declared as {label} but it looks like {shown} ({ex.summary})", "WRONG_DOCUMENT",
                               detail=f"The file '{fname}' you attached as {label} looks like {shown}. Please upload the correct {label}."))
            continue
        checks.append(ok(prefix, f"read by Gemini ({note}): matches the declared type. {ex.summary}"))

        # Name on the document vs the name on the form
        if declared in {"tax_certificate", "incorporation_certificate", "w9"}:
            if ex.legal_name and sub.company_name:
                s = similarity(ex.legal_name, sub.company_name)
                if s >= t["name_pass"]:
                    checks.append(ok(f"{label}: company name", f"'{ex.legal_name}' matches the form (similarity {s})"))
                else:
                    checks.append(fail(f"{label}: company name", f"document says '{ex.legal_name}', form says '{sub.company_name}' (similarity {s})",
                                       "DOC_NAME_MISMATCH",
                                       detail=f"The company name on your {label} ('{ex.legal_name}') does not match your submission ('{sub.company_name}')."))
            else:
                checks.append(info(f"{label}: company name", "no legal name printed or no name on the form; not compared"))

        # Tax ID on the document vs the tax ID on the form
        if declared in {"tax_certificate", "w9"}:
            if ex.tax_id and sub.tax_id:
                if _tax_key(ex.tax_id) == _tax_key(sub.tax_id):
                    checks.append(ok(f"{label}: tax ID", f"{ex.tax_id} matches the form"))
                else:
                    checks.append(fail(f"{label}: tax ID", f"document says {ex.tax_id}, form says {sub.tax_id}", "DOC_TAX_ID_MISMATCH",
                                       detail=f"The tax ID on your {label} ({ex.tax_id}) does not match the one you entered ({sub.tax_id})."))
            else:
                checks.append(info(f"{label}: tax ID", "no tax ID printed or none on the form; not compared"))

        # Account holder on the bank letter vs the form
        if declared == "bank_letter":
            holder = ex.account_holder_name or ex.legal_name
            if holder and sub.bank.account_holder_name:
                s = similarity(holder, sub.bank.account_holder_name)
                if s >= t["name_pass"]:
                    checks.append(ok(f"{label}: account holder", f"'{holder}' matches the form (similarity {s})"))
                else:
                    checks.append(fail(f"{label}: account holder", f"letter says '{holder}', form says '{sub.bank.account_holder_name}' (similarity {s})",
                                       "DOC_HOLDER_MISMATCH",
                                       detail=f"The account holder on your bank letter ('{holder}') does not match the name you entered ('{sub.bank.account_holder_name}')."))
            else:
                checks.append(info(f"{label}: account holder", "no account holder printed or none on the form; not compared"))
    return checks
