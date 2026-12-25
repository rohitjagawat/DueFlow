import os
import tempfile
import unittest
import httpx
from unittest.mock import patch
from datetime import date,timedelta
from pathlib import Path
TMP=tempfile.TemporaryDirectory()
os.environ["DUEFLOW_DATA"]=TMP.name
os.environ["DUEFLOW_DEMO"]="0"
from fastapi.testclient import TestClient
from app import app
client=TestClient(app)
class DueFlowTests(unittest.TestCase):
    @patch.dict(os.environ, GEMINI_API_KEY="mock-only")
    @patch("gemini_invoice.httpx.AsyncClient.post")
    def test_gemini(self,post):
        url="/api/extract/gemini"
        files={"file":("sample.png",b"synthetic")}
        self.assertEqual(client.post(url,files=files).status_code,422)
        post.assert_not_called()
        def send():
            return client.post(url,files=files,data={"consent":"true"})
        post.return_value=httpx.Response(200,request=httpx.Request("POST","https://example.org"),
            json={"candidates":[{"content":{"parts":[{"text":'{"number":"INV1","amount":123.45,"approval":"Approved"}'}]}}]})
        self.assertEqual(send().json()["suggestions"],{"number":"INV1","amount":"123.45"})
        post.return_value=httpx.Response(429)
        self.assertEqual(send().status_code,429)
        post.return_value=httpx.Response(200,request=httpx.Request("POST","https://example.org"),json={})
        self.assertEqual(send().status_code,502)

    def test_extraction(self):
        def extract(text):
            return client.post("/api/extract",files={"file":("sample.txt",text)}).json()["suggestions"]
        self.assertEqual(extract("POD: 123\nPO Date: 12/01/2026\nDue Date: 31/02/2026"),{})
        self.assertEqual(extract("PO No: PO-10\nInvoice Date: 15/01/2026\nDue Date: 03-02-2026"),
                         {"po":"PO-10","issued":"2026-01-15","due":"2026-02-03"})
        self.assertEqual(extract("Due Date: 2026-03-04"),{"due":"2026-03-04"})

    def test_end_to_end(self):
        today=date.today()
        payload={"number":"TEST-1","customer":"Test Company","po":"PO-1","issued":str(today-timedelta(days=15)),"due":str(today-timedelta(days=1)),"amount":"1000.25","approval":"Pending","requires_pod":True}
        res=client.post("/api/invoices",json=payload)
        self.assertEqual(res.status_code,201,res.text)
        row=res.json(); i=row["id"]
        self.assertEqual(row["status"],"Overdue")
        self.assertIn("Delivery proof not verified",row["issues"])
        self.assertEqual(client.post("/api/invoices",json=payload).status_code,409)
        res=client.post(f"/api/invoices/{i}/documents",files={"file":("delivery.txt",b"Delivery proof for PO-10","text/plain")},data={"kind":"POD"})
        self.assertEqual(res.status_code,201,res.text)
        doc=res.json()["documents"][0]
        self.assertTrue(doc["po_missing"])
        payload["po"]="PO-10"
        updated=client.put(f"/api/invoices/{i}",json=payload).json()
        self.assertFalse(updated["documents"][0]["po_missing"])
        payload["po"]="PO-1"
        client.put(f"/api/invoices/{i}",json=payload)
        self.assertIn("PO-1",doc["extracted"])
        self.assertEqual(client.get(f"/api/documents/{doc['id']}").content,b"Delivery proof for PO-10")
        res=client.post(f"/api/documents/{doc['id']}/review")
        self.assertNotIn("Delivery proof not verified",res.json()["issues"])
        payload["approval"]="Approved"
        res=client.put(f"/api/invoices/{i}",json=payload)
        self.assertEqual(res.json()["issues"],[])
        res=client.post(f"/api/invoices/{i}/payments",json={"amount":"500.10","paid_on":str(today)})
        self.assertEqual(res.json()["balance"],500.15)
        self.assertEqual(client.post(f"/api/invoices/{i}/payments",json={"amount":"501","paid_on":str(today)}).status_code,422)
        res=client.post(f"/api/invoices/{i}/payments",json={"amount":"500.15","paid_on":str(today)})
        self.assertEqual(res.json()["status"],"Paid")
        self.assertEqual(len(client.get(f"/api/invoices/{i}/payments").json()),2)
        self.assertIn("TEST-1",client.get("/api/export").text)
        self.assertEqual(client.delete(f"/api/invoices/{i}").status_code,200)
        self.assertEqual(client.get("/api/invoices").json(),[])
    def test_matching(self):
        invoice=client.post("/api/invoices",json=dict(number="MATCH",customer="Buyer",issued="2026-01-01",due="2026-02-01",amount=55000,po="PO-1",requires_pod=False,approval="Approved")).json()
        url="/api/invoices/"+str(invoice["id"])
        self.addCleanup(client.delete,url)
        line=dict(item="Bolt",ordered=100,billed=100,received=95,price="550.10",po_price="500.00")
        def save(lines):
            return client.put(url+"/match",json={"lines":lines})
        self.assertEqual(save([dict(line,received=-1)]).status_code,422)
        self.assertEqual(len(save([line]).json()["issues"]),2)
        self.assertIn("GRN quantity",client.get("/api/export").text)
        line.update(received=100,price=500)
        self.assertEqual(save([line,dict(line,item="Nut")]).json()["issues"],[])
        self.assertEqual(save([]).json()["lines"],[])

    def test_import_and_ui(self):
        raw=b"number,customer,issued,due,amount\nIMP-1,Example,2026-01-01,2026-01-10,321.22\nIMP-1,Example,2026-01-01,2026-01-10,123\n"
        r=client.post("/api/import",files={"file":("invoices.csv",raw,"text/csv")})
        self.assertEqual(r.json()["imported"],1)
        self.assertEqual(len(r.json()["errors"]),1)
        self.assertEqual(client.get("/").status_code,200)
        self.assertEqual(client.get("/static/app.js").status_code,200)
        for row in client.get("/api/invoices").json(): client.delete(f"/api/invoices/{row['id']}")
if __name__=="__main__":unittest.main()
