import uuid, logging, base64, html, pathlib
from fastapi import FastAPI, BackgroundTasks, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, HttpUrl
import checks

BASE_DIR = pathlib.Path(__file__).resolve().parent
logging.basicConfig(filename=BASE_DIR / "debug.log", level=logging.INFO)
checks.RUNS.mkdir(exist_ok=True)
RESULTS = {}  # current session only, cleared on restart
ORDER = {"FAIL": 0, "WARNING": 1, "SKIPPED": 2, "PASS": 3}
app = FastAPI()
app.mount("/runs", StaticFiles(directory=checks.RUNS), name="runs")

class Req(BaseModel):
    url: HttpUrl
    production: HttpUrl | None = None
    mobile: bool = False
    headed: bool = False

def job(rid, r):
    def progress(message):
        RESULTS[rid]["current"] = message
    try:
        res = checks.run(rid, str(r.url), str(r.production) if r.production else None, r.mobile, r.headed, progress)
        s = {x["status"] for x in res["results"]}
        res["status"] = "FAIL" if "FAIL" in s else "WARNING" if "WARNING" in s else "PASS" if "PASS" in s else "SKIPPED"
    except Exception as e:
        logging.exception("run %s", rid)
        res = {"status": "ERROR", "error": str(e).splitlines()[0], "results": []}
    res["results"].sort(key=lambda x: ORDER[x["status"]])
    res["current"] = "Completed"
    RESULTS[rid] = res

@app.post("/api/run")
def start(r: Req, bg: BackgroundTasks):
    rid = uuid.uuid4().hex[:10]
    RESULTS[rid] = {"status": "RUNNING", "current": "Queued", "results": []}
    bg.add_task(job, rid, r)
    return {"id": rid}

@app.get("/api/runs/{rid}")
def one(rid: str):
    if rid not in RESULTS:
        raise HTTPException(404)
    return {"id": rid, **RESULTS[rid]}

def img(path):
    f = None
    if path:
        rel = pathlib.PurePosixPath(path).as_posix().lstrip("/")
        if rel.startswith("runs/") and ".." not in pathlib.PurePosixPath(rel).parts:
            f = BASE_DIR / pathlib.Path(*pathlib.PurePosixPath(rel).parts)
    if not f or not f.exists():
        return ""
    return f'<img src="data:image/png;base64,{base64.b64encode(f.read_bytes()).decode()}">'

def menu(nodes):
    if not nodes:
        return ""
    return "<ul>" + "".join(f"<li>{html.escape(n['name'])}{menu(n.get('children'))}</li>" for n in nodes) + "</ul>"

@app.get("/api/runs/{rid}/export")
def export(rid: str):
    r = one(rid)
    e = lambda v: html.escape(str(v or ""))
    rows = "".join(f"<section><h3>{x['status']} · {e(x['name'])}</h3><p>{e(x['actual'])}</p>"
        f"<p>Expected: {e(x['expected'])}<br>URL: {e(x['url'])}<br>Action: {e(x['fix'])}</p>{img(x['screenshot'])}</section>"
        for x in r["results"])
    page = ('<!doctype html><meta charset="utf-8"><title>Validation report</title><style>body{font:14px system-ui;max-width:900px;margin:auto;overflow-wrap:anywhere}img{max-width:100%}</style>'
        f"<h1>{r['status']}</h1><p>{e(r.get('url'))} {e(r.get('production'))}</p><p>{e(r.get('error'))}</p>{rows}"
        f"{menu(r.get('menu'))}{''.join(img(i) for i in r.get('images', []))}")
    return HTMLResponse(page, headers={"Content-Disposition": f'attachment; filename="report-{rid}.html"'})

@app.get("/")
def index():
    return FileResponse(BASE_DIR / "index.html")
