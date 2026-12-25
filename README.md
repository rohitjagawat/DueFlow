# DueFlow — Invoice readiness & receivables
DueFlow helps Indian B2B suppliers reconcile orders, deliveries and invoices, track balances in paise and review payment blockers.

## Hosted pilot

[Open DueFlow](https://dueflow-wine.vercel.app) and choose **Create business account**. Use sample data during the pilot. Each username owns a separate business. No team invitations, password recovery or email verification yet. Save your password securely.

Vercel runs hosted.py. Neon PostgreSQL stores the account registry, hashed sessions, billing status, activity and one schema per business including document bytes. Hosted uploads are limited to 4 MB. No local database is uploaded. Keep DATABASE_URL restricted to the server. Ensure database backups and restoration have been tested before using sensitive records.

For local account testing, install requirements.txt and run `python -m uvicorn hosted:app --host 127.0.0.1 --port 8100`. Visit http://127.0.0.1:8100 exactly. Without DATABASE_URL this uses private SQLite workspaces under data/hosted. Run `python tests/hosted_checks.py` separately for isolation and mocked billing checks.

Deploy with Vercel using the included vercel.json and a dedicated PostgreSQL DATABASE_URL. PUBLIC_URL defaults to the Vercel production domain. Set it to the HTTPS origin if using a custom domain. Preview environments need their own database and origin. Do not deploy the unauthenticated local entrypoint.

### Billing

New businesses receive TRIAL_DAYS (default 14) days of editing, then retain read and export access. Billing is disabled until all five Vercel environment variables are set. Use Razorpay test mode first.

- RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET for API access
- RAZORPAY_PLAN_ID for the recurring plan and PLAN_LABEL for the matching user-visible price and cadence
- RAZORPAY_WEBHOOK_SECRET for signed subscription events sent to https://dueflow-wine.vercel.app/billing/webhook

Redeploy after changing configuration. Confirm the plan price and interval at checkout. Subscriptions run for 12 cycles. A signed event triggers a provider lookup. A confirmed paid period allows edits until its end even after cancellation. If creation times out with status starting, reconcile the workspace ID in the Razorpay dashboard before retrying. Test checkout, renewal, failed payments and cancellation in the provider sandbox before enabling live keys. Never commit keys.

## Offline edition

The remainder of this guide describes the original single-user local app.

## Windows setup
1. Extract the DueFlow folder into `D:\PROJECTS\Personal project`.
2. Install Python 3.11 or 3.12 if needed.
3. Double-click `start.bat`. The first run installs dependencies from PyPI; internet is required for that step.
4. Open or refresh http://127.0.0.1:8000 after the server finishes starting.

Alternatively, in PowerShell from the DueFlow folder:
```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8000
```
API documentation: http://127.0.0.1:8000/docs

## Implementation
- FastAPI backend, SQLite persistence (integer paise), responsive HTML/CSS/JavaScript frontend.
- Invoice create/edit/delete, balances, ageing, approval status, part-payment history.
- CSV/XLSX import with per-row errors and duplicate protection; CSV export.
- PDF/TXT text extraction with conservative field suggestions and manual verification.
- Private local uploads for PDF, TXT, JPG and PNG. PO reference checks are advisory; scanned PDFs and images require manual review.
- Evidence tracking, human-reviewed document flags, Hindi/English follow-up drafts (copy only, never automatically sent).
- Demo data on first run. Remove it under Settings before entering actual records. For an empty new workspace set `DUEFLOW_DEMO=0` before starting. If already initialized, clear demo records in Settings instead.

## Data and limitations
This prototype is for a single trusted local user. It has no authentication, multi-tenancy, automatic OCR for scanned images, LLM integration, accounting synchronization, bank connection, WhatsApp transmission or subscription billing. It is not ready for public deployment. Do not expose it to other devices or use sensitive business records until storage/access controls are established. Amounts and status changes require human verification; data is not automatically confirmed with the buyer. Buyers can delay payments for reasons beyond document issues.

All data is stored under `data/` (SQLite database and uploaded documents). Back up the entire folder while the server is stopped. The ZIP excludes actual runtime data. Delete an invoice only if you intend to remove its associated records and files.

## Tests
```powershell
.\.venv\Scripts\python.exe -m pip install httpx
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

## Roadmap
1. Pilot with three local businesses using anonymized samples.
2. Confirm required buyer documents, improve field extraction and add optional OCR.
3. Add authentication, tenant isolation, audit logs, encrypted/private storage and backup/restore.
4. Add optional approved LLM extraction with user consent, Tally export presets and WhatsApp Business integration only after validation.
5. Add subscription billing and production security testing.

## Three-way matching
Open an invoice, choose Compare items, and enter one row per item in the same units, before tax. For a single text document of each type, simple standalone labels such as "Quantity: 100" and "Unit price: 500" can suggest initial values. Verify the item and values yourself. Save to compare billed quantity with PO and GRN quantities and charged price with the PO rate. Unpaid differences appear in blockers and exports. Edit the comparison when source documents change. Matching does not validate totals, taxes or document authenticity.

## Optional Gemini extraction
Set GEMINI_API_KEY as a sensitive server-side variable on Vercel and redeploy. Use a free-tier project without billing to avoid paid usage. Local development reads the process environment. Never commit credentials. In New invoice, expand Gemini to submit a synthetic or anonymised sample after confirmation. Google may use unpaid service content for model improvement and human review. Do not send confidential, sensitive or personal information. See [terms](https://ai.google.dev/gemini-api/terms).

Gemini 3.1 Flash-Lite suggests six fields from PDF, TXT, JPG or PNG (4 MB maximum). Check each field before saving. Hosted limits are five attempts per account and fifty overall per rolling 24 hours. Google quotas also apply. Standard extraction never sends data to Gemini.
