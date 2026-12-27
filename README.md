# VeriFiscale

A fiscal-audit application delivered as **one Odoo 19 Community module** (`verifiscale`), for **Cameroon** (CGI 2026, SYSCOHADA Révisé, LPF).

It manages taxpayers and audit cases, imports accounting files (trial balance, general ledger, fixed assets and more), or reads the same-instance General Ledger when this is allowed. It runs legal controls (SYSCOHADA, IS, TVA, LPF) and IS analyses, reconciliations and supplier-invoice checks. It produces findings with legal references and an estimated impact in XAF.

## Status
Phases 0 to 8 of the build plan done, and everything that needs no outside input (`verifiscale` 19.0.1.5.0, 319 tests): imports of all tabular file kinds (trial balance, ledger, FEC, journals, fixed assets, sub-ledgers, aged balances, bank statements, inventory, payroll) and ledger reading, controls, IS analyses, returns and reconciliations, optional AI reading, PDF report and exports, invitations, dashboard. Every automatable catalogue control runs in the engine except H8, checked on a realistic data set with 33 seeded irregularities. Built for audit and accounting firms: one Odoo company per organisation, audit teams, and the LPF procedure optional per company. Migration from the old VerifiScale app and production deployment are ready (see **[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)**). See **[docs/ROADMAP.md](docs/ROADMAP.md)** and **[docs/CONVENTIONS.md](docs/CONVENTIONS.md)**.

## Quickstart (Windows, Docker Desktop with WSL 2)
Start the stack (creates `.env` with a random DB password on first run):
```powershell
./scripts/dev.ps1 up
```
Install the module (plus the full-screen app menu, OCA `web_responsive`) in the dev database:
```powershell
./scripts/dev.ps1 install
```
Open http://localhost:8069 and log in to `verifiscale_dev`. Run the tests:
```powershell
./scripts/dev.ps1 test
```

## Layout
```
addons/verifiscale/   the Odoo module
docker/               Dockerfile, odoo.conf, extra requirements
docs/                 roadmap, conventions, specification, full legal texts (cgi-2026/, syscohada/)
scripts/dev.ps1       developer helper
```
