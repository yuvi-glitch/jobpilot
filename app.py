"""Jobpilot personal server. Keep the listener on loopback."""
import gzip
import json
import os
from pathlib import Path
from contextlib import asynccontextmanager
from typing import Literal
from uuid import uuid4
import re
import sqlite3
import socket
from threading import Lock, RLock, Event, Thread
import time
import webbrowser
import sys

from fastapi import FastAPI, HTTPException, UploadFile, Form
from fastapi.exceptions import RequestValidationError
from starlette.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StrictBool, ValidationError, field_validator, model_validator
import uvicorn
import sources
import global_search
import job_connectors
import search_rules
import source_registry
import portal_jobs
import agent
import codex_bridge
import local_security
import resume_search
import resume_tools

PORT=8741
HOME_URL=f"http://127.0.0.1:{PORT}/"


def claim_listener():
    """Reserve the port before opening or recovering application records."""
    handle=socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        handle.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    try:
        handle.bind(("127.0.0.1",PORT))
    except OSError:
        handle.close()
        from http.client import HTTPConnection, HTTPException as ProtocolError
        connection=HTTPConnection("127.0.0.1",PORT,timeout=2)
        try:
            connection.request("GET","/")
            page=connection.getresponse()
            if page.status==200 and b'<title>Jobpilot ' in page.read(8192):
                if not os.environ.get("JOBPILOT_TEST"):
                    webbrowser.open(HOME_URL)
                raise SystemExit(0)
        except (OSError,ProtocolError):
            pass
        finally:
            connection.close()
        raise SystemExit("Jobpilot could not start. Check whether port 8741 is already in use.")
    return handle


if __name__=="__main__":
    listener=claim_listener()

ROOT=Path(__file__).resolve().parent
DATA=Path(os.environ.get('JOBPILOT_DATA',ROOT/'private'))
DATA.mkdir(parents=True,exist_ok=True)
ALERTS=DATA/'job-alerts'
ALERTS.mkdir(exist_ok=True)

def warm_tls():
    # Preload local trust roots without contacting a provider or delaying the UI.
    try:
        job_connectors.tls_context()
    except (OSError, ValueError, RuntimeError):
        pass  # Live requests will retry and report the provider error.

@asynccontextmanager
async def lifespan(_app):
    stopped = Event()
    Thread(target=warm_tls, daemon=True).start()
    worker = Thread(target=alert_worker, args=(stopped,), daemon=True)
    worker.start()
    try:
        yield
    finally:
        stopped.set()

app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None,lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=2048, compresslevel=2)
app.add_middleware(local_security.LocalRequests, port=PORT)

@app.exception_handler(RequestValidationError)
async def invalid_request(request, exc):
    details = [{"loc":list(error["loc"]), "msg":error["msg"]} for error in exc.errors()[:8]]
    return JSONResponse({"detail":details}, status_code=422)

db_path=DATA/'local.db'
existing_db=db_path.is_file()
db=sqlite3.connect(db_path,check_same_thread=False)
db.execute('CREATE TABLE IF NOT EXISTS store(k TEXT PRIMARY KEY, value BLOB)')
lock=Lock()
profile_lock = RLock()
tracking_lock = RLock()

def put_many(values):
    records = [(key, local_security.protect(key, value)) for key,value in values.items()]
    with lock, db:
        db.executemany("REPLACE INTO store VALUES(?,?)", records)

def get(k,d=None):
    with lock:r=db.execute('SELECT value FROM store WHERE k=?',(k,)).fetchone()
    return local_security.unprotect(k,r[0]) if r else d

def save(k,v):
    put_many({k:json.dumps(v, ensure_ascii=False, separators=(",",":"), allow_nan=False)})

def read(k,d):
    value = get(k)
    return json.loads(value) if value is not None else d

def initialize_store():
    old = {}
    if existing_db and sys.platform == "win32":
        for key in local_security.PROTECTED_KEYS:
            row = db.execute("SELECT value FROM store WHERE k=?", (key,)).fetchone()
            if row and not (isinstance(row[0],bytes) and row[0].startswith(local_security.PREFIX)):
                old[key] = row[0]
    needs_version = not read("global-search-version", 0)
    if existing_db and (old or needs_version):
        backup_dir = DATA / "backups"
        backup_dir.mkdir(exist_ok=True)
        backup_path = backup_dir / ("before-upgrade-"+time.strftime("%Y%m%d-%H%M%S")+"-"+uuid4().hex[:8]+".db")
        backup = sqlite3.connect(backup_path)
        try:
            db.backup(backup)
        finally:
            backup.close()
    if old or needs_version:
        put_many({**old, "global-search-version":"1"})

initialize_store()

Eligibility = Literal["", "yes", "no", "conditional", "unknown"]

class Query(BaseModel):
    role: str = Field(min_length=1, max_length=500)
    location: str = Field("", max_length=100)
    scope: Literal["worldwide", "india", "international", "countries", "remote_worldwide", "remote_india"] = "worldwide"
    countries: list[str] = Field(default_factory=list, max_length=249)
    years: float | None = Field(None, ge=0, le=70)
    salary: float | None = Field(None, ge=0, le=1e10)
    currency: str = Field("INR", pattern=r"^[A-Z]{3}$")
    unknown: bool = True
    unknown_location: bool = False
    unknown_eligibility: bool = False
    sponsorship: Eligibility = ""
    relocation: Eligibility = ""
    remote_worldwide: Eligibility = ""
    remote_india: Eligibility = ""
    early_career: bool = False
    resume_only: StrictBool = False
    cached_only: StrictBool = False
    resume_version: str = Field("",max_length=64)
    mode: str = Field("", max_length=30)
    source: str = Field("", max_length=140)
    days: int = Field(0, ge=0, le=730)
    min_match: int = Field(0, ge=0, le=100)

    @field_validator("countries")
    @classmethod
    def iso_countries(cls, values):
        codes = [search_rules.country_code(v) for v in values]
        if not all(codes):
            raise ValueError("Choose a country or use its ISO code")
        return list(dict.fromkeys(codes))

    @model_validator(mode="after")
    def validate_scope(self):
        if self.scope == "countries" and not self.countries:
            raise ValueError("Select at least one country")
        return self

last = read("results", None)
if last is None:
    with gzip.open(ROOT/"initial.json.gz","rt",encoding="utf8") as file:
        stamp, initial = json.load(file)
    suggested = global_search.local_profile(read)
    default = Query(role=", ".join(suggested.get("roles") or ["Data Engineer"])[:500]).model_dump()
    last = dict(query=default,jobs=initial,stamp=stamp,report=[],sample=True)
if last.get("sample"):
    for item in last["jobs"]:
        item["sample"] = True
last["jobs"] = [j for j in last["jobs"] if not j.get("expiry") or j["expiry"] > time.time()]
saved=read('saved',{})
apps=read('applications',{})
for a in apps.values():
    if a['status'] in ['Queued','Filling','Submitting']:
        a.update(status='Review',note='Interrupted. Verify receipt before retrying.')
save('applications',apps)
jobs={j['id']:j for j in [*last['jobs'],*saved.values(),*(a['job'] for a in apps.values())]}
progress={'done':0,'total':0,'running':False}
searchlock=Lock()
batchlock=Lock()
stop=Event()

def public(j):
    card = {k:v for k,v in j.items() if k != "body"}
    card["apply"] = "" if j.get("sample") else agent.application_target(j)
    return card

def listing(r):
    now=time.time()
    data = {k:v for k,v in r.items() if k not in ("coverage", "jobs")}
    data["jobs"] = [public(j) for j in r["jobs"] if not j.get("expiry") or j["expiry"] > now]
    return data

def saved_searches(values=None):
    if values is None:
        values = read("saved-searches", {})
    return {key:{k:v for k,v in row.items() if k != "state"} for key,row in values.items()}

def history():
    with tracking_lock:
        return {k:dict(a,job=public(a["job"])) for k,a in apps.items()}
@app.get('/')
def home():return FileResponse(ROOT/'web/index.html')
app.mount('/web',StaticFiles(directory=ROOT/'web'),name='web')

@app.get('/api/state')
def state():
    with profile_lock:
        profile_data = read("profile", {})
        resume_info = read("resume-info", {})
    return JSONResponse(dict(last=listing(last),saved=[public(j) for j in list(saved.values())],apps=history(),
        profile=profile_data,resumeInfo=resume_info,boards=read('boards',[]),running=batchlock.locked(),
        searchProfile=global_search.local_profile(read), savedSearches=saved_searches(),
        alerts=read('local-notices',[]), exchangeRates=read('enable-fx',False),
        countries=[{'code': c, 'name': search_rules.COUNTRIES[c][1]} for c in
            search_rules.PRIORITY+sorted(set(search_rules.COUNTRIES)-set(search_rules.PRIORITY),
                                        key=lambda c: search_rules.COUNTRIES[c][1])],
        cities=search_rules.CITIES,
        importCount=len(recent_imports()),boardCount=len(sources.boards()),brands=[p.stem for p in (ROOT/'web/icons').glob('*.svg')]))
@app.get('/api/jobs/{key}')
def job(key:str):
    if key not in jobs:raise HTTPException(404,'Refresh your jobs.')
    return jobs[key]

@app.get('/api/codex')
def codex_status():
    ready,message=codex_bridge.status()
    return dict(ready=ready,message=message)

@app.post('/api/codex/test')
def test_codex():
    ready,message=codex_bridge.status()
    if not ready:return dict(ready=False,message=message)
    answers,note=codex_bridge.draft({'company':'Example','role':'Test engineer'},
        'I built an automated test suite for a calculator.',{0:'Describe a project you built.'},Event())
    return dict(ready=bool(answers),message='Sample response received. Codex is working.' if answers else note)
@app.post("/api/save/{key}")
def bookmark(key:str):
    with tracking_lock:
        if key not in jobs:
            raise HTTPException(404,"Job unavailable")
        revised = dict(saved)
        if key in revised:
            revised.pop(key)
        else:
            revised[key] = jobs[key]
        save("saved",revised)
        saved.clear()
        saved.update(revised)
        return key in saved


def read_upload(upload):
    content = upload.file.read(10_000_001)
    if len(content) > 10_000_000:
        raise HTTPException(413, "Resume must be under 10 MB.")
    name = Path(upload.filename or "").name
    if not name or len(name) > 160:
        raise HTTPException(400, "Choose a resume with a shorter file name.")
    return content, re.sub(r"[^\w. ()-]", "_", name)


def analyze(content, filename, *, allow_scanned=False):
    try:
        return resume_search.parse_resume(content, filename, global_search.local_profile(read))
    except resume_search.NoSearchableText as exc:
        if allow_scanned:
            return {"roles":[], "skills":[], "message":str(exc)}
        raise HTTPException(400,str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400,str(exc)) from exc


def store_attachment(fields, content=None, info=None):
    fields["revision"] = uuid4().hex
    values = {"profile":json.dumps(fields)}
    if content is not None:
        values["resume"] = content
    if info is not None:
        values["resume-info"] = json.dumps(info)
    put_many(values)


@app.post("/api/profile")
def profile(fields: str=Form(), resume: UploadFile | None=None):
    try:
        data = json.loads(fields)
    except (ValueError, RecursionError):
        raise HTTPException(400, "Invalid profile fields.")
    if not isinstance(data,dict):
        raise HTTPException(400, "Invalid profile fields.")
    values = {k:str(data.get(k,"")).strip()[:500] for k in agent.FIELDS}
    if not all(values.get(k) for k in ["first","last","email","phone"]):
        raise HTTPException(400, "Enter your name, email and phone number.")
    values["answers"] = str(data.get("answers",""))[:15000]
    values["notes"] = str(data.get("notes","")).strip()[:5000]
    content = info = None
    if resume and resume.filename:
        content, values["file"] = read_upload(resume)
        info = analyze(content, values["file"], allow_scanned=True)
    with profile_lock:
        old = read("profile",{})
        if data.get("revision","") != old.get("revision",""):
            raise HTTPException(409, "The profile changed in another window. Reload and review it.")
        values.setdefault("file",old.get("file",""))
        store_attachment(values, content, info)
        return dict(values, resumeInfo=info if info is not None else read("resume-info",{}))


class ResumeSelection(BaseModel):
    fingerprint: str = Field(min_length=1, max_length=128)
    revision: str = Field("",max_length=64)
    keywords: list[str] = Field(min_length=1,max_length=100)
    minimum: int = Field(ge=1,le=100)

    @model_validator(mode="after")
    def check_keywords(self):
        terms = {}
        for text in self.keywords:
            word = " ".join(text.split())
            if not word or len(word) > 80 or not any(c.isalnum() for c in word):
                raise ValueError("Use short skill names or phrases.")
            terms.setdefault(word.casefold(),word)
        self.keywords = list(terms.values())
        if self.minimum > len(self.keywords):
            raise ValueError("Choose a minimum within your selected keywords.")
        return self


def resume_document(upload):
    with profile_lock:
        current = read("profile",{})
        if upload and upload.filename:
            content, filename = read_upload(upload)
        else:
            content = get("resume")
            filename = current.get("file")
        if not content or not filename:
            raise HTTPException(400,"Choose a PDF or DOCX resume first.")
        return current, content, filename


@app.post("/api/resume/preview")
def preview_resume(resume: UploadFile | None=None):
    current, content, name = resume_document(resume)
    info = analyze(content,name)
    return dict(info, file=name, revision=current.get("revision",""))


@app.post("/api/resume")
def save_resume(selection: str=Form(), resume: UploadFile | None=None):
    try:
        reviewed = ResumeSelection.model_validate_json(selection)
    except ValidationError as exc:
        raise HTTPException(400,exc.errors()[0]["msg"]) from exc
    current, content, name = resume_document(resume)
    info = analyze(content,name)
    if reviewed.fingerprint != info["fingerprint"]:
        raise HTTPException(409,"The resume changed. Review its keywords again.")
    with profile_lock:
        current = read("profile",{})
        if reviewed.revision != current.get("revision",""):
            raise HTTPException(409,"The saved resume or profile changed. Reload and review it.")
        old = read("resume-info",{})
        info.update(keywords=reviewed.keywords, minimum=reviewed.minimum)
        same = all(old.get(k) == info[k] for k in ("fingerprint","keywords","minimum"))
        info["version"] = old["version"] if same and old.get("version") else uuid4().hex
        current["file"] = name
        store_attachment(current,content if resume else None,info)
    return dict(profile=current,resumeInfo=info)


@app.post("/api/resume/check")
def check_resume(resume: UploadFile | None=None, job_id: str=Form("",max_length=128),
                 description: str=Form("",max_length=30000)):
    """No side effects. The comparison may use a local job or a pasted description."""
    target=None
    if job_id:
        if description.strip():
            raise HTTPException(400,"Choose one job or paste one description.")
        with tracking_lock:
            target=jobs.get(job_id)
        if not target:
            raise HTTPException(404,"That job has changed. Open the posting again.")
    elif description.strip():
        target={"role":"","body":description}
    _,content,name=resume_document(resume)
    try:
        result=resume_tools.review(content,name,job=target,profile=global_search.local_profile(read))
    except ValueError as exc:
        raise HTTPException(400,str(exc)) from exc
    return dict(result,file=name,compared=target is not None)


class ResumeDraft(BaseModel, extra="forbid"):
    name: str = Field("",max_length=160)
    email: str = Field("",max_length=320)
    phone: str = Field("",max_length=80)
    location: str = Field("",max_length=160)
    links: str = Field("",max_length=600)
    title: str = Field("",max_length=160)
    summary: str = Field("",max_length=2400)
    skills: str = Field("",max_length=2000)
    experience: str = Field("",max_length=14000)
    projects: str = Field("",max_length=6000)
    education: str = Field("",max_length=3000)
    certifications: str = Field("",max_length=2000)


class SaveDraft(BaseModel, extra="forbid"):
    revision: str = Field("",max_length=64)
    draft: ResumeDraft


@app.get("/api/resume/draft")
def read_draft():
    return read("resume-draft",{"draft":{},"revision":""})


@app.post("/api/resume/draft")
def write_draft(data: SaveDraft):
    with profile_lock:
        if data.revision != read_draft()["revision"]:
            raise HTTPException(409,"A different tab saved a newer draft. Download your edits before reloading.")
        revision=uuid4().hex
        save("resume-draft",{"draft":data.draft.model_dump(),"revision":revision})
        return {"revision":revision}


@app.post("/api/resume/docx")
def export_docx(draft: ResumeDraft):
    try:
        document=resume_tools.build_docx(draft.model_dump())
    except ValueError as exc:
        raise HTTPException(400,str(exc)) from exc
    return Response(document, media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    headers={"Content-Disposition":'attachment; filename="Resume.docx"'})


@app.post('/api/boards')
def configure(boards:list[str]):
    valid=list(dict.fromkeys(b.strip() for b in boards if b.strip()))
    if len(valid) > 100 or any(not re.fullmatch(r'(gh|lever|ash|sr):[a-zA-Z0-9_-]{1,80}',s) for s in valid):
        raise HTTPException(400,'Use up to 100 board identifiers such as gh:stripe or sr:BoschGroup.')
    save('boards',valid)
    return valid

def source_rows():
    return source_registry.registry(read("custom-sources",[]),read("boards",[]), read("source-enabled",{}),
                                    read("source-history",{}))

@app.get('/api/sources')
def coverage():
    latest = {r["id"]:r for r in last.get("coverage",[])}
    out = []
    for row in source_rows():
        fields = {k:v for k,v in latest.get(row["id"],{}).items() if k in
                  {"status","retrieved","matched","unique","error","notes","attempted","freshness","last_checked"}}
        out.append(dict(row, **fields))
    return out

@app.get('/api/sources.csv')
def download_sources():
    return Response("\ufeff"+source_registry.coverage_csv(coverage()), media_type="text/csv",
                    headers={"Content-Disposition":'attachment; filename="jobpilot-coverage.csv"'})

class CustomSource(BaseModel):
    name: str = Field(min_length=1,max_length=120)
    url: str = Field(min_length=1,max_length=500)
    countries: list[str] = Field(default_factory=list,max_length=249)

@app.post('/api/sources')
def add_source(data: CustomSource):
    try:
        row = source_registry.custom_source(data.name.strip(),data.url.strip(),data.countries)
    except ValueError as exc:
        raise HTTPException(400,str(exc)) from exc
    if not searchlock.acquire(False):
        raise HTTPException(409,"Wait for the current search.")
    try:
        if any(r["id"] == row["id"] for r in source_rows()):
            raise HTTPException(409,"This source is already in the directory.")
        custom = read("custom-sources",[])
        if len(custom) >= 100:
            raise HTTPException(400,"Up to 100 custom sources are supported.")
        save("custom-sources",[*custom,row])
        return row
    finally:
        searchlock.release()

class SourceToggle(BaseModel):
    source_id: str
    enabled: bool

@app.post('/api/source-enabled')
def toggle_source(data: SourceToggle):
    if not searchlock.acquire(False):
        raise HTTPException(409,"Wait for the current search.")
    try:
        row = next((r for r in source_rows() if r["id"] == data.source_id),None)
        if not row or not row.get("connector") or data.enabled and row.get("board") and not row.get("verified") and not row.get("custom"):
            raise HTTPException(400,"Only supported feeds and verified or user-configured boards can be enabled.")
        values = read("source-enabled",{})
        values[data.source_id] = data.enabled
        save("source-enabled",values)
        return True
    finally:
        searchlock.release()

class SearchProfile(BaseModel):
    location: str = Field("",max_length=100)
    years: float | None = Field(None,ge=0,le=70)
    target_min: float | None = Field(None,ge=0,le=70)
    target_max: float | None = Field(None,ge=0,le=70)
    relocation: bool | None = None
    work_modes: list[str] = Field(default_factory=list,max_length=5)
    roles: list[str] = Field(default_factory=list,max_length=30)
    skills: list[str] = Field(default_factory=list,max_length=100)
    certifications: list[str] = Field(default_factory=list,max_length=30)

    @field_validator("roles","skills","certifications","work_modes")
    @classmethod
    def tidy(cls,values):
        return list(dict.fromkeys(v.strip()[:100] for v in values if v.strip()))

    @model_validator(mode="after")
    def years_range(self):
        if self.target_min is not None and self.target_max is not None and self.target_min > self.target_max:
            raise ValueError("Experience minimum must be at most the maximum")
        return self

@app.post('/api/search-profile')
def save_search_profile(profile: SearchProfile):
    values=profile.model_dump()
    save("search-profile",values)
    return values

class FxOptions(BaseModel):
    enabled: bool

@app.post('/api/exchange-rates')
def exchange_rates(options: FxOptions):
    save("enable-fx",options.enabled)
    return options.enabled

def recent_imports():
    cutoff=time.time()-30*86400
    return [j for j in read('portal-imports',[]) if j['imported']>=cutoff]


def local_cards():
    cards={j['url']:j for j in recent_imports()}
    failed=0
    # Only read explicit job alert files in the dedicated local folder.
    if not ALERTS.is_symlink() and not ALERTS.is_junction():
        files=[]
        for path in ALERTS.iterdir():
            try:
                if path.suffix.lower() not in ('.eml','.html','.htm') or path.is_symlink() or path.is_junction() or not path.is_file():continue
                modified=int(path.stat().st_mtime)
                if modified>=time.time()-30*86400:files.append((modified,path))
            except OSError:failed+=1
        for modified,path in sorted(files,reverse=True)[:20]:
            try:
                if path.stat().st_size>6_000_000:failed+=1;continue
                rows=portal_jobs.read_import(path.read_bytes(),path.name)
                if not rows:failed+=1
                for j in rows:
                    if len(cards)>=1000:break
                    cards.setdefault(j['url'],dict(j,imported=modified))
            except Exception:failed+=1
    return list(cards.values()),failed


@app.post('/api/imports')
def import_cards(files:list[UploadFile]):
    if len(files)>10:raise HTTPException(400,'Choose up to 10 files at a time.')
    if not searchlock.acquire(False):raise HTTPException(409,'Wait for the search to finish.')
    try:
        cards={j['url']:j for j in recent_imports()}
        added=set()
        skipped=0
        for file in files:
            try:
                if Path(file.filename or "").suffix.lower() not in (".eml",".htm",".html"):
                    skipped += 1
                    continue
                raw=file.file.read(6_000_001)
                if len(raw)>6_000_000:skipped+=1;continue
                rows=portal_jobs.read_import(raw,file.filename or '')
                if not rows:skipped+=1
                for j in rows:
                    cards[j['url']]=dict(j,imported=int(time.time()))
                    added.add(j['url'])
            except Exception:skipped+=1
        if not added:
            raise HTTPException(400,'No supported job links found. Copy full job cards including linked titles, company and city, or choose an HTML alert under 6 MB.')
        rows=sorted(cards.values(),key=lambda j:-j['imported'])[:500]
        save('portal-imports',rows)
        return dict(count=len(rows),read=len(added),skipped=skipped)
    finally:searchlock.release()


@app.post('/api/imports/clear')
def clear_cards():
    if not searchlock.acquire(False):raise HTTPException(409,'Wait for the search to finish.')
    try:save('portal-imports',[])
    finally:searchlock.release()
    return True


@app.get('/api/progress')
def status():
    latest=progress.copy()
    latest["items"]=[{k:j.get(k) for k in ("role","company","url","location","date","date_kind")}
                     for j in latest["items"][:6]] if latest.get("items") else []
    return latest

def run_search(q, foreground):
    profile = global_search.local_profile(read)
    if q.get("resume_only"):
        info = read("resume-info",{})
        if not info.get("keywords") or info.get("version") != q.get("resume_version"):
            raise HTTPException(409,"Review the current resume keywords before searching.")
        profile = dict(profile,skills=info["keywords"])
        q = dict(q,resume_keywords=info["keywords"],resume_min=info["minimum"])
    records, unreadable = local_cards()
    imports = {}
    for j in records:
        name = j["source"]
        if name == "Indeed":
            from urllib.parse import urlsplit
            host = urlsplit(j["url"]).hostname or ""
            key = "indeed-india" if host.startswith("in.") else "indeed"
        else:
            key = {"LinkedIn":"linkedin","Naukri":"naukri","Job Hai":"job-hai"}.get(name,"local-import")
        imports.setdefault(key,[]).append(j)
    rates = global_search.exchange_rates(read,save,read("enable-fx",False),cached_only=q.get("cached_only",False))

    def progress_update(**update):
        if foreground:
            progress.update(update)

    credentials=job_connectors.credentials(ROOT)
    result = global_search.search(q,read=read,write=save,imports=imports,sheets=unreadable,progress=progress_update,
                                  profile=profile,secrets=credentials,rates=rates)
    result["query"].pop("resume_keywords",None)
    result["query"].pop("resume_min",None)
    return result

@app.post('/api/search')
def search(query:Query):
    global last
    if not sources.plan(query.role):
        raise HTTPException(400,'Enter a job title or keyword.')
    if not searchlock.acquire(False):
        raise HTTPException(409,'Another search is running.')
    try:
        progress.update(done=0,total=0,running=True,items=[])
        result = run_search(query.model_dump(),True)
        with profile_lock:
            if query.resume_only and read("resume-info",{}).get("version") != query.resume_version:
                raise HTTPException(409,"The resume changed during this search. Review and search again.")
            save("results",result)
            with tracking_lock:
                last = result
                jobs.clear()
                jobs.update({j["id"]:j for j in [*saved.values(),*(a["job"] for a in apps.values()),*result["jobs"]]})
        return JSONResponse(listing(result))
    except sqlite3.Error as exc:
        raise HTTPException(503,"Could not save this search. Check free space and try again.") from exc
    finally:
        progress.update(running=False,items=[])
        searchlock.release()

@app.get('/api/notices')
def notices():
    return dict(alerts=read("local-notices",[]),savedSearches=saved_searches())

class SavedSearch(BaseModel):
    name: str = Field(min_length=1,max_length=100)
    query: Query
    hours: Literal[0,3,6,12,24] = 0
    id: str = ""

@app.post('/api/saved-searches')
def save_search(options:SavedSearch):
    if not searchlock.acquire(False):
        raise HTTPException(409,"Wait for the current search.")
    try:
        values=read("saved-searches",{})
        if options.id and options.id not in values:
            raise HTTPException(404,"Saved search unavailable.")
        if not options.id and len(values) >= 30:
            raise HTTPException(400,"Up to 30 saved searches are supported.")
        key=options.id or uuid4().hex
        query=options.query.model_dump()
        query["cached_only"]=False
        old=values.get(key,{})
        state=old.get("state",{}) if old.get("query")==query else {}
        checked=int(time.time())
        if options.hours and not state:
            baseline=last["jobs"] if not last.get("sample") and last["query"]==query else []
            state,_=global_search.new_matches(key,baseline,{},checked,baseline=True)
        values[key]=dict(id=key,name=options.name.strip(),query=query,hours=options.hours,state=state)
        save("saved-searches",values)
        return saved_searches(values)
    finally:
        searchlock.release()


def expire_feeds():
    # Run the large JSON scan at most daily, while the search queue is idle.
    now = int(time.time())
    if now - read("feed-cleanup",0) < 86400:
        return
    with lock,db:
        db.execute("DELETE FROM store WHERE k LIKE 'global-feed/%' AND json_extract(value,'$.stamp') < ?",
                   (now-86400,))
        db.execute("REPLACE INTO store VALUES('feed-cleanup',?)",(str(now),))


def alert_worker(stopped):
    while not stopped.wait(30):
        if not searchlock.acquire(False):
            continue
        try:
            try:
                expire_feeds()
            except sqlite3.Error:
                pass
            values=read("saved-searches",{})
            for key, item in values.items():
                hours=item["hours"]
                if not hours or time.time() < item.get("state",{}).get("checked",0)+3600*hours:
                    continue
                try:
                    query = dict(item["query"],cached_only=False)
                    item["query"] = query
                    if query.get("resume_only"):
                        info = read("resume-info",{})
                        if not info.get("keywords"):
                            continue
                        if query.get("resume_version") != info["version"]:
                            query["resume_version"] = info["version"]
                            item["state"] = {}
                    result=run_search(query,False)
                    if query.get("resume_only") and read("resume-info",{}).get("version") != query["resume_version"]:
                        continue
                    queued = read("local-notices",[])
                    summary=result["summary"]
                    state,new=global_search.new_matches(key,result["jobs"],item.get("state",{}),int(time.time()),
                                                        successful=bool(summary["succeeded"] or result["jobs"]))
                    item["state"]=state
                    # Store the deduplication cursor and notices in a single transaction.
                    with lock,db:
                        for k,v in (("local-notices",(new+queued)[:200]),("saved-searches",values)):
                            db.execute("REPLACE INTO store VALUES(?,?)",(k,json.dumps(v)))
                except Exception as exc:
                    item.setdefault("state",{}).update(checked=int(time.time()),error=type(exc).__name__)
                    save("saved-searches",values)
                break
        finally:
            searchlock.release()

def update(key, status, note):
    with tracking_lock:
        job = apps[key]["job"] if key in apps else jobs[key]
        row = dict(job=job, status=status, note=note, stamp=int(time.time()))
        save("applications", {**apps, key:row})
        apps[key] = row


def run_batch(selected,auto,profile,content,use_codex):
    released = False

    def finished():
        nonlocal released
        if not released:
            released = True
            batchlock.release()

    try:
        agent.run(selected,profile,content,auto,stop,update,finished,use_codex)
    except Exception:
        if not released:
            for job in selected:
                key = job["id"]
                if apps[key]["status"] in ["Queued","Filling","Submitting"]:
                    update(key,"Review","Browser interrupted. Check for a receipt before taking further action.")
    finally:
        finished()


class Selection(BaseModel):
    keys: list[str] = Field(min_length=1,max_length=100)


class Batch(Selection):
    submit: StrictBool = False
    codex: StrictBool = False
    review: str = Field(min_length=32,max_length=32)


reviews = {}


def application_info(selected):
    return [(j["id"], j["company"], j["role"], j["location"], j["url"], j["apply"]) for j in selected]


def application_jobs(keys):
    selected = []
    seen = set()
    retryable = {"Stopped","Failed"}
    for key,row in apps.items():
        if row["status"] not in retryable:
            seen.update(search_rules.identities(row["job"]))
            if target := row["job"].get("apply"):
                seen.add(("target",target.rstrip("/")))
    for key in dict.fromkeys(keys):
        j = jobs.get(key)
        if not j or j.get("sample") or not agent.application_target(j):
            raise HTTPException(409,"Refresh these jobs and select supported application forms only.")
        identifiers = set(search_rules.identities(j))
        identifiers.add(("target",j["apply"].rstrip("/")))
        if (key in apps and apps[key]["status"] not in retryable) or seen.intersection(identifiers):
            raise HTTPException(409,"A selected opening is duplicated or already tracked. Check Applications.")
        seen.update(identifiers)
        selected.append(j.copy())
    return selected


def auto_eligible(job):
    return (job.get("freshness") in ("live","cached") and job.get("source_key","").startswith("board:")
            and 0 <= time.time() - job.get("last_checked",0) <= 86400)


def application_profile():
    profile = read("profile",{})
    if not all(profile.get(k) for k in ("first","last","email","phone","file")):
        raise HTTPException(400,"Add contact details and your resume first.")
    return profile


@app.post("/api/apply/preview")
def review_batch(data:Selection):
    with profile_lock, tracking_lock:
        profile = application_profile()
        selected = application_jobs(data.keys)
        now = time.monotonic()
        for token in list(reviews):
            if reviews[token][0] <= now:
                del reviews[token]
        if len(reviews) >= 24:
            del reviews[next(iter(reviews))]
        review = uuid4().hex
        reviews[review] = (now+300,profile.get("revision"),application_info(selected))
        return dict(review=review,file=profile["file"],revision=profile.get("revision",""),
                    canSubmit=all(auto_eligible(j) for j in selected),
                    targets=[{k:j[k] for k in ("company","role","location","apply")} for j in selected])


@app.post("/api/apply")
def start(data:Batch):
    if not batchlock.acquire(False):
        raise HTTPException(409,"A batch is still running.")
    started = False
    try:
        with profile_lock, tracking_lock:
            review = reviews.pop(data.review,None)
            profile = application_profile()
            selected = application_jobs(data.keys)
            if (not review or time.monotonic() >= review[0] or review[1] != profile.get("revision")
                    or review[2] != application_info(selected)):
                raise HTTPException(409,"Review the selected jobs and current resume again.")
            if data.submit and not all(auto_eligible(j) for j in selected):
                raise HTTPException(409,"Refresh these postings before automatic submission.")
            content = get("resume")
            if not content:
                raise HTTPException(400,"Attach your resume first.")
            if data.codex and not profile.get("notes"):
                raise HTTPException(400,"Add career notes in Profile & resume first.")
        try:
            resume_search.validate_resume(content, profile["file"])
        except ValueError as exc:
            raise HTTPException(400,str(exc)) from exc
        if data.codex:
            ready,message = codex_bridge.status()
            if not ready:
                raise HTTPException(400,message)
        with profile_lock, tracking_lock:
            if (application_profile().get("revision") != review[1]
                    or application_info(application_jobs(data.keys)) != review[2]):
                raise HTTPException(409,"The selection changed. Review the application again.")
            stop.clear()
            queue = {j["id"]:dict(job=j,status="Queued",note="Waiting for the local agent.",
                                  stamp=int(time.time())) for j in selected}
            previous = apps.copy()
            save("applications", {**apps,**queue})
            apps.update(queue)
            worker = Thread(target=run_batch,args=(selected,data.submit,profile,content,data.codex),daemon=True)
            try:
                worker.start()
                started = True
            except RuntimeError:
                save("applications", previous)
                apps.clear()
                apps.update(previous)
                raise HTTPException(503,"Could not start the application browser. Try again.")
        return history()
    finally:
        if not started:
            batchlock.release()


@app.get("/api/history")
def tracker():
    return dict(apps=history(),running=batchlock.locked())


@app.post("/api/stop")
def cancel():
    stop.set()
    return True


@app.post("/api/mark/{key}/{state}")
def mark(key:str,state:str):
    with tracking_lock:
        if key in jobs and key not in apps and state=="Review":
            update(key,state,"Finish on the employer site and update this status manually.")
            return history()
        if (key not in apps or state not in ["Applied","Failed","Interview","Rejected","Review"]
                or apps[key]["status"] in ["Queued","Submitting","Filling"]):
            raise HTTPException(400,"Status unavailable")
        update(key,state,"Updated manually.")
        return history()


if __name__=='__main__':
    if not os.environ.get('JOBPILOT_TEST'):
        from threading import Timer
        Timer(1,webbrowser.open,args=[HOME_URL]).start()
    config=uvicorn.Config(app,host="127.0.0.1",port=PORT,access_log=False,proxy_headers=False,
                          server_header=False,limit_concurrency=64,timeout_keep_alive=5)
    with listener:
        uvicorn.Server(config).run(sockets=[listener])
