# Claim Finder — MVP v0.1

A small, mobile-friendly web app and API prototype for settlement discovery and eligibility matching.

## What works
- Responsive web UI.\n- Free account registration and login (prototype; passwords hashed using scrypt).\n- Signed-in claim tracking stored in SQLite.
- SQLite settlement catalogue.
- Search endpoint.
- Eligibility matching against records explicitly marked `verified`.
- Admin-only manual settlement import.
- Admin-only FTC active refund page import. FTC records are labelled `government_refund` and `needs_review`; they are not represented as class actions.
- Official-source links and review-first design.

## What is intentionally not enabled
- No document uploads or payment details; production security hardening is still required.
- No automatic legal attestations, signatures, or final claim submissions.
- No claim is called verified merely because it appears in a directory.
- No payout estimates are invented.
- No comprehensive nationwide class-action feed exists in this starter. Directory sites are discovery leads; each case needs verification against its court-approved notice and official administrator site.

## Run locally
Python 3.10+ recommended.

```bash
python -m venv .venv
source .venv/bin/activate       # Windows: .venv\\Scripts\\activate
pip install -r requirements.txt
export CLAIM_FINDER_ADMIN_KEY='replace-with-a-long-random-secret'
uvicorn app:app --reload
```
Open http://127.0.0.1:8000

## Admin: import FTC refund leads
```bash
curl -X POST http://127.0.0.1:8000/api/admin/scan-ftc \\
  -H 'X-Admin-Key: replace-with-a-long-random-secret'
```
This imports rows from the FTC active refunds page as unverified government refund leads. Review each one manually.

## Admin: add a verified settlement
Only after checking the court-approved notice and official settlement administrator website:
```bash
curl -X POST http://127.0.0.1:8000/api/admin/settlements \\
  -H 'Content-Type: application/json' \\
  -H 'X-Admin-Key: replace-with-a-long-random-secret' \\
  -d '{
    "title":"Example verified settlement",
    "company":"Company name",
    "summary":"Eligibility summary copied/paraphrased from the official notice.",
    "source_url":"https://official-settlement-site.example/",
    "official_claim_url":"https://official-settlement-site.example/claim",
    "deadline":"2027-01-01",
    "states":["all"],
    "keywords":["subscription","billing"],
    "proof":"See official notice",
    "status":"verified",
    "source_type":"class_action"
  }'
```
Do not use example domains or sample records in production.

## Before public launch
1. Add production authentication, authorization, CSRF protection, rate limiting, audit logs, backups and encrypted storage.
2. Add a source-by-source ingestion framework with permission-aware crawlers / official RSS or APIs, deduplication, provenance, freshness checks and human review.
3. Store the complete class definition, exclusions, claim deadline, proof requirements, official claim URL, administrator contact, court docket and last-verified timestamp.
4. Add state/time-zone deadline handling and alert delivery.
5. Add privacy controls, data retention/deletion, consent and a security review.
6. Use browser automation only where permitted by the administrator's terms and site controls. Require the claimant to review and approve declarations and submission.
7. Have a qualified attorney review consumer disclosures and automation workflows.

## Data sources to begin with
- FTC refunds: https://www.ftc.gov/enforcement/refunds (government refund programmes; not necessarily class actions)
- Discovery directories: https://openclassactions.com/settlements.php and https://settlementdeadlines.com/ (discovery only; verify at official administrator sites)

## API
- `GET /api/health`
- `GET /api/settlements?q=`
- `POST /api/match`
- `POST /api/admin/settlements` (admin key)
- `POST /api/admin/scan-ftc` (admin key)

This is a development starter, not a deployed public service or legal advice.

\n## Version 0.3: public feed scanner\n\nThe scanner accepts operator-configured RSS/Atom feeds. Imported entries are unverified `discovery_lead` records with `needs_review` status. They cannot be matched until independently verified.\n\nRegister a reviewed HTTPS feed with `POST /api/admin/sources`, scan using `POST /api/admin/scan`, and retrieve leads using `GET /api/admin/review`. All three require the `X-Admin-Key` header. Check feed ownership, terms, robots policy, and reliability before registering a feed.\n