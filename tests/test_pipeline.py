"""Every fixture must land on its expected outcome. These double as the demo script."""
import json
import time

import pytest
from fastapi.testclient import TestClient

from app import db, uploads
from app.checks.names import normalize, similarity
from app.llm import DocExtraction, DocType, NameJudgement, NullLLM, Verdict
from app.main import _materialize, app
from app.pipeline import Context, decide, run
from app.schemas import Submission

FIXTURES = sorted((db.config.FIXTURES_DIR).glob("*.json"))


@pytest.fixture(autouse=True)
def fresh_db():
    db.init()
    db.reset()


def evaluate(payload: dict, llm=None, vendors=None):
    ctx = Context(vendors=db.approved_vendors_except(None) if vendors is None else vendors,
                  watchlist=db.load_watchlist(), load_file=uploads.load)
    events = list(run(Submission.model_validate(payload), ctx, llm or NullLLM()))
    decision = next(e for e in events if e["type"] == "decision")
    return decision, events


def load_fixture(key_or_path):
    path = key_or_path if hasattr(key_or_path, "read_text") else db.config.FIXTURES_DIR / f"{key_or_path}.json"
    return _materialize({"key": path.stem, **json.loads(path.read_text())})


@pytest.mark.parametrize("path", FIXTURES, ids=[p.stem for p in FIXTURES])
def test_fixture_outcome(path):
    fx = load_fixture(path)
    decision, _ = evaluate(fx["payload"])  # no Gemini: document-based samples fall back to the form alone
    expected = "APPROVED" if fx.get("requires_gemini") else fx["expected"]
    assert decision["outcome"] == expected, decision["summary"]


class FakeDocReader(NullLLM):
    """Stands in for Gemini's vision call by parsing the (uncompressed) sample PDFs' text."""

    def read_document(self, data, mime, declared_type):
        import re
        strings = re.findall(rb"\((.*?)\) Tj", data)
        txt = [s.decode() for s in strings]
        row = {txt[i]: txt[i + 1] for i in range(len(txt) - 1)}
        title = " ".join(txt[:4]).lower()
        kind = ("tax_certificate" if "gst" in title else "incorporation_certificate" if "incorporation" in title
                else "bank_letter" if "bank" in title else "other")
        return DocExtraction(
            detected_type=DocType(kind), legible=True, legal_name=row.get("Legal name") or row.get("Company name"),
            tax_id=row.get("GSTIN"), account_holder_name=row.get("Account holder"), summary=f"Looks like a {kind}"), "fake-vision"


def test_documents_skipped_without_gemini():
    fx = load_fixture("11_docs_wrong_document")
    _, events = evaluate(fx["payload"])
    notes = [e["message"] for e in events if e["type"] == "check" and e["stage"] == "documents"]
    assert notes and all("not read" in n for n in notes)


def test_document_fixtures_with_vision():
    for key, expected in [("10_docs_consistent", "APPROVED"), ("11_docs_wrong_document", "PENDING"),
                          ("12_docs_other_companys_certificate", "REJECTED")]:
        d, _ = evaluate(load_fixture(key)["payload"], FakeDocReader())
        assert d["outcome"] == expected, (key, d["summary"])
    codes = lambda k: {r["code"] for r in evaluate(load_fixture(k)["payload"], FakeDocReader())[0]["reasons"]}
    assert codes("11_docs_wrong_document") == {"WRONG_DOCUMENT"}
    assert {"DOC_NAME_MISMATCH", "DOC_TAX_ID_MISMATCH", "COMBINED_RED_FLAGS"} <= codes("12_docs_other_companys_certificate")


def test_unreadable_document_is_soft():
    class Blurry(FakeDocReader):
        def read_document(self, data, mime, declared_type):
            return DocExtraction(detected_type=DocType.other, legible=False, summary="blurry scan"), "fake-vision"

    d, _ = evaluate(load_fixture("10_docs_consistent")["payload"], Blurry())
    assert d["outcome"] == "PENDING" and {r["code"] for r in d["reasons"]} == {"DOCUMENT_UNREADABLE"}


def test_vendor_email_quotes_wrong_document():
    _, events = evaluate(load_fixture("11_docs_wrong_document")["payload"], FakeDocReader())
    body = next(e for e in events if e["type"] == "email")["body"]
    assert "Bank confirmation letter" in body


def test_upload_endpoint_validates_content():
    with TestClient(app) as client:
        pdf = (db.config.SAMPLE_DOCS_DIR / "meridian_gst_certificate.pdf").read_bytes()
        ok_ = client.post("/api/uploads", files={"file": ("cert.pdf", pdf, "application/pdf")})
        assert ok_.status_code == 200 and ok_.json()["mime"] == "application/pdf"
        bad = client.post("/api/uploads", files={"file": ("evil.pdf", b"not really a pdf", "application/pdf")})
        assert bad.status_code == 400
        assert uploads.load("../../etc/passwd") is None and uploads.load("F-" + "0" * 12) is None


def test_name_normalization_ignores_legal_form():
    assert normalize("Acme Pvt. Ltd.") == normalize("ACME PRIVATE LIMITED")
    assert similarity("Kavya Components Pvt Ltd", "KAVYA COMPONENTS PRIVATE LIMITED") == 100.0


def test_expected_reason_codes():
    def codes(key):
        fx = json.loads((db.config.FIXTURES_DIR / f"{key}.json").read_text())
        d, _ = evaluate(fx["payload"])
        return {r["code"] for r in d["reasons"]}

    assert {"MISSING_FIELD", "MISSING_DOCUMENT"} <= codes("02_pending_missing_docs")
    assert codes("03_pending_name_mismatch") == {"NAME_MISMATCH_BANK"}
    assert codes("04_pending_tax_id_format") == {"TAX_ID_INVALID"}
    assert codes("05_rejected_duplicate_bank") == {"DUPLICATE_BANK_ACCOUNT"}
    assert codes("06_pending_bank_country") == {"BANK_COUNTRY_MISMATCH"}
    assert {"NAME_MISMATCH_BANK", "TAX_ID_INVALID", "COMBINED_RED_FLAGS"} <= codes("07_rejected_combined_flags")
    assert codes("08_gray_name_variant") == {"NAME_AMBIGUOUS_UNRESOLVED"}
    assert "WATCHLIST_HIT" in codes("09_rejected_watchlist")


def test_gray_band_uses_llm_verdict():
    class Same(NullLLM):
        def judge_names(self, c, h, country):
            return NameJudgement(verdict=Verdict.SAME_ENTITY, rationale="Trading name of the same company."), "stub"

    class Different(Same):
        def judge_names(self, c, h, country):
            return NameJudgement(verdict=Verdict.DIFFERENT_ENTITY, rationale="Looks like a separate entity."), "stub"

    payload = json.loads((db.config.FIXTURES_DIR / "08_gray_name_variant.json").read_text())["payload"]
    assert evaluate(payload, Same())[0]["outcome"] == "APPROVED"
    d = evaluate(payload, Different())[0]
    assert d["outcome"] == "PENDING" and {r["code"] for r in d["reasons"]} == {"NAME_MISMATCH_BANK"}


def test_rejection_email_does_not_leak_fraud_logic():
    payload = json.loads((db.config.FIXTURES_DIR / "05_rejected_duplicate_bank.json").read_text())["payload"]
    _, events = evaluate(payload)
    email = next(e for e in events if e["type"] == "email")
    text = (email["subject"] + email["body"]).lower()
    assert "globex" not in text and "duplicate" not in text and "bank account" not in text


def test_pending_email_lists_exact_items():
    payload = json.loads((db.config.FIXTURES_DIR / "04_pending_tax_id_format.json").read_text())["payload"]
    _, events = evaluate(payload)
    body = next(e for e in events if e["type"] == "email")["body"]
    assert "NN-NNNNNNN" in body


def test_near_duplicate_name_is_soft():
    payload = json.loads((db.config.FIXTURES_DIR / "01_approved_clean.json").read_text())["payload"]
    payload["company_name"] = "Globex Supplies Private Limited"
    payload["bank"]["account_holder_name"] = "Globex Supplies Private Limited"
    d, _ = evaluate(payload)
    assert d["outcome"] == "PENDING" and "NEAR_DUPLICATE_NAME" in {r["code"] for r in d["reasons"]}


def test_decide_precedence():
    soft = {"code": "MISSING_FIELD", "severity": "soft", "message": "", "title": "", "vendor_visible": True, "action": ""}
    hard = {**soft, "code": "WATCHLIST_HIT", "severity": "hard"}
    assert decide([])[0] == "APPROVED"
    assert decide([soft])[0] == "PENDING"
    assert decide([soft, hard])[0] == "REJECTED"


# ---- API end to end, including the resubmission loop ------------------------------------------
def wait_done(client, run_id, timeout=10):
    t0 = time.time()
    while time.time() - t0 < timeout:
        r = client.get(f"/api/runs/{run_id}").json()
        if r["status"] != "RUNNING":
            return r
        time.sleep(0.05)
    raise AssertionError("run did not finish")


def test_api_resubmission_flow():
    with TestClient(app) as client:
        pending = json.loads((db.config.FIXTURES_DIR / "02_pending_missing_docs.json").read_text())["payload"]
        r = client.post("/api/submissions", json={"payload": pending}).json()
        first = wait_done(client, r["run_id"])
        assert first["outcome"] == "PENDING" and first["attempt"] == 1

        # Vendor replies with the missing pieces; same vendor id, attempt 2, own record not seen as a duplicate.
        pending["address"]["city"] = "Bengaluru"
        pending["documents"] = ["tax_certificate", "incorporation_certificate", "bank_letter"]
        r2 = client.post("/api/submissions", json={"payload": pending, "vendor_id": r["vendor_id"]}).json()
        second = wait_done(client, r2["run_id"])
        assert second["outcome"] == "APPROVED" and second["attempt"] == 2

        detail = client.get(f"/api/vendors/{r['vendor_id']}").json()
        assert detail["vendor"]["status"] == "APPROVED"
        assert len(detail["runs"]) == 2 and len(detail["outbox"]) == 2


def test_api_stream_replays_all_events():
    with TestClient(app) as client:
        payload = json.loads((db.config.FIXTURES_DIR / "01_approved_clean.json").read_text())["payload"]
        r = client.post("/api/submissions", json={"payload": payload}).json()
        wait_done(client, r["run_id"])
        body = client.get(f"/api/runs/{r['run_id']}/stream").text
        assert body.count("event: end") == 1
        types = [json.loads(line[6:])["type"] for line in body.splitlines() if line.startswith("data: ") and line != "data: {}"]
        assert types[0] == "stage_start" and "decision" in types and "email" in types and types[-1] == "done"


def test_resubmitting_same_approved_vendor_flags_already_onboarded():
    with TestClient(app) as client:
        payload = json.loads((db.config.FIXTURES_DIR / "01_approved_clean.json").read_text())["payload"]
        a = wait_done(client, client.post("/api/submissions", json={"payload": payload}).json()["run_id"])
        assert a["outcome"] == "APPROVED"
        b = wait_done(client, client.post("/api/submissions", json={"payload": payload}).json()["run_id"])
        assert "ALREADY_ONBOARDED" in {r["code"] for r in b["reasons"]}


# ---- Gemini retry / fallback behaviour (fake client, no network) ----------------------------------
def _fake_gemini(script):
    """script: list of exceptions or values consumed one per generate_content call."""
    from types import SimpleNamespace

    from app.llm import GeminiLLM

    calls = []

    def generate_content(model, contents, config):
        calls.append(model)
        item = script.pop(0)
        if isinstance(item, Exception):
            raise item
        return SimpleNamespace(parsed=item, text="")

    g = object.__new__(GeminiLLM)
    g._types = SimpleNamespace(GenerateContentConfig=lambda **kw: kw)
    g._client = SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
    g.model = "primary"
    g._mode = {}
    return g, calls


def test_gemini_retries_503_then_succeeds(monkeypatch):
    from app import config

    monkeypatch.setattr(config, "GEMINI_MODEL", "primary")
    monkeypatch.setattr(config, "GEMINI_FALLBACK_MODEL", "fallback")
    monkeypatch.setattr(config, "GEMINI_RETRY_DELAY_S", 0)
    ok_ = NameJudgement(verdict=Verdict.SAME_ENTITY, rationale="same")
    g, calls = _fake_gemini([RuntimeError("503 UNAVAILABLE high demand"), RuntimeError("503 UNAVAILABLE"), ok_])
    res, note = g.judge_names("A", "B", "IN")
    assert res == ok_ and note == "primary" and calls == ["primary"] * 3


def test_gemini_falls_back_when_primary_keeps_overloaded(monkeypatch):
    from app import config

    monkeypatch.setattr(config, "GEMINI_MODEL", "primary")
    monkeypatch.setattr(config, "GEMINI_FALLBACK_MODEL", "fallback")
    monkeypatch.setattr(config, "GEMINI_RETRIES", 1)
    monkeypatch.setattr(config, "GEMINI_RETRY_DELAY_S", 0)
    ok_ = NameJudgement(verdict=Verdict.DIFFERENT_ENTITY, rationale="different")
    g, calls = _fake_gemini([RuntimeError("503 UNAVAILABLE"), RuntimeError("503 UNAVAILABLE"), ok_])
    res, note = g.judge_names("A", "B", "IN")
    assert res == ok_ and note == "fallback" and calls == ["primary", "primary", "fallback"]


def test_gemini_permanent_error_skips_retries(monkeypatch):
    from app import config

    monkeypatch.setattr(config, "GEMINI_MODEL", "primary")
    monkeypatch.setattr(config, "GEMINI_FALLBACK_MODEL", "fallback")
    monkeypatch.setattr(config, "GEMINI_RETRY_DELAY_S", 0)
    ok_ = NameJudgement(verdict=Verdict.UNCERTAIN, rationale="unsure")
    g, calls = _fake_gemini([RuntimeError("404 NOT_FOUND model no longer available"), ok_])
    res, note = g.judge_names("A", "B", "IN")
    assert res == ok_ and calls == ["primary", "fallback"]  # no pointless retries on a 404


def test_gemini_steps_down_request_shape_when_endpoint_is_strict(monkeypatch):
    """Endpoint on api version v1: rejects system instructions, then JSON mode. Must end in plain-text JSON."""
    from types import SimpleNamespace

    from app import config
    from app.llm import GeminiLLM

    monkeypatch.setattr(config, "GEMINI_MODEL", "primary")
    monkeypatch.setattr(config, "GEMINI_FALLBACK_MODEL", "fallback")
    monkeypatch.setattr(config, "GEMINI_RETRIES", 0)  # the fix must not depend on spare retries
    seen = []

    def generate_content(model, contents, config):
        seen.append((model, sorted(config), contents))
        if "system_instruction" in config:
            raise RuntimeError("400 INVALID_ARGUMENT. Developer instruction is not enabled for api version v1.")
        if "response_mime_type" in config:
            raise RuntimeError("400 INVALID_ARGUMENT. JSON mode is not enabled for api version v1.")
        return SimpleNamespace(parsed=None, text='```json\n{"verdict": "SAME_ENTITY", "rationale": "same"}\n```')

    g = object.__new__(GeminiLLM)
    g._types = SimpleNamespace(GenerateContentConfig=lambda **kw: kw)
    g._client = SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
    g.model, g._mode = "primary", {}

    res, note = g.judge_names("A", "B", "IN")
    assert res.verdict == Verdict.SAME_ENTITY and note == "primary"
    assert [len(c) for _, c, _ in seen] == [3, 2, 0]  # full -> folded -> plain
    assert "JSON schema" in seen[2][2] and "INSTRUCTIONS" in seen[2][2]
    g.judge_names("A", "B", "IN")  # remembered: goes straight to the plain form
    assert len(seen) == 4 and seen[3][1] == []
    assert GeminiLLM._fold_system(["part", "prompt"], "sys")[1:] == ["part", "prompt"]


def test_gemini_client_pins_api_version(monkeypatch):
    from app import config

    assert config.GEMINI_API_VERSION == "v1beta"


def test_gemini_all_models_fail_degrades_to_none(monkeypatch):
    from app import config

    monkeypatch.setattr(config, "GEMINI_MODEL", "primary")
    monkeypatch.setattr(config, "GEMINI_FALLBACK_MODEL", "fallback")
    monkeypatch.setattr(config, "GEMINI_RETRIES", 0)
    g, _ = _fake_gemini([RuntimeError("503 UNAVAILABLE"), RuntimeError("404 NOT_FOUND")])
    res, note = g.judge_names("A", "B", "IN")
    assert res is None and "fallback" in note and "404" in note


# ---- public-link protections ---------------------------------------------------------------------
def test_sliding_window_limiter_blocks_then_recovers():
    from app.ratelimit import SlidingWindowLimiter

    t = [0.0]
    lim = SlidingWindowLimiter(2, window_s=100, clock=lambda: t[0])
    assert lim.allow("a")[0] and lim.allow("a")[0]
    ok_, retry = lim.allow("a")
    assert not ok_ and 1 <= retry <= 100
    assert lim.allow("b")[0]            # other visitors are unaffected
    t[0] = 101
    assert lim.allow("a")[0]            # window passed
    assert SlidingWindowLimiter(0).allow("x") == (True, 0)  # 0 disables


def test_api_returns_429_when_limit_hit(monkeypatch):
    import app.main as m
    from app.ratelimit import SlidingWindowLimiter

    monkeypatch.setitem(m.LIMITERS, "submissions", (SlidingWindowLimiter(1), SlidingWindowLimiter(100)))
    payload = json.loads((db.config.FIXTURES_DIR / "01_approved_clean.json").read_text())["payload"]
    with TestClient(app) as client:
        assert client.post("/api/submissions", json={"payload": payload}).status_code == 200
        r = client.post("/api/submissions", json={"payload": payload})
        assert r.status_code == 429 and "Retry-After" in r.headers and "try again" in r.json()["detail"]


def test_global_limit_applies_even_if_visitor_address_changes(monkeypatch):
    import app.main as m
    from app.ratelimit import SlidingWindowLimiter

    monkeypatch.setitem(m.LIMITERS, "submissions", (SlidingWindowLimiter(100), SlidingWindowLimiter(1)))
    payload = json.loads((db.config.FIXTURES_DIR / "01_approved_clean.json").read_text())["payload"]
    with TestClient(app) as client:
        assert client.post("/api/submissions", json={"payload": payload}, headers={"X-Forwarded-For": "1.1.1.1"}).status_code == 200
        assert client.post("/api/submissions", json={"payload": payload}, headers={"X-Forwarded-For": "2.2.2.2"}).status_code == 429


def test_reset_can_be_disabled_or_token_protected(monkeypatch):
    from app import config

    with TestClient(app) as client:
        monkeypatch.setattr(config, "ENABLE_RESET", False)
        assert client.post("/api/demo/reset").status_code == 403
        assert client.get("/api/health").json()["reset_enabled"] is False

        monkeypatch.setattr(config, "ENABLE_RESET", True)
        monkeypatch.setattr(config, "RESET_TOKEN", "s3cret")
        assert client.get("/api/health").json()["reset_needs_token"] is True
        assert client.post("/api/demo/reset").status_code == 401
        assert client.post("/api/demo/reset", headers={"X-Reset-Token": "nope"}).status_code == 401
        assert client.post("/api/demo/reset", headers={"X-Reset-Token": "s3cret"}).status_code == 200


def test_oversized_or_too_many_files_rejected():
    with TestClient(app) as client:
        big = {"company_name": "x" * 25_000}
        assert client.post("/api/submissions", json={"payload": big}).status_code == 422
        many = {"company_name": "A", "files": [{"file_id": "F-" + "0" * 12, "declared_type": "w9"}] * 9}
        assert client.post("/api/submissions", json={"payload": many}).status_code == 422


def test_prune_removes_only_old_uploads():
    import os
    import time

    pdf = (db.config.SAMPLE_DOCS_DIR / "meridian_gst_certificate.pdf").read_bytes()
    old, new = uploads.save(pdf, "old.pdf"), uploads.save(pdf, "new.pdf")
    p = next(db.config.UPLOAD_DIR.glob(old["file_id"] + ".*"))
    os.utime(p, (time.time() - 5 * 3600, time.time() - 5 * 3600))
    assert uploads.prune(max_age_hours=1) == 1
    assert uploads.load(old["file_id"]) is None and uploads.load(new["file_id"]) is not None


# ---- email layout --------------------------------------------------------------------------------
def test_tidy_email_restores_paragraphs_from_a_flat_body():
    from app.llm import tidy_email

    flat = (
        "Dear Dana Wright,Your onboarding is currently on hold. Please address the following items:1. The tax ID "
        "you gave (12-345678) is not a valid EIN for US. Expected an EIN in the form NN-NNNNNNN.2. The file "
        "'ApplicationForm.pdf' looks like an unrecognised document.We will re-run the checks as soon as you "
        "reply.Kind regards,Procurement Team"
    )
    out = tidy_email(flat)
    assert out.startswith("Dear Dana Wright,\n\nYour onboarding")
    assert "\n\n1. The tax ID" in out and "\n2. The file" in out
    assert "\n\nWe will re-run" in out and out.endswith("Kind regards,\nProcurement Team")
    assert "12-345678" in out and "NN-NNNNNNN." in out  # content untouched


def test_tidy_email_leaves_well_formed_body_alone():
    from app.llm import tidy_email

    good = "Dear A,\n\nIntro.\n\n1. One\n2. Two\n\nWe will re-run the checks.\n\nKind regards,\nProcurement Team"
    assert tidy_email(good) == good


def test_health_answers_head_requests_for_uptime_monitors():
    from app.main import app

    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200
        assert client.head("/api/health").status_code == 200