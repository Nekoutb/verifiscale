# VeriFiscale

A fiscal-audit application delivered as **one Odoo 19 Community module** (`verifiscale`), for **Cameroon** (CGI 2025, SYSCOHADA Révisé, LPF).

It manages taxpayers and audit cases, imports accounting files (trial balance, general ledger, fixed assets and more), or reads the same-instance General Ledger when this is allowed. It runs legal controls (SYSCOHADA, IS, TVA, LPF) and IS analyses, reconciliations and supplier-invoice checks. It produces findings with legal references and an estimated impact in XAF.

## Status
Phases 0 to 8 of the build plan done (`verifiscale` 19.0.1.2.0, 215 tests): imports and ledger reading, controls, IS analyses, returns and reconciliations, optional AI reading, PDF report and exports, invitations, dashboard. Rates, legal references, the 143-entry control catalogue, dataset kinds and the case status flow are aligned with the current VerifiScale app; every automatable catalogue control runs in the engine except H8, and payroll registers are imported line by line (the points to confirm are in the roadmap). See **[docs/ROADMAP.md](docs/ROADMAP.md)** and **[docs/CONVENTIONS.md](docs/CONVENTIONS.md)**.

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
docs/                 roadmap, conventions, specification
scripts/dev.ps1       developer helper
```
