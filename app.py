"""DueFlow local-first invoice readiness and receivables MVP."""
from __future__ import annotations
import csv, io, os, re, sqlite3, uuid
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
import gemini_invoice
from storage import DSN, postgres
from fastapi import Response
from urllib.parse import quote
from typing import Optional
from fastapi import FastAPI, HTTPException, UploadFile, File, Form
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from pypdf import PdfReader
from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get("DUEFLOW_DATA", str(ROOT / "data")))
workspace = ContextVar("workspace", default=DATA)

def files():
    return workspace.get() / "documents"
app = FastAPI(title="DueFlow", version="0.1.0")
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")

@contextmanager
def db(create=False):
    if DSN:
        with postgres("business_"+workspace.get().name,create) as con:
            yield con
        return
    con = sqlite3.connect(workspace.get() / "dueflow.db", timeout=20)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    try:
        yield con
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()

def init(demo=True):
    if not DSN: files().mkdir(parents=True, exist_ok=True)
    with db(create=True) as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS invoices(id INTEGER PRIMARY KEY, number TEXT NOT NULL, customer TEXT NOT NULL,
        email TEXT DEFAULT '', po TEXT DEFAULT '', issued TEXT NOT NULL, due TEXT NOT NULL,
        amount INTEGER NOT NULL CHECK(amount>0), paid INTEGER NOT NULL DEFAULT 0 CHECK(paid>=0),
        approval TEXT NOT NULL DEFAULT 'Pending', notes TEXT DEFAULT '', requires_pod INTEGER NOT NULL DEFAULT 1,
        UNIQUE(customer,number));
        CREATE TABLE IF NOT EXISTS documents(id INTEGER PRIMARY KEY, invoice_id INTEGER NOT NULL REFERENCES invoices(id) ON DELETE CASCADE,
        kind TEXT NOT NULL, name TEXT NOT NULL, stored TEXT NOT NULL, extracted TEXT NOT NULL DEFAULT '', reviewed INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS payments(id INTEGER PRIMARY KEY, invoice_id INTEGER NOT NULL REFERENCES invoices(id) ON DELETE CASCADE,
        amount INTEGER NOT NULL, paid_on TEXT NOT NULL, reference TEXT DEFAULT '');
        CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS matches(
            invoice_id INTEGER PRIMARY KEY REFERENCES invoices(id) ON DELETE CASCADE,
            lines TEXT NOT NULL);
        """)
        if DSN:
            c.execute("CREATE TABLE IF NOT EXISTS attachments(stored TEXT PRIMARY KEY, content BYTEA NOT NULL)")
        if not c.execute("SELECT 1 FROM settings WHERE key='initialized'").fetchone():
            c.execute("INSERT INTO settings VALUES('initialized','yes')")
            if demo and os.getenv("DUEFLOW_DEMO", "1") == "1":
                today=date.today()
                demo=[("DF-1048","Sharma Industries","PO-8521",85000,0,-26,"Pending",1),
                      ("DF-1047","Apex Engineering","PO-8540",42000,0,-12,"Pending",1),
                      ("DF-1046","Malwa Components","PO-8551",65000,15000,-5,"Approved",0),
                      ("DF-1045","Raj Traders","",18000,0,8,"Pending",0),
                      ("DF-1044","Vardhan Packaging","PO-8450",125000,0,18,"Submitted",0),
                      ("DF-1043","Narmada Tools","PO-8401",72000,72000,-2,"Approved",0)]
                for n,customer,po,amt,paid,offset,approval,pod in demo:
                    due=today+timedelta(days=offset)
                    c.execute("INSERT INTO invoices(number,customer,po,issued,due,amount,paid,approval,requires_pod,notes) VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (n,customer,po,str(due-timedelta(days=30)),str(due),amt*100,paid*100,approval,pod,"Illustrative demo record"))
                c.execute("INSERT INTO settings VALUES('demo','yes')")
if os.getenv("VERCEL") and os.getenv("DUEFLOW_HOSTED") != "1":
    raise RuntimeError("Deploy hosted.py")
if os.getenv("DUEFLOW_HOSTED") != "1":
    init()

class Invoice(BaseModel):
    number: str = Field(min_length=1,max_length=80)
    customer: str = Field(min_length=1,max_length=150)
    email: str = Field(default="",max_length=200)
    po: str = Field(default="",max_length=100)
    issued: date
    due: date
    amount: Decimal = Field(gt=0,le=1_000_000_000)
    approval: str = "Pending"
    notes: str = Field(default="",max_length=3000)
    requires_pod: bool = True

class Payment(BaseModel):
    amount: Decimal = Field(gt=0,le=1_000_000_000)
    paid_on: date
    reference: str = Field(default="",max_length=160)

def cents(v):
    try:
        x=Decimal(str(v))
        p=int((x*100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        if p<=0: raise ValueError()
        return p
    except (InvalidOperation, ValueError, OverflowError):
        raise HTTPException(422,"Amount must be a positive currency value.")

def invoice_fields(v):
    if v.due<v.issued: raise HTTPException(422,"Due date cannot precede invoice date.")
    if v.approval not in ("Pending","Submitted","Approved","Disputed"): raise HTTPException(422,"Invalid approval status.")
    if not v.number.strip() or not v.customer.strip(): raise HTTPException(422,"Invoice and customer are required.")
    return (v.number.strip(),v.customer.strip(),v.email.strip(),v.po.strip(),str(v.issued),str(v.due),cents(v.amount),v.approval,v.notes,int(v.requires_pod))

class MatchLine(BaseModel):
    item: str = Field(min_length=1, max_length=100, pattern=r"\S")
    ordered: Decimal = Field(gt=0,max_digits=12,decimal_places=3)
    billed: Decimal = Field(gt=0,max_digits=12,decimal_places=3)
    received: Decimal = Field(ge=0,max_digits=12,decimal_places=3)
    po_price: Decimal = Field(ge=0,max_digits=12,decimal_places=2)
    price: Decimal = Field(ge=0,max_digits=12,decimal_places=2)

class Match(BaseModel):
    lines: list[MatchLine] = Field(max_length=100)

def compare(lines):
    issues=[]
    for line in lines:
        for value, expected, label in (
            (line.billed,line.ordered,"PO quantity"),
            (line.billed,line.received,"GRN quantity"),
            (line.price,line.po_price,"PO unit price (₹)"),
        ):
            if value != expected:
                issues.append(f"{line.item}: billed {value} vs {label} {expected} ({value-expected:+f})")
    return issues

@app.put("/api/invoices/{i}/match")
def save_match(i:int, match:Match):
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        lookup(c,i)
        if match.lines:
            c.execute("INSERT INTO matches VALUES(?,?) ON CONFLICT(invoice_id) DO UPDATE SET lines=excluded.lines",(i,match.model_dump_json()))
        else:
            c.execute("DELETE FROM matches WHERE invoice_id=?",(i,))
        return row_details(c,lookup(c,i))

def all_invoices(c):
    documents={}
    for doc in c.execute("SELECT invoice_id,id,kind,name,extracted,reviewed FROM documents ORDER BY id"):
        data=dict(doc)
        documents.setdefault(data.pop("invoice_id"),[]).append(data)
    matches={row["invoice_id"]:row for row in c.execute("SELECT * FROM matches")}
    return [row_details(c,row,documents.get(row["id"],[]),matches.get(row["id"]))
            for row in c.execute("SELECT * FROM invoices ORDER BY id DESC")]

def row_details(c,r,docs=None,saved=None):
    d=dict(r)
    if docs is None:
        docs=[dict(x) for x in c.execute("SELECT id,kind,name,extracted,reviewed FROM documents WHERE invoice_id=? ORDER BY id",(r["id"],))]
        saved=c.execute("SELECT lines FROM matches WHERE invoice_id=?",(r["id"],)).fetchone()
    match=Match.model_validate_json(saved["lines"]) if saved else Match(lines=[])
    d["lines"]=match.model_dump(mode="json")["lines"]
    d["differences"]=compare(match.lines)
    issues=[]
    for doc in docs:
        doc["po_missing"] = bool(r["po"] and doc["extracted"] and not re.search(
            r"(?<![\w/-])" + re.escape(r["po"]) + r"(?![\w/-])", doc["extracted"], re.I))
    if r["paid"]<r["amount"]:
        issues.extend(d["differences"])
        if not r["po"]: issues.append("PO number missing")
        if r["requires_pod"] and not any(x["kind"] in ("POD","GRN") and x["reviewed"] for x in docs): issues.append("Delivery proof not verified")
        for x in docs:
            if not x["reviewed"]: issues.append(f"{x['name']} needs review")
            if x["kind"] in ("PO","POD","GRN") and x["po_missing"] and not x["reviewed"]:
                issues.append(f"PO reference not found in {x['name']} — review")
        if r["approval"]=="Disputed": issues.append("Buyer dispute")
        elif r["approval"]!="Approved": issues.append("Buyer approval pending")
    d.update(amount=r["amount"]/100,paid=r["paid"]/100,balance=(r["amount"]-r["paid"])/100,
        days_overdue=max(0,(date.today()-date.fromisoformat(r["due"])).days) if r["paid"]<r["amount"] else 0,
        status="Paid" if r["paid"]>=r["amount"] else "Overdue" if r["due"]<str(date.today()) else "Open",
        issues=issues,documents=docs)
    return d

def lookup(c,i):
    r=c.execute("SELECT * FROM invoices WHERE id=?",(i,)).fetchone()
    if not r: raise HTTPException(404,"Invoice not found.")
    return r

@app.get("/")
def index(): return FileResponse(ROOT/"static"/"index.html")

@app.get("/api/invoices")
def invoices():
    with db() as c: return all_invoices(c)

@app.post("/api/invoices",status_code=201)
def create(v:Invoice):
    with db() as c:
        try:
            i=c.execute("INSERT INTO invoices(number,customer,email,po,issued,due,amount,approval,notes,requires_pod) VALUES(?,?,?,?,?,?,?,?,?,?) RETURNING id",invoice_fields(v)).fetchone()[0]
        except sqlite3.IntegrityError: raise HTTPException(409,"Invoice already exists for this customer.")
        return row_details(c,lookup(c,i))

@app.put("/api/invoices/{i}")
def update(i:int,v:Invoice):
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        r=lookup(c,i)
        if cents(v.amount)<r["paid"]: raise HTTPException(422,"Invoice amount cannot be below recorded payments.")
        try: c.execute("UPDATE invoices SET number=?,customer=?,email=?,po=?,issued=?,due=?,amount=?,approval=?,notes=?,requires_pod=? WHERE id=?",(*invoice_fields(v),i))
        except sqlite3.IntegrityError: raise HTTPException(409,"Invoice already exists for this customer.")
        return row_details(c,lookup(c,i))

@app.delete("/api/invoices/{i}")
def delete(i:int):
    with db() as c:
        lookup(c,i)
        docs=[r[0] for r in c.execute("SELECT stored FROM documents WHERE invoice_id=?",(i,))]
        c.execute("DELETE FROM invoices WHERE id=?",(i,))
        if DSN:
            for n in docs: c.execute("DELETE FROM attachments WHERE stored=?",(n,))
    if not DSN:
        for n in docs: (files()/n).unlink(missing_ok=True)
    return {"deleted":True}

@app.post("/api/invoices/{i}/payments")
def add_payment(i:int,v:Payment):
    if v.paid_on>date.today(): raise HTTPException(422,"Payment date cannot be in the future.")
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        r=lookup(c,i); p=cents(v.amount)
        if r["paid"]+p>r["amount"]: raise HTTPException(422,"Payment exceeds outstanding balance.")
        c.execute("INSERT INTO payments(invoice_id,amount,paid_on,reference) VALUES(?,?,?,?)",(i,p,str(v.paid_on),v.reference))
        c.execute("UPDATE invoices SET paid=paid+? WHERE id=?",(p,i))
        return row_details(c,lookup(c,i))

@app.get("/api/invoices/{i}/payments")
def payment_history(i:int):
    with db() as c:
        lookup(c,i)
        return [dict(r)|{"amount":r["amount"]/100} for r in c.execute("SELECT * FROM payments WHERE invoice_id=? ORDER BY id DESC",(i,))]

def extract_text(raw,ext):
    if ext==".pdf":
        try: return "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(raw)).pages[:30])[:18000]
        except Exception: raise HTTPException(422,"Could not read PDF. Check if it is encrypted or damaged.")
    if ext==".txt": return raw.decode("utf-8",errors="replace")[:18000]
    return ""

@app.post("/api/extract/gemini")
async def extract_gemini(file:UploadFile=File(...), consent:bool=Form(False)):
    return await gemini_invoice.extract(file,consent)


@app.post("/api/extract")
async def extract_invoice(file:UploadFile=File(...)):
    """Conservative suggestions from text PDF/TXT; never automatically saves them."""
    ext=Path(file.filename or "").suffix.lower()
    if ext not in (".pdf",".txt"): raise HTTPException(422,"Use a text PDF or TXT file.")
    raw=await file.read(10*1024*1024+1)
    if len(raw)>10*1024*1024: raise HTTPException(413,"Maximum 10 MB.")
    text=extract_text(raw,ext)
    patterns={
        "number":r"(?im)\b(invoice\s*(?:no\.?|number|#))\s*[:#\-]?\s*([A-Z0-9][A-Z0-9/\-_.]*)",
        "po":r"(?i)\b(?:purchase[ \t]*order|PO)\b[ \t]*(?:no\b\.?|number\b|#)?[ \t]*[:#\-]?[ \t]*(?!(?:date|no|number)\b)([A-Z0-9][A-Z0-9/\-_.]*)",
        "amount":r"(?im)\b(?:grand\s+total|invoice\s+total|total\s+payable|amount\s+due)\s*[:]?\s*(?:INR|Rs\.?|₹)?\s*([0-9][0-9,]*(?:\.\d{1,2})?)",
    }
    suggested={}
    for field,pattern in patterns.items():
        found=re.search(pattern,text)
        if found:
            suggested[field]=found.group(found.lastindex).replace(",","") if field=="amount" else found.group(found.lastindex)
    for field,label in (("issued",r"invoice\s+date"),("due",r"due\s+date")):
        m=re.search(r"(?i)\b"+label+r"\s*:?\s*(\d{4}-\d{2}-\d{2}|\d{1,2}[/-]\d{1,2}[/-]\d{4})\b",text)
        if m:
            value=m.group(1).replace("/", "-")
            try: suggested[field]=datetime.strptime(value,"%Y-%m-%d" if value[4]=="-" else "%d-%m-%Y").date().isoformat()
            except ValueError: pass
    return {"suggestions":suggested,"text":text,"notice":"Review every suggested field against the original. Scanned PDFs may have no extractable text."}

@app.post("/api/invoices/{i}/documents",status_code=201)
async def upload(i:int, file:UploadFile=File(...), kind:str=Form(...)):
    if kind not in ("Invoice","PO","POD","GRN","Other"): raise HTTPException(422,"Unknown document type.")
    name=Path(file.filename or "document").name
    ext=Path(name).suffix.lower()
    if ext not in (".pdf",".txt",".jpg",".jpeg",".png"): raise HTTPException(422,"Supported: PDF, TXT, JPG, PNG.")
    raw=await file.read(10*1024*1024+1)
    if len(raw)>10*1024*1024: raise HTTPException(413,"Maximum document size is 10 MB.")
    if not raw: raise HTTPException(422,"Empty document.")
    extracted=extract_text(raw,ext)
    stored=uuid.uuid4().hex+ext
    with db() as c:
        lookup(c,i)
        if DSN:
            c.execute("INSERT INTO attachments VALUES(?,?)",(stored,raw))
        else:
            (files()/stored).write_bytes(raw)
        c.execute("INSERT INTO documents(invoice_id,kind,name,stored,extracted) VALUES(?,?,?,?,?)",(i,kind,name,stored,extracted))
        return row_details(c,lookup(c,i))

@app.post("/api/documents/{doc_id}/review")
def review(doc_id:int):
    with db() as c:
        r=c.execute("SELECT invoice_id FROM documents WHERE id=?",(doc_id,)).fetchone()
        if not r: raise HTTPException(404,"Document not found.")
        c.execute("UPDATE documents SET reviewed=1 WHERE id=?",(doc_id,))
        return row_details(c,lookup(c,r["invoice_id"]))

@app.get("/api/documents/{doc_id}")
def download(doc_id:int):
    with db() as c:
        r=c.execute("SELECT * FROM documents WHERE id=?",(doc_id,)).fetchone()
        if not r: raise HTTPException(404,"Document not found.")
        if DSN:
            body=c.execute("SELECT content FROM attachments WHERE stored=?",(r["stored"],)).fetchone()
            if not body: raise HTTPException(404,"File unavailable.")
            return Response(body[0],media_type="application/octet-stream",
                            headers={"Content-Disposition":"attachment; filename*=UTF-8''"+quote(r["name"])})
        return FileResponse(files()/r["stored"],filename=r["name"],media_type="application/octet-stream")

@app.post("/api/import")
async def import_file(file:UploadFile=File(...)):
    ext=Path(file.filename or "").suffix.lower()
    raw=await file.read(5*1024*1024+1)
    if len(raw)>5*1024*1024: raise HTTPException(413,"Maximum import size is 5 MB.")
    try:
        if ext==".xlsx":
            wb=load_workbook(io.BytesIO(raw),read_only=True,data_only=True)
            rows=wb.active.values; heads=[str(x or "").strip().lower() for x in next(rows)]; items=[dict(zip(heads,row)) for row in rows]
        elif ext==".csv":
            items=list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
        else: raise ValueError("Use CSV or XLSX.")
    except Exception as e: raise HTTPException(422,str(e))
    if len(items)>2000: raise HTTPException(422,"Maximum 2,000 rows per import.")
    added=0; errors=[]
    with db() as c:
        for j,row in enumerate(items,start=2):
            try:
                row={str(k).strip().lower():v for k,v in row.items() if k is not None}
                def fmt(x): return x.date().isoformat() if hasattr(x,"date") else str(x or "").strip()
                v=Invoice(number=str(row.get("number") or ""),customer=str(row.get("customer") or ""),po=str(row.get("po") or ""),
                    issued=fmt(row.get("issued")),due=fmt(row.get("due")),amount=str(row.get("amount") or ""),email=str(row.get("email") or ""),
                    approval=str(row.get("approval") or "Pending"),requires_pod=str(row.get("requires_pod","true")).lower() not in ("false","0","no"))
                result=c.execute("INSERT INTO invoices(number,customer,email,po,issued,due,amount,approval,notes,requires_pod) VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(customer,number) DO NOTHING",invoice_fields(v))
                if not result.rowcount: raise sqlite3.IntegrityError()
                added+=1
            except Exception as e: errors.append({"row":j,"error": "Duplicate invoice" if isinstance(e,sqlite3.IntegrityError) else (str(e.detail) if isinstance(e,HTTPException) else str(e)[:250])})
    return {"imported":added,"errors":errors}

@app.get("/api/export")
def export():
    def safe(v):
        return "'"+v if isinstance(v,str) and v.startswith(("=","+","-","@","\t","\r")) else v
    with db() as c:
        rows=all_invoices(c)
    buf=io.StringIO(); w=csv.writer(buf); w.writerow(["number","customer","po","issued","due","amount","paid","balance","status","approval","issues"])
    for r in rows: w.writerow([safe(r[k]) for k in ("number","customer","po","issued","due","amount","paid","balance","status","approval")]+[safe("; ".join(r["issues"]))])
    return StreamingResponse(iter([buf.getvalue()]),media_type="text/csv",headers={"Content-Disposition":"attachment; filename=dueflow-receivables.csv"})

@app.get("/api/meta")
def meta():
    with db() as c: return {"gemini":bool(os.getenv("GEMINI_API_KEY")),"demo":bool(c.execute("SELECT 1 FROM settings WHERE key='demo'").fetchone()),"today":str(date.today())}

@app.post("/api/demo/clear")
def clear_demo():
    with db() as c:
        if not c.execute("SELECT 1 FROM settings WHERE key='demo'").fetchone(): return {"removed":0}
        ids=[x[0] for x in c.execute("SELECT id FROM invoices WHERE notes='Illustrative demo record'")]
        for i in ids:
            for x in c.execute("SELECT stored FROM documents WHERE invoice_id=?",(i,)): (files()/x[0]).unlink(missing_ok=True)
            c.execute("DELETE FROM invoices WHERE id=?",(i,))
        c.execute("DELETE FROM settings WHERE key='demo'")
    return {"removed":len(ids)}
