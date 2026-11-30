"""The 7-stage onboarding pipeline as a generator of events.

Pure: no database, no sleeping. The runner persists and paces the events; tests just consume them.
The LLM only extracts judgment (name gray band) and drafts the email. Decisions are code.
"""
from dataclasses import dataclass, field
from typing import Callable, Iterator, Optional

from app.checks.base import Check, info, ok
from app.checks.completeness import completeness_checks
from app.checks.crossref import crossref_checks
from app.checks.documents import document_checks
from app.checks.formats import format_checks
from app.checks.risk import risk_checks
from app.rules import decision_cfg
from app.schemas import Submission

STAGES = [
    ("intake", "Intake"),
    ("completeness", "Completeness"),
    ("format", "Format checks"),
    ("documents", "Document reading"),
    ("crossref", "Cross-reference"),
    ("risk", "Duplicate and risk"),
    ("decision", "Decision"),
    ("notify", "Notify vendor"),
]


@dataclass
class Context:
    vendors: list[dict] = field(default_factory=list)   # other APPROVED vendors
    watchlist: list[str] = field(default_factory=list)
    attempt: int = 1
    load_file: Optional[Callable] = None  # file_id -> (bytes, mime) | None


def _check_event(stage: str, c: Check) -> dict:
    return {"type": "check", "stage": stage, "name": c.name, "status": c.status,
            "message": c.message, "code": c.code, "data": c.data}


def _reason(code: str, message: str, detail: str) -> dict:
    spec = decision_cfg()["reasons"].get(code, {})
    action = spec.get("action", "").replace("{detail}", detail)
    return {
        "code": code,
        "title": spec.get("title", code),
        "severity": spec.get("severity", "soft"),
        "message": message,
        "vendor_visible": spec.get("vendor_visible", True),
        "action": action,
    }


def decide(findings: list[dict]) -> tuple[str, list[dict], list[str]]:
    """Pure decision function. Returns (outcome, reasons, rule-trace lines)."""
    cfg = decision_cfg()
    reasons = list(findings)
    codes = {r["code"] for r in reasons}
    trace: list[str] = []

    for combo in cfg.get("combos", []):
        if set(combo) <= codes and "COMBINED_RED_FLAGS" not in codes:
            reasons.append(_reason("COMBINED_RED_FLAGS", "Combination rule triggered: " + " + ".join(combo), ""))
            codes.add("COMBINED_RED_FLAGS")
            trace.append("Combination rule triggered: " + " + ".join(combo) + " -> escalated to hard")

    hard = [r for r in reasons if r["severity"] == "hard"]
    soft = [r for r in reasons if r["severity"] == "soft"]
    trace.insert(0, f"Hard failures: {len(hard)}; soft failures: {len(soft)}")
    if not any("Combination rule" in t for t in trace):
        trace.append("No combination rules triggered")

    outcome = "REJECTED" if hard else "PENDING" if soft else "APPROVED"
    return outcome, reasons, trace


def _summary(outcome: str, reasons: list[dict], n_checks: int) -> str:
    if outcome == "APPROVED":
        return f"Approved: all {n_checks} checks passed."
    hard = sorted({r["code"] for r in reasons if r["severity"] == "hard"})
    soft = [r for r in reasons if r["severity"] == "soft"]
    if outcome == "REJECTED":
        return f"Rejected on hard failure(s): {', '.join(hard)}."
    return f"Pending: {len(soft)} item(s) need vendor action before approval."


def _template_email(vendor: str, contact: str | None, outcome: str, items: list[str]) -> tuple[str, str]:
    hello = f"Hello {contact}," if contact else "Hello,"
    if outcome == "APPROVED":
        return (
            f"Welcome aboard: {vendor} is approved",
            f"{hello}\n\nGood news: your onboarding is complete and {vendor} has been approved as a vendor.\n\nProcurement Team",
        )
    if outcome == "REJECTED":
        return (
            f"Update on your onboarding: {vendor}",
            f"{hello}\n\nThank you for applying. We were unable to complete verification of {vendor} and cannot "
            "proceed at this time. If you believe this is a mistake, please contact the procurement team.\n\nProcurement Team",
        )
    lines = "\n".join(f"{i}. {t}" for i, t in enumerate(items, 1))
    return (
        f"Action needed to finish onboarding {vendor}",
        f"{hello}\n\nThanks for your submission. Before we can approve {vendor}, we need the following:\n\n{lines}\n\n"
        "Reply with the details and we will re-run our checks right away.\n\nProcurement Team",
    )


def run(payload: Submission, ctx: Context, llm) -> Iterator[dict]:
    findings: list[dict] = []
    total_checks = 0

    def stage(key: str, title: str, checks: list[Check]) -> Iterator[dict]:
        nonlocal total_checks
        yield {"type": "stage_start", "stage": key, "title": title}
        issues = 0
        for c in checks:
            total_checks += c.status != "info"
            yield _check_event(key, c)
            if c.status == "fail":
                issues += 1
                findings.append(_reason(c.code, c.message, c.detail))
        yield {"type": "stage_end", "stage": key, "status": "issues" if issues else "ok", "issues": issues}

    # 1. Intake
    intake = [ok("Submission parsed", f"{payload.company_name or '(no company name)'} - {payload.country or 'no country'}")]
    if ctx.attempt > 1:
        intake.append(info("Resubmission", f"Attempt {ctx.attempt}; the full pipeline re-runs on the updated data"))
    yield from stage("intake", "Intake", intake)

    # 2-5. Checks
    yield from stage("completeness", "Completeness", completeness_checks(payload))
    yield from stage("format", "Format checks", format_checks(payload))
    yield from stage("documents", "Document reading", document_checks(payload, ctx.load_file, llm))
    yield from stage("crossref", "Cross-reference", crossref_checks(payload, llm))
    yield from stage("risk", "Duplicate and risk", risk_checks(payload, ctx.vendors, ctx.watchlist))

    # 6. Decision
    outcome, reasons, trace = decide(findings)
    yield {"type": "stage_start", "stage": "decision", "title": "Decision"}
    for line in trace:
        yield {"type": "check", "stage": "decision", "name": "Rule engine", "status": "info", "message": line,
               "code": None, "data": {}}
    yield {"type": "stage_end", "stage": "decision", "status": "ok" if outcome == "APPROVED" else "issues",
           "issues": len(reasons)}
    yield {"type": "decision", "outcome": outcome, "reasons": reasons, "summary": _summary(outcome, reasons, total_checks)}

    # 7. Notify
    yield {"type": "stage_start", "stage": "notify", "title": "Notify vendor"}
    vendor = payload.company_name or "your company"
    contact = payload.contact.name
    items = [r["action"] for r in reasons if r["vendor_visible"] and r["action"]]
    to = payload.contact.email or "(no contact email on file)"
    draft, note = (None, "")
    if outcome == "PENDING":
        draft, note = llm.draft_email(vendor, contact, outcome, items)
    elif outcome == "REJECTED":
        draft, note = llm.draft_email(vendor, contact, outcome, [])
    if draft:
        subject, body, by = draft.subject, draft.body, note
    else:
        subject, body = _template_email(vendor, contact, outcome, items)
        by = "template" if outcome == "APPROVED" or not note else f"template (Gemini unavailable: {note})"
    yield {"type": "check", "stage": "notify", "name": "Email drafted", "status": "pass",
           "message": f"Drafted by {by}; written to the outbox (not sent)", "code": None, "data": {}}
    yield {"type": "email", "to": to, "subject": subject, "body": body, "generated_by": by}
    yield {"type": "stage_end", "stage": "notify", "status": "ok", "issues": 0}
