"""Runs the pipeline in a background thread, persisting every event so the SSE stream can replay
and tail it (refresh-safe) and the dashboard can show history."""
import threading
import time

from app import config, db, uploads
from app.checks.risk import bank_key, tax_key
from app.llm import get_llm
from app.pipeline import Context, run as run_pipeline
from app.schemas import Submission

_llm = None


def llm():
    global _llm
    if _llm is None:
        _llm = get_llm()
    return _llm


def reset_llm() -> None:
    global _llm
    _llm = None


def _pause(event: dict) -> float:
    """Pacing so the live run view is watchable. Scaled by STEP_DELAY_SCALE (0 in tests)."""
    t = event["type"]
    base = {"stage_start": 0.35, "stage_end": 0.15, "decision": 0.5, "email": 0.2}.get(t, 0.0)
    if t == "check":
        base = 0.45 if event["status"] == "fail" else 0.12
    return base * config.STEP_DELAY_SCALE


def start_run(sub: Submission, vendor_id: str | None) -> tuple[str, str]:
    payload = sub.model_dump()
    if vendor_id and not db.get_vendor(vendor_id):
        raise KeyError(vendor_id)
    vid = vendor_id or db.create_vendor(payload)
    rid, attempt = db.create_run(vid, payload)
    threading.Thread(target=_execute, args=(rid, vid, sub, attempt), daemon=True).start()
    return rid, vid


def _execute(rid: str, vid: str, sub: Submission, attempt: int) -> None:
    started = time.monotonic()
    outcome, reasons, summary = None, [], ""
    try:
        ctx = Context(vendors=db.approved_vendors_except(vid), watchlist=db.load_watchlist(), attempt=attempt, load_file=uploads.load)
        email = None
        for ev in run_pipeline(sub, ctx, llm()):
            data = {k: v for k, v in ev.items() if k not in ("type", "stage")}
            db.add_event(rid, ev["type"], ev.get("stage"), data)
            if ev["type"] == "decision":
                outcome, reasons, summary = ev["outcome"], ev["reasons"], ev["summary"]
            elif ev["type"] == "email":
                email = ev
            time.sleep(_pause(ev))
        if email:
            db.add_outbox(vid, rid, email["to"], email["subject"], email["body"], email["generated_by"])
        db.update_vendor(
            vid, status=outcome, company_name=sub.company_name, country=sub.country, tax_id=sub.tax_id,
            tax_key=tax_key(sub), bank_key=bank_key(sub), payload=sub.model_dump_json(),
        )
        db.add_event(rid, "done", None, {"outcome": outcome})
        db.finish_run(rid, "DONE", outcome, reasons, summary, int((time.monotonic() - started) * 1000))
    except Exception as e:  # never leave a run stuck in RUNNING
        db.add_event(rid, "error", None, {"message": f"{type(e).__name__}: {e}"})
        db.finish_run(rid, "ERROR", None, [], f"Pipeline error: {e}", int((time.monotonic() - started) * 1000))
