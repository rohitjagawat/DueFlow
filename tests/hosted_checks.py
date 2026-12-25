"""Run as a separate process: python tests/hosted_checks.py."""
import os, sys, tempfile, unittest, hmac, json
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
tmp=tempfile.TemporaryDirectory()
os.environ["SAAS_DATA"]=tmp.name
for var in ["DATABASE_URL","VERCEL","PUBLIC_URL","RAZORPAY_KEY_ID"]:
    os.environ.pop(var,None)
import hosted as h
from fastapi.testclient import TestClient

def client():
    return TestClient(h.app,base_url=h.ORIGIN,headers={"Origin":h.ORIGIN})

class Hosted(unittest.TestCase):
    def test_workspace(self):
        a,b=client(),client()
        self.assertEqual(a.get("/api/invoices").status_code,401)
        self.assertEqual(a.get("/").status_code,200)
        payload=dict(login="alpha",business="Alpha",password="mock-password-123")
        self.assertEqual(a.post("/auth/signup",json=payload,headers={"Origin":"https://other.example"}).status_code,403)
        self.assertEqual(a.post("/auth/signup",json=payload).status_code,200)
        self.assertEqual(b.post("/auth/signup",json=dict(payload,login="beta",business="Beta")).status_code,200)
        with patch.dict(os.environ,GEMINI_API_KEY=""):
            response=a.post("/api/extract/gemini",files={"file":("a.txt",b"sample")},data={"consent":"true"})
            self.assertEqual(response.status_code,503)
        with patch.dict(os.environ,GEMINI_API_KEY="mock"),patch("gemini_invoice.extract",return_value={"suggestions":{}}):
            def scan(user):
                return user.post("/api/extract/gemini",files={"file":("a.txt",b"sample")},data={"consent":"true"})
            for _ in range(5): self.assertEqual(scan(a).status_code,200)
            self.assertEqual(scan(a).status_code,429)
            self.assertEqual(scan(b).status_code,200)
        invoice=dict(number="TEST",customer="Buyer",issued="2026-01-01",due="2026-02-02",amount=250)
        self.assertEqual(a.post("/api/invoices",json=invoice).status_code,201)
        url="/api/invoices/1/documents"
        self.assertEqual(a.post(url,files={"file":("test.txt",b"alpha")},data={"kind":"Invoice"}).status_code,201)
        self.assertEqual(b.get("/api/invoices").json(),[])
        self.assertEqual(b.get("/api/documents/1").status_code,404)
        self.assertEqual(b.post("/api/invoices",json=invoice).status_code,201)
        b.post(url,files={"file":("test.txt",b"beta")},data={"kind":"Invoice"})
        self.assertEqual(a.get("/api/documents/1").content,b"alpha")
        self.assertEqual(b.get("/api/documents/1").content,b"beta")
        self.assertEqual(a.post("/billing/start").status_code,503)
        self.assertEqual(a.post("/api/logout").status_code,200)
        self.assertEqual(a.get("/api/export").status_code,401)
        self.assertEqual(a.post("/auth/login",json=payload).status_code,200)
        with h.accounts() as c:
            c.execute("UPDATE owners SET trial=0 WHERE login='alpha'")
        self.assertEqual(a.delete("/api/invoices/1").status_code,402)
        self.assertEqual(a.get("/api/export").status_code,200)
        with patch.multiple(h,BILLING=True,PLAN="test",WEBHOOK="test"),patch.object(h,"provider") as provider:
            provider.return_value={"id":"sub_test","short_url":"https://example.com/mock"}
            self.assertEqual(a.post("/billing/start").status_code,200)
            self.assertEqual(a.post("/billing/start").status_code,200)
            self.assertEqual(provider.call_count,1)
            raw=json.dumps({"payload":{"subscription":{"entity":{"id":"sub_test"}}}}).encode()
            self.assertEqual(a.post("/billing/webhook",content=raw).status_code,403)
            provider.return_value=dict(id="sub_test",plan_id="test",status="active",paid_count=1,current_end=h.now()+86400)
            signature=hmac.new(b"test",raw,"sha256").hexdigest()
            for _ in range(2):
                self.assertEqual(a.post("/billing/webhook",content=raw,headers={"X-Razorpay-Signature":signature}).status_code,200)
            self.assertTrue(a.get("/api/account").json()["writable"])
            self.assertEqual(b.get("/api/account").json()["status"],"trial")
            provider.return_value=dict(id="sub_test",plan_id="test",status="cancelled")
            self.assertEqual(a.post("/billing/manage/cancel").json()["status"],"cancelled")
            self.assertTrue(a.get("/api/account").json()["writable"])

if __name__=="__main__":
    unittest.main()
