from fastapi import FastAPI, HTTPException, Header
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, HttpUrl, EmailStr
from typing import Optional
from datetime import date, datetime, timezone
import sqlite3, os, re, requests, hashlib, secrets, hmac, bcrypt, secrets
from jose import jwt, JWTError
from datetime import timedelta
from bs4 import BeautifulSoup

DB=os.getenv("CLAIM_FINDER_DB","claim_finder.sqlite3")
ADMIN_KEY=os.getenv("CLAIM_FINDER_ADMIN_KEY","change-me-before-deploy")
JWT_SECRET=os.getenv("CLAIM_FINDER_JWT_SECRET","development-only-secret-change-before-deploy")
JWT_ALG="HS256"
app=FastAPI(title="Claim Finder API", version="0.1.0")
app.mount("/static", StaticFiles(directory="static"), name="static")

def db():
    c=sqlite3.connect(DB); c.row_factory=sqlite3.Row
    c.execute("""CREATE TABLE IF NOT EXISTS users(
      id INTEGER PRIMARY KEY, email TEXT UNIQUE NOT NULL, password_hash BLOB NOT NULL,
      created_at TEXT NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS settlements(
      id INTEGER PRIMARY KEY, title TEXT NOT NULL, company TEXT, summary TEXT,
      source_url TEXT NOT NULL, official_claim_url TEXT, deadline TEXT,
      states TEXT DEFAULT '', keywords TEXT DEFAULT '', proof TEXT DEFAULT '',
      status TEXT DEFAULT 'needs_review', source_type TEXT DEFAULT 'class_action',
      verified_at TEXT, created_at TEXT NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS users(
      id INTEGER PRIMARY KEY, email TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL,
      state TEXT DEFAULT 'California', created_at TEXT NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS user_claims(
      user_id INTEGER NOT NULL, settlement_id INTEGER NOT NULL, status TEXT DEFAULT 'saved',
      confirmation TEXT DEFAULT '', notes TEXT DEFAULT '', created_at TEXT NOT NULL,
      PRIMARY KEY(user_id,settlement_id))""")
    c.execute("""CREATE TABLE IF NOT EXISTS sessions(
      token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL, created_at TEXT NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS sources(
      id INTEGER PRIMARY KEY, name TEXT, url TEXT UNIQUE, source_type TEXT,
      active INTEGER DEFAULT 1)""")
    cols=[r[1] for r in c.execute("PRAGMA table_info(sources)").fetchall()]
    if "last_scanned" not in cols: c.execute("ALTER TABLE sources ADD COLUMN last_scanned TEXT")
    if "last_error" not in cols: c.execute("ALTER TABLE sources ADD COLUMN last_error TEXT DEFAULT ''")
    c.execute("""CREATE TABLE IF NOT EXISTS scan_logs(
      id INTEGER PRIMARY KEY, source_id INTEGER, scanned_at TEXT NOT NULL,
      items_found INTEGER DEFAULT 0, items_added INTEGER DEFAULT 0, error TEXT DEFAULT '')""")
    c.commit(); return c

class SettlementIn(BaseModel):
    title:str; company:Optional[str]=None; summary:Optional[str]=None
    source_url:HttpUrl; official_claim_url:Optional[HttpUrl]=None
    deadline:Optional[str]=None; states:Optional[list[str]]=[]
    keywords:Optional[list[str]]=[]; proof:Optional[str]="Check official notice"
    status:Optional[str]="needs_review"; source_type:Optional[str]="class_action"

class MatchIn(BaseModel):
    state:str="California"
    interests:list[str]=[]
    companies:list[str]=[]
    purchases:list[str]=[]

class RegisterIn(BaseModel):
    email:EmailStr
    password:str

class LoginIn(BaseModel):
    email:EmailStr
    password:str

def make_token(email):
    exp=datetime.now(timezone.utc)+timedelta(hours=12)
    return jwt.encode({"sub":email,"exp":exp},JWT_SECRET,algorithm=JWT_ALG)

@app.post("/api/auth/register")
def register(data:RegisterIn):
    if len(data.password)<12: raise HTTPException(400,"Password must be at least 12 characters")
    if JWT_SECRET=="development-only-secret-change-before-deploy":
        # Development warning only; production must set a random secret.
        pass
    hashed=bcrypt.hashpw(data.password.encode(),bcrypt.gensalt())
    c=db()
    try:
        c.execute("INSERT INTO users(email,password_hash,created_at) VALUES(?,?,?)",(data.email.lower(),hashed,datetime.now(timezone.utc).isoformat()))
        c.commit()
    except sqlite3.IntegrityError:
        c.close(); raise HTTPException(409,"An account with this email already exists")
    c.close()
    return {"access_token":make_token(data.email.lower()),"token_type":"bearer","note":"Prototype account. Add email verification and production security before launch."}

@app.post("/api/auth/login")
def login(data:LoginIn):
    c=db(); row=c.execute("SELECT password_hash FROM users WHERE email=?",(data.email.lower(),)).fetchone(); c.close()
    if not row or not bcrypt.checkpw(data.password.encode(),row["password_hash"]):
        raise HTTPException(401,"Email or password incorrect")
    return {"access_token":make_token(data.email.lower()),"token_type":"bearer"}


class SourceIn(BaseModel):
    name:str
    url:HttpUrl
    source_type:str="discovery_feed"

def feed_text(value):
    return re.sub(r"\s+"," ",BeautifulSoup(value or "","html.parser").get_text(" ",strip=True)).strip()

def parse_public_feed(raw):
    root=ET.fromstring(raw)
    entries=[]
    for node in root.findall(".//item"):
        title=feed_text(node.findtext("title",""))
        link=node.findtext("link","")
        desc=feed_text(node.findtext("description",""))
        if title and link: entries.append((title,link,desc))
    ns={"a":"http://www.w3.org/2005/Atom"}
    if not entries:
        for node in root.findall(".//a:entry",ns):
            title=feed_text(node.findtext("a:title","",ns))
            ln=node.find("a:link",ns)
            link=ln.attrib.get("href","") if ln is not None else ""
            desc=feed_text(node.findtext("a:summary","",ns))
            if title and link: entries.append((title,link,desc))
    return entries

def settlement_lead(title,description):
    s=(title+" "+description).lower()
    return any(term in s for term in ("class action","settlement","claim form","claims deadline","consumer refund","data breach"))

@app.get("/api/admin/sources")
def admin_sources(x_admin_key:str=Header(default="")):
    if x_admin_key != ADMIN_KEY: raise HTTPException(403,"Admin key required")
    c=db(); rows=c.execute("SELECT * FROM sources ORDER BY id").fetchall(); c.close()
    return [dict(r) for r in rows]

@app.post("/api/admin/sources")
def admin_add_source(src:SourceIn,x_admin_key:str=Header(default="")):
    if x_admin_key != ADMIN_KEY: raise HTTPException(403,"Admin key required")
    url=str(src.url)
    if not url.startswith("https://"): raise HTTPException(400,"HTTPS feed URLs only")
    c=db()
    try:
        cur=c.execute("INSERT INTO sources(name,url,source_type,active) VALUES(?,?,?,1)",(src.name,url,src.source_type))
        c.commit(); ident=cur.lastrowid
    except sqlite3.IntegrityError:
        c.close(); raise HTTPException(409,"Source already registered")
    c.close(); return {"id":ident,"added":True}

@app.post("/api/admin/scan")
def admin_scan(x_admin_key:str=Header(default="")):
    if x_admin_key != ADMIN_KEY: raise HTTPException(403,"Admin key required")
    c=db(); sources=c.execute("SELECT * FROM sources WHERE active=1").fetchall(); c.close()
    report=[]
    for src in sources:
        found=added=0; error=""
        try:
            response=requests.get(src["url"],timeout=20,headers={"User-Agent":"ClaimFinderBot/0.3"},allow_redirects=False)
            response.raise_for_status()
            if len(response.content)>3000000: raise ValueError("Feed exceeds 3 MB")
            entries=parse_public_feed(response.content)
            c=db()
            for title,link,desc in entries:
                if not settlement_lead(title,desc): continue
                found+=1
                duplicate=c.execute("SELECT id FROM settlements WHERE source_url=? OR (title=? AND source_type='discovery_lead')",(link,title)).fetchone()
                if not duplicate:
                    c.execute("INSERT INTO settlements(title,summary,source_url,source_type,status,created_at) VALUES(?,?,?,?,?,?)",
                      (title,desc[:1800],link,"discovery_lead","needs_review",datetime.now(timezone.utc).isoformat()))
                    added+=1
            now=datetime.now(timezone.utc).isoformat()
            c.execute("UPDATE sources SET last_scanned=?,last_error='' WHERE id=?",(now,src["id"]))
            c.execute("INSERT INTO scan_logs(source_id,scanned_at,items_found,items_added,error) VALUES(?,?,?,?,?)",(src["id"],now,found,added,""))
            c.commit(); c.close()
        except Exception as exc:
            error=str(exc)[:500]; now=datetime.now(timezone.utc).isoformat()
            c=db(); c.execute("UPDATE sources SET last_scanned=?,last_error=? WHERE id=?",(now,error,src["id"]))
            c.execute("INSERT INTO scan_logs(source_id,scanned_at,items_found,items_added,error) VALUES(?,?,?,?,?)",(src["id"],now,0,0,error))
            c.commit(); c.close()
        report.append({"source":src["name"],"found":found,"added":added,"error":error})
    return {"sources_scanned":len(sources),"results":report,"note":"All feed entries remain unverified leads; no claims are submitted."}

@app.get("/api/admin/review")
def admin_review(x_admin_key:str=Header(default="")):
    if x_admin_key != ADMIN_KEY: raise HTTPException(403,"Admin key required")
    c=db(); rows=c.execute("SELECT * FROM settlements WHERE status='needs_review' ORDER BY created_at DESC").fetchall(); c.close()
    return [dict(r) for r in rows]

@app.get("/", response_class=HTMLResponse)
def home():
    return open("static/index.html",encoding="utf-8").read()

@app.get("/api/health")
def health():
    return {"ok":True,"version":"0.3.0","database":"SQLite","note":"Prototype; no user accounts or claim submissions."}

@app.get("/api/settlements")
def settlements(q:str="", status:str=""):
    c=db()
    sql="SELECT * FROM settlements WHERE 1=1"; args=[]
    if q:
        sql+=" AND (title LIKE ? OR company LIKE ? OR summary LIKE ? OR keywords LIKE ?)"
        args += [f"%{q}%"]*4
    if status:
        sql+=" AND status=?"; args.append(status)
    sql+=" ORDER BY CASE WHEN deadline IS NULL THEN 1 ELSE 0 END, deadline"
    rows=c.execute(sql,args).fetchall(); c.close()
    return [dict(r) for r in rows]

@app.post("/api/match")
def match(p:MatchIn):
    c=db(); rows=c.execute("SELECT * FROM settlements WHERE status='verified'").fetchall(); c.close()
    terms=[x.lower() for x in p.interests+p.companies+p.purchases]
    results=[]
    for r in rows:
        states=[x.strip().lower() for x in (r["states"] or "").split(",") if x.strip()]
        kws=[x.strip().lower() for x in (r["keywords"] or "").split(",") if x.strip()]
        state_ok=not states or "all" in states or p.state.lower() in states
        matched=[x for x in terms if any(x in k or k in x for k in kws)]
        if state_ok and (not kws or matched):
            d=dict(r); d["match_reason"]="State eligible" + (("; matched: "+", ".join(matched)) if matched else "")
            results.append(d)
    return {"matches":results,"count":len(results),"important":"A match is a lead, not a legal determination. Read the official class definition."}

@app.post("/api/admin/settlements")
def add_settlement(item:SettlementIn, x_admin_key:str=Header(default="")):
    if x_admin_key != ADMIN_KEY: raise HTTPException(403,"Admin key required")
    c=db()
    cur=c.execute("""INSERT INTO settlements
      (title,company,summary,source_url,official_claim_url,deadline,states,keywords,proof,status,source_type,created_at)
      VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
      (item.title,item.company,item.summary,str(item.source_url),
       str(item.official_claim_url) if item.official_claim_url else None,
       item.deadline,",".join(item.states or []),",".join(item.keywords or []),
       item.proof,item.status,item.source_type,datetime.now(timezone.utc).isoformat()))
    c.commit(); ident=cur.lastrowid; c.close()
    return {"id":ident,"status":"added"}

@app.post("/api/admin/scan-ftc")
def scan_ftc(x_admin_key:str=Header(default="")):
    """Imports FTC refund programs as unverified government-refund leads, not class actions."""
    if x_admin_key != ADMIN_KEY: raise HTTPException(403,"Admin key required")
    url="https://www.ftc.gov/enforcement/refunds"
    try:
        response=requests.get(url,timeout=25,headers={"User-Agent":"ClaimFinderResearchBot/0.1 contact: admin"})
        response.raise_for_status()
    except requests.RequestException as e:
        raise HTTPException(502,f"FTC source unavailable: {e}")
    soup=BeautifulSoup(response.text,"html.parser")
    found=[]
    for row in soup.select("tr"):
        cells=row.find_all(["td","th"])
        if not cells: continue
        title=" ".join(c.get_text(" ",strip=True) for c in cells[:2]).strip()
        if not title or title.lower() in ("refund program","program"): continue
        found.append(title[:240])
    # The FTC page is a useful federal refund source, but its programs are not automatically class actions.
    c=db(); inserted=0
    for title in dict.fromkeys(found):
        exists=c.execute("SELECT id FROM settlements WHERE title=? AND source_type='government_refund'",(title,)).fetchone()
        if not exists:
            c.execute("""INSERT INTO settlements(title,summary,source_url,source_type,status,created_at)
              VALUES(?,?,?,?,?,?)""",(title,"Imported from the FTC active refunds page. Verify the official program details; this is a government refund lead, not necessarily a class action.",url,"government_refund","needs_review",datetime.now(timezone.utc).isoformat()))
            inserted+=1
    c.commit(); c.close()
    return {"source":url,"rows_found":len(found),"new_leads":inserted,"status":"needs_review",
            "note":"No claims submitted. Review every record and confirm the official program page."}
