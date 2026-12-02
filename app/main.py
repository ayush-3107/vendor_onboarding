import asyncio
import hmac
import json
from contextlib import asynccontextmanager

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from app import config, db, runner, uploads
from app.pipeline import STAGES
from app.ratelimit import SlidingWindowLimiter
from app.schemas import SubmissionRequest


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init()
    uploads.prune()
    yield


LIMITERS = {
    "submissions": (SlidingWindowLimiter(config.RATE_SUBMISSIONS_PER_HOUR), SlidingWindowLimiter(config.GLOBAL_SUBMISSIONS_PER_HOUR)),
    "uploads": (SlidingWindowLimiter(config.RATE_UPLOADS_PER_HOUR), SlidingWindowLimiter(config.GLOBAL_UPLOADS_PER_HOUR)),
}


def client_ip(request: Request) -> str:
    """Behind a proxy the visitor address arrives in X-Forwarded-For. It can be spoofed, which is why a
    global limit sits behind the per-visitor one and bounds total Gemini use no matter what."""
    xff = request.headers.get("x-forwarded-for")
    if xff:
        return xff.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def enforce(request: Request, bucket: str) -> None:
    per_ip, overall = LIMITERS[bucket]
    for limiter, key, who in ((per_ip, client_ip(request), "from your address"), (overall, "*", "on this demo server")):
        allowed, retry = limiter.allow(key)
        if not allowed:
            mins = max(1, round(retry / 60))
            raise HTTPException(429, f"Too many {bucket} {who} right now. Please try again in about {mins} min.",
                                headers={"Retry-After": str(retry)})


app = FastAPI(title="Vendor onboarding", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=config.STATIC_DIR), name="static")


@app.get("/")
def index():
    return FileResponse(config.STATIC_DIR / "index.html")


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return Response(status_code=204)


@app.api_route("/api/health", methods=["GET", "HEAD"])  # HEAD: uptime monitors probe with it
def health():
    llm = runner.llm()
    return {
        "ok": True, "gemini": llm.available, "model": llm.model,
        "features": ["uploads", "documents"],  # the UI checks this to detect an out-of-date server
        "reset_enabled": config.ENABLE_RESET, "reset_needs_token": bool(config.RESET_TOKEN),
        "stages": [{"key": k, "title": t} for k, t in STAGES],
    }


# ---- submissions & runs --------------------------------------------------------------------
@app.post("/api/submissions")
def submit(req: SubmissionRequest, request: Request):
    enforce(request, "submissions")
    try:
        run_id, vendor_id = runner.start_run(req.payload, req.vendor_id)
    except KeyError:
        raise HTTPException(404, "Unknown vendor_id")
    return {"run_id": run_id, "vendor_id": vendor_id}


@app.get("/api/runs")
def runs(outcome: str | None = None):
    return db.list_runs(outcome=outcome.upper() if outcome else None)


@app.get("/api/runs/{run_id}")
def run_detail(run_id: str):
    r = db.get_run(run_id)
    if not r:
        raise HTTPException(404, "Run not found")
    return r


@app.get("/api/runs/{run_id}/stream")
async def run_stream(run_id: str):
    if not db.get_run(run_id):
        raise HTTPException(404, "Run not found")

    async def gen():
        last = 0
        while True:
            run = db.get_run(run_id)  # read status BEFORE fetching events so nothing is missed
            events = db.events_after(run_id, last)
            for e in events:
                last = e["id"]
                payload = {"id": e["id"], "type": e["type"], "stage": e["stage"], "ts": e["ts"], **e["data"]}
                yield f"id: {e['id']}\ndata: {json.dumps(payload)}\n\n"
            if run["status"] != "RUNNING" and not events:
                yield "event: end\ndata: {}\n\n"
                return
            await asyncio.sleep(0.12)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ---- uploads -------------------------------------------------------------------------------
@app.post("/api/uploads")
async def upload(request: Request, file: UploadFile = File(...)):
    enforce(request, "uploads")
    data = await file.read(config.MAX_UPLOAD_MB * 1024 * 1024 + 1)
    try:
        return uploads.save(data, file.filename)
    except uploads.UploadError as e:
        raise HTTPException(400, str(e))


# ---- vendors, stats, samples ---------------------------------------------------------------
@app.get("/api/vendors")
def vendors():
    return db.list_vendors()


@app.get("/api/vendors/{vendor_id}")
def vendor_detail(vendor_id: str):
    v = db.get_vendor(vendor_id)
    if not v:
        raise HTTPException(404, "Vendor not found")
    v["payload"] = json.loads(v["payload"]) if v.get("payload") else None
    return {"vendor": v, "runs": db.list_runs(vendor_id=vendor_id), "outbox": db.vendor_outbox(vendor_id)}


@app.get("/api/stats")
def stats():
    return db.stats()


def _samples() -> list[dict]:
    out = []
    for p in sorted(config.FIXTURES_DIR.glob("*.json")):
        d = json.loads(p.read_text())
        out.append({"key": p.stem, **d})
    return out


@app.get("/api/samples")
def samples():
    return [{**{k: s[k] for k in ("key", "name", "description", "expected")}, "requires_gemini": s.get("requires_gemini", False)} for s in _samples()]


def _materialize(sample: dict) -> dict:
    """Samples may reference files in fixtures/docs by name. Copy them into the upload store so the sample
    behaves exactly like a vendor who attached real files."""
    files = []
    for f in sample["payload"].get("files", []):
        src = config.SAMPLE_DOCS_DIR / f["sample_file"]
        if not src.exists():
            raise HTTPException(500, f"Sample document '{f['sample_file']}' is missing. Copy the fixtures/docs folder next to fixtures/*.json.")
        saved = uploads.save(src.read_bytes(), src.name)
        files.append({"file_id": saved["file_id"], "filename": saved["filename"], "declared_type": f["declared_type"]})
    sample["payload"]["files"] = files
    return sample


@app.get("/api/samples/{key}")
def sample(key: str, request: Request):
    for s in _samples():
        if s["key"] == key:
            if s["payload"].get("files"):
                enforce(request, "uploads")  # loading a sample copies its documents into the upload store
            return _materialize(s)
    raise HTTPException(404, "Unknown sample")


@app.post("/api/demo/reset")
def reset(request: Request):
    if not config.ENABLE_RESET:
        raise HTTPException(403, "Resetting demo data is disabled on this server.")
    if config.RESET_TOKEN and not hmac.compare_digest(request.headers.get("x-reset-token", ""), config.RESET_TOKEN):
        raise HTTPException(401, "Wrong or missing reset token.")
    db.reset()
    return {"ok": True}