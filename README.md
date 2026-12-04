# VeriFiscale

A fiscal-audit application delivered as **one Odoo 19 Community module** (`verifiscale`), for **Cameroon** (CGI 2025, SYSCOHADA Révisé, LPF).

It manages taxpayers and audit cases, imports accounting files (trial balance, general ledger, fixed assets and more), or reads the same-instance General Ledger when this is allowed. It runs legal controls (SYSCOHADA, IS, TVA, LPF) and IS analyses, reconciliations and supplier-invoice checks. It produces findings with legal references and an estimated impact in XAF.

## Status
Phases 0 (foundations) and 1 (taxpayers, audit cases, access rules) done. See **[docs/ROADMAP.md](docs/ROADMAP.md)** and **[docs/CONVENTIONS.md](docs/CONVENTIONS.md)**.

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
