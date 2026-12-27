# VeriFiscale — Development Roadmap

> **Status:** Planning · **Platform:** Odoo 19.0 Community · **Jurisdiction:** Cameroon (CGI 2025, SYSCOHADA Révisé, LPF)
> **Shape:** **one installable module** — `verifiscale` — organised into menus, sub-menus and form tabs.
> Source of the requirements: *VerifiScale on Odoo 19 — Specification & Migration Plan* (3 Dec 2026). This roadmap keeps only the **technical capabilities** from that spec. Migration, environments and go-live are out of scope here.
> Update the [Progress log](#12-progress-log) whenever a phase starts or finishes.

---

## Table of contents
1. [What VeriFiscale must do](#1-what-verifiscale-must-do)
2. [Single-module design](#2-single-module-design)
3. [Menu & screen structure](#3-menu--screen-structure)
4. [Functional capabilities in detail](#4-functional-capabilities-in-detail)
5. [Data model](#5-data-model)
6. [Security & isolation](#6-security--isolation)
7. [Integrations](#7-integrations)
8. [Tech stack & Odoo 19 conventions](#8-tech-stack--odoo-19-conventions)
9. [Docker & dev workflow](#9-docker--dev-workflow)
10. [Phased build plan](#10-phased-build-plan)
11. [Testing strategy & open technical questions](#11-testing-strategy--open-technical-questions)
12. [Progress log](#12-progress-log)

---

## 1. What VeriFiscale must do

VeriFiscale is a **fiscal-audit tool**. It manages **taxpayers** and **audit cases**, imports their **accounting files**, and runs **legal controls**. Each control returns **findings** that carry an **article reference**, **evidence** and an **estimated impact in XAF**.

| Capability | Summary |
|------------|---------|
| **Taxpayers** | NIU (unique per company), raison sociale, regime, sector, RCCM, capital, contacts |
| **Audit cases** | One taxpayer × one or more fiscal years; case type **VGC, VP, CSP, CI, CT, EF**; status **Planification → … → Clos**; risk level; the **five LPF procedure dates**; reference `CAS-YYYY-NNNN` |
| **Data import** | **26 file kinds**. The trial balance, general ledger and fixed-asset register go through a **column-mapping preview**, a **balance check** and a **confirm step**. AI-assisted column and PDF reading is optional. |
| **Controls** | Categories **A** (SYSCOHADA integrity), **B** (valuation & SIG), **C** (IS), **D** (TVA), **H** (LPF procedure). The catalogue has **143 controls**. v1 matches what is built today. |
| **IS analyses** | Cash payments ≥ 100,000 XAF (Art. 7 bis), petit matériel, shareholder interest (BEAC rate), donations, insurance premiums, personnel charges, depreciation, provisions, shareholder and sundry accounts. The auditor can **override each line** with a reason, and the amount to add back is recomputed. |
| **Returns** | Monthly returns per tax type, payment proofs, IS instalments, DMM PDFs (AI-read or entered by hand) |
| **Reconciliations** | Trial balance vs ledger, suppliers (401), customers (411), inventory, bank, IS instalments, TVA. They can be refreshed after a new upload. |
| **Supplier invoices** | Bulk reading (AI optional) plus content and form checks (**CGI art. 150, LPF L 8 bis**) |
| **Reports** | Consolidated findings per case (PDF), donations CSV export |
| **Reference data** | Insurer and donee registries, **daily BEAC rates** |
| **Users & roles** | Auditor ⊂ Supervisor ⊂ Team Lead ⊂ VeriFiscale Administrator; audit teams; email invitations (audit and accounting firms, one Odoo company each, decided 2026-12-05) |
| **Audit trail** | Change tracking on cases and verdicts, plus an **append-only audit log** |
| **Same-instance ledger** *(project-owner decision)* | When VeriFiscale runs on the same Odoo as the taxpayer's accounting and this is **allowed**, it can read the General Ledger as an alternative to uploaded files |

### Weaknesses of the current app that must **not** come back (hard requirements)
1. **Partial organisation isolation.** Every record must be isolated by company through record rules, including when it is opened by ID or link or exported.
2. **Audit log never written.** The log must be written by the server and be append-only (no edit, no delete).
3. **Forced password change only checked in the browser.** Use Odoo's server-side authentication only.
4. **Trivial default superadmin password in the repository.** No credentials in the repo; use `.env` and secrets.
5. **Temporary password sent by email.** Invitations use the **Odoo signup link**, so no password is ever sent.
6. **Non-revocable 4-hour browser token.** Use Odoo sessions, which can be revoked.

### Out of scope for v1
Catalogue controls not built today (categories **E, G, I** and the missing C and D codes), DGI API connections (taxpayer file, e-invoicing, DSV), penalty calculation for the cash-payment control, Enterprise features, a mobile app, website pages, and the data migration from verifiscale.com.

---

## 2. Single-module design

> The spec proposed five modules (`elite_verifiscale`, `_is`, `_returns`, `_ai`, `_import`). **Decision: one module, `verifiscale`.** The spec's module boundaries become **menus and tabs** instead. Optional behaviour (AI reading, same-instance ledger access) is switched on in **Settings** rather than by installing extra modules.

| Spec's proposed module | Where it lives in the single module |
|------------------------|-------------------------------------|
| `elite_verifiscale` (core) | Menus *Dossiers*, *Contribuables*, *Contrôles*, *Configuration* |
| `elite_verifiscale_is` | Menu *Analyses IS* + the **IS** tab on the case form |
| `elite_verifiscale_returns` | Menu *Déclarations & Rapprochements* + the **Déclarations** and **Rapprochements** tabs |
| `elite_verifiscale_ai` | Setting "Enable AI-assisted reading" + API key. With it off, the manual or non-AI readers are used. |
| `elite_verifiscale_import` (legacy data importer) | Out of scope (migration) |

### Optional dependency on `account`
Reading the same-instance General Ledger needs `account.move.line`. To keep **one** module that still installs on a database **without** Accounting:
- `verifiscale` depends only on `base`, `mail` and `web`.
- The ledger reader looks the model up at runtime (`'account.move.line' in self.env`) and is hidden and blocked unless Accounting is installed **and** the company setting allows it.
- It has **no** declared dependency on `account`, never writes to `account.*`, and only uses `search_read`/`read_group` as a user who already has access to the ledger.

### Internal code layout (inside the one module)

```
addons/verifiscale/
├── __manifest__.py              # 19.0.1.0.0, depends: base, mail, web
├── __init__.py
├── models/                      # one file per model (see §5)
├── engine/                      # PURE PYTHON — no Odoo imports
│   ├── rates.py                 #   all tax rates & thresholds in one place (yearly Loi de Finances update)
│   ├── controls/                #   cat_a.py, cat_b.py, cat_c.py, cat_d.py, cat_h.py
│   ├── is_analyses/             #   cash_payments.py, donations.py, shareholder_interest.py, …
│   └── reconciliations.py
├── services/                    # thin adapters: Odoo records → engine inputs → findings
│   ├── import_readers/          #   csv/xlsx readers, mapping guess, balance check, bulk insert
│   ├── ai_reader.py             #   Anthropic calls (only if enabled in Settings)
│   ├── beac_rates.py            #   daily BEAC fetch
│   └── gl_reader.py             #   same-instance ledger reader (guarded)
├── wizard/                      # import mapping preview, run controls, invite user, GL pull
├── views/                       # menus.xml + one views file per model
├── report/                      # consolidated findings PDF (QWeb)
├── security/                    # privilege, groups, ir.model.access.csv, record rules
├── data/                        # controls catalogue, sequences, crons, mail templates, registries
├── demo/
├── static/src/                  # OWL 2: mapping preview grid, reconciliation grid
├── i18n/fr.po
├── migrations/                  # per-version scripts
└── tests/
```

**Why this layout:** the spec notes the control functions are **pure Python with the rates in one file**. Keeping them in `engine/`, with no Odoo imports, lets them be ported almost verbatim and unit-tested without a database. Each yearly Loi de Finances change becomes an edit to `rates.py` plus a version bump.

---

## 3. Menu & screen structure

### Top menu (app **VeriFiscale**): layout 1, "Accounting style" *(chosen 2026-12-03)*

Six top menus with grouped dropdowns, modelled on Odoo Enterprise Accounting. English source labels, French in `fr.po`.

```
VeriFiscale
├── Dashboard / Tableau de bord              (cases by status, findings by severity, XAF impact)
├── Cases / Dossiers
│   ├── Audit cases                          (kanban by status / list / form)
│   ├── My cases                             (assigned to me)
│   ├── Taxpayers
│   └── Findings                             (all findings: list / pivot)
├── Audit
│   ├── Import a file                        (wizard: upload → mapping preview → balance check → confirm)
│   ├── Datasets                             (datasets per case; TB / GL lines for managers)
│   ├── Read Odoo ledger                     (only if Accounting installed + allowed)
│   ├── Run controls
│   └── IS analyses                          (one entry, filtered by kind: cash payments Art. 7 bis,
│                                             petit matériel, shareholder interest, donations, insurance,
│                                             personnel, depreciation, provisions, shareholder & sundry)
├── Compliance / Conformité
│   ├── Monthly returns
│   ├── Payment proofs
│   ├── IS instalments
│   ├── Reconciliations
│   └── Supplier invoices
├── Reporting / Analyse
│   ├── Findings analysis                    (pivot / graph)
│   ├── Consolidated report (PDF)
│   └── Donations export (CSV)
└── Configuration                            (Administrateur VerifiScale)
    ├── Settings                             (AI key & toggle, GL access, LPF procedure on/off)
    ├── Teams
    ├── Sector benchmarks
    ├── Import from the old VerifiScale
    ├── Control catalogue
    ├── Insurers · Donees                    (shared registries)
    ├── BEAC rates
    ├── Users & invitations
    └── Audit log                            (read-only)
```

Sections stay hidden until the phase that fills them adds sub-menus with actions.

### Audit case form (`verifiscale.audit.case`): notebook tabs
| Tab | Content |
|-----|---------|
| **Général** | Taxpayer, fiscal years, case type, brigade, assigned auditor, risk level, status bar |
| **Procédure LPF** | The five LPF procedure dates, deadlines and a computed status |
| **Données** | Datasets imported for the case (kind, file, rows, totals, balance OK, imported by/on). Buttons: *Importer*, *Lire le grand livre Odoo* |
| **Contrôles** | Run history, button *Lancer les contrôles* (choose A/B/C/D/H), findings grouped by severity |
| **Analyses IS** | One sub-section per analysis. Line verdicts with an override and reason; total to add back |
| **Déclarations** | Monthly returns, payment proofs, IS instalments, DMM |
| **Rapprochements** | Reconciliation results with a *Rafraîchir* button |
| **Factures** | Supplier invoices and their art. 150 / L 8 bis checks |
| **Rapport** | Consolidated findings and impact, *Imprimer PDF*, *Exporter dons CSV* |
| *(chatter)* | Tracked changes, activities, messages |

The header buttons move the case through the statuses (*Planification → … → Rapport → Notifié → Clos*). Each transition is limited by role (see §6).

---

## 4. Functional capabilities in detail

### 4.1 Taxpayers
- NIU: format validated and **unique per company** (`models.Constraint('UNIQUE(company_id, niu)')`).
- Fields: raison sociale, regime, sector, RCCM, capital, contacts (optional link to `res.partner`).
- Smart buttons: cases, datasets, findings.

### 4.2 Audit cases
- Reference `CAS-YYYY-NNNN` from an `ir.sequence` **per company**.
- Case types: VGC, VP, CSP, CI, CT, EF. ⏳ The full list of status values will be taken from the current app's choice values.
- Risk level, brigade, assigned auditor(s), fiscal years (one or more).
- The five LPF procedure dates, with computed deadlines.
- `mail.thread` and `mail.activity.mixin` for tracking and activities.

### 4.3 Data import (the largest technical piece)
- **26 file kinds** (⏳ the list will be taken from the current app). The trial balance, general ledger and fixed-asset register use the full pipeline:
  1. **Upload** (CSV/XLSX, stored as `ir.attachment`).
  2. **Column reading.** Heuristic header matching, plus optional AI.
  3. **Mapping preview.** Proposed column → field mapping with sample rows, editable in a custom OWL grid.
  4. **Balance check.** Total debit = total credit. An unbalanced file needs an **explicit acknowledgement** from the auditor.
  5. **Confirm.** A **bulk SQL insert** into lean line models. Re-importing the same kind for a case **replaces** the old lines.
- Large files (a GL with about **500,000 lines**) are processed in the background with the **Odoo 19 cron progress API and batch commits**. Insert in chunks and keep indexes on `(dataset_id, account_code)`.
- ⏳ The spec proposes OCA `queue_job`. The plan uses Odoo-native crons to avoid an extra dependency; revisit if they prove too slow.

### 4.4 Same-instance General Ledger reading (opt-in)
- Settings: "Allow VeriFiscale to read this database's General Ledger" (per company, off by default). It is visible only when Accounting is installed.
- A wizard picks journals, date range and **posted entries only**. It builds a `verifiscale.dataset` of kind *GL* from `account.move.line`, so the rest of the pipeline (controls, reconciliations) is identical to an upload.
- Read-only, logged in the audit log, and a **snapshot** is kept so results stay reproducible.

### 4.5 Controls engine
- `verifiscale.control` is the catalogue, loaded from a data file with all 143 entries: code, category, title, legal reference, severity, `implemented` flag.
- *Run controls* on a case runs the selected categories against the case datasets through `services` → `engine`, and stores a `verifiscale.control.run` plus its `verifiscale.control.finding` records (severity, legal reference, evidence, **estimated impact in XAF**).
- Runs are recorded and can be compared over time. Re-running does not delete previous runs.

### 4.6 IS analyses
- One analysis model per kind (or a shared header/line model with a `kind` field ⏳ decided in Phase 4 after reading the current code).
- Each line has a computed verdict, an auditor **override** and a **reason** (required when overriding). The **amount to add back** is recomputed live.
- Thresholds (100,000 and 500,000 XAF, etc.) and the BEAC rate come from `engine/rates.py` and `verifiscale.beac.rate`.

### 4.7 Returns, proofs & reconciliations
- Monthly returns per tax type, payment proofs, IS instalments, and DMM PDF uploads (AI-read if enabled, otherwise entered by hand).
- Reconciliations: TB vs GL, 401, 411, inventory, bank, IS instalments, TVA. A custom OWL grid shows the differences, with a *Refresh* action.

### 4.8 Supplier invoices
- Bulk upload, with optional AI reading. Content and form checks against **CGI art. 150** and **LPF L 8 bis**. Failures become findings.

### 4.9 Reports
- QWeb PDF: consolidated findings per case (by category and severity, legal references, total XAF impact).
- Donations CSV export.

### 4.10 Users, invitations, audit log
- Invite by email with a role. The guest receives the **Odoo signup link** (no password) and is attached to the inviting company only.
- `verifiscale.audit.log` is append-only. ACLs give create only, and `write`/`unlink` raise an error. It records case deletion, GL pulls, overrides, imports and role changes.

---

## 5. Data model

> Model names follow the spec (`verifiscale.*`). Detailed fields will be written in `docs/DATA_MODEL.md` once the current app's code has been read.

| Model | Purpose | Notes |
|-------|---------|-------|
| `verifiscale.brigade` | Audit team | `company_id`, members |
| `verifiscale.taxpayer` | Contribuable | NIU unique per company |
| `verifiscale.audit.case` | Dossier | `CAS-YYYY-NNNN`, type, status, risk, LPF dates, chatter |
| `verifiscale.dataset` | One imported file / GL pull | kind (26), attachment, mapping, totals, balance flag, ack |
| `verifiscale.tb.line` | Trial balance line | lean, bulk-inserted |
| `verifiscale.gl.entry` / `verifiscale.gl.line` | Ledger entries / lines | lean, bulk-inserted, indexed |
| `verifiscale.control` | Control catalogue (143) | data file |
| `verifiscale.control.run` | One execution | categories, status, progress, totals |
| `verifiscale.control.finding` | Result | severity, legal ref, evidence, XAF impact |
| `verifiscale.is.*` | IS analyses + lines | override + reason, amount to add back |
| `verifiscale.return`, `verifiscale.payment.proof`, `verifiscale.is.instalment` | Returns | per tax type, per month |
| `verifiscale.reconciliation` (+ lines) | Reconciliations | kind, differences |
| `verifiscale.supplier.invoice` | Supplier invoices | checks art. 150 / L 8 bis |
| `verifiscale.insurer`, `verifiscale.donee` | Registries | **shared across companies** |
| `verifiscale.beac.rate` | Daily BEAC rate | **shared**, filled by a cron |
| `verifiscale.audit.log` | Append-only log | no write or unlink |

All business models have a `company_id` and a global multi-company rule. The shared registries have no company (or `company_id = False`) and are readable by everyone.

---

## 6. Security & isolation

### Privilege & roles (Odoo 19 privilege pattern; each role includes the one below)
| Role | Rights |
|------|--------|
| **Auditor** | Cases assigned to them or in their team: upload data, run controls, set verdicts and overrides |
| **Supervisor** | All cases of their team; **validate verdicts** ⏳ |
| **Team Lead** | Also **assign cases** and move them to *Rapport / Notifié / Clos* ⏳ |
| **Administrateur VerifiScale** | All cases of the company, invitations, registries, settings, case deletion (not an Odoo system admin) |

☑ Separate rights for the four roles, and brigade scoping (spec A4, Q6, Q7), were approved as built on 2026-12-04. They stay **configurable** (separate groups and rules).

### Record rules
- **Global** multi-company rule on every business model: `[('company_id', 'in', company_ids)]`. This fixes weakness 1, including access by URL, RPC and export.
- Brigade rule for Auditeur: `['|', ('auditor_ids', 'in', user.id), ('brigade_id.member_ids', 'in', user.id)]`.
- `@api.private` on every internal helper, so nothing is callable over RPC by accident.
- Tests always run as a **restricted user**, never as admin.

---

## 7. Integrations

| Integration | How | Control |
|-------------|-----|---------|
| **Anthropic API** (column reading, PDF/invoice/DMM reading, donation & personnel analysis) | `services/ai_reader.py`, using the model and key set in Settings | Off by default. Key visible to system admins only. Every call logged. ☑ Sending taxpayer documents approved, opt-in (Q9, 2026-12-04). |
| **BEAC rates** | Daily cron reading beac.int, stored in `verifiscale.beac.rate` | Fails safely: keeps the last known rate and posts an activity for the admins |
| **Email** | Odoo outgoing mail server + `mail.template` (invitations, notifications) | No passwords in emails |
| **Files** | `ir.attachment` | Company-scoped |
| **Same-instance ledger** | `services/gl_reader.py` | See §4.4 |
| **DGI API** | — | Out of scope for v1 |

---

## 8. Tech stack & Odoo 19 conventions

| Component | Choice |
|-----------|--------|
| Odoo | 19.0 Community, no changes to core |
| Python | 3.12 (Odoo 19 minimum: 3.10) |
| PostgreSQL | 16 (Odoo 19 minimum: 13) |
| Frontend | OWL 2 (only the mapping preview and reconciliation grids are custom) |
| Lint | pre-commit: ruff (lint + format), pylint-odoo, standard hooks |
| Version | `19.0.X.Y.Z`, bumped on every schema change, with a migration script per version |
| Language | ⏳ English source with `fr.po` (spec default) **or** French as the source (Q10) |
| Locale | XAF currency, DD/MM/YYYY |
| License | ⏳ LGPL-3 vs proprietary (Q11) |

### Odoo 19 rules
| ✅ Do | ❌ Don't |
|------|---------|
| `models.Constraint('UNIQUE(company_id, niu)', '…')` | `_sql_constraints` (silently ignored in 19) |
| `self.env.cr`, `self.env.context`, `self.env.uid` | `self._cr`, `_context`, `_uid` (deprecated) |
| `@api.private` on internal helpers | RPC-exposed helpers |
| `type='jsonrpc'` controllers | `type='json'` |
| `<list>` views, `invisible="…"` expressions | `<tree>`, `attrs=`, `states=` |
| `<group>` in search views without `expand`/`string` | `<group expand="0" string="…">` |
| `group_ids` on `res.users` | `groups_id` |
| Cron with progress notification and batch commits for long jobs | Long HTTP requests |
| Privilege + groups pattern for roles (`res.groups.privilege`, `privilege_id`, `user_ids`) | Unrelated flat groups, `users=` on groups |
| Window actions with `target` `current`/`new`/`fullscreen`/`main` | `target="inline"` (removed in 19, install fails) |
| `odoo i18n export -l fr_FR …` CLI | `--i18n-export` (old flag) |

---

## 9. Docker & dev workflow

| Service | Image | Notes |
|---------|-------|-------|
| `db` | `postgres:16` | volume `pgdata` |
| `odoo` | `FROM odoo:19.0` + OCA `web_responsive` | `./addons:/mnt/extra-addons`, `--dev=reload,xml,qweb`, ports 8069/8072, DB manager disabled (`list_db = False`); addons path `/mnt/extra-addons,/mnt/oca-addons` |
| `pgadmin` *(optional profile)* | `dpage/pgadmin4` | port 5050 |

Secrets go only in `.env`, never committed. The repo holds a `.env.example` with placeholders. The helper `scripts/dev.ps1` wraps the commands below (`up`, `install`, `upgrade`, `test`, `i18n`, `shell`, `logs`, `reset`) and creates `.env` with a random password on first use.

> Git Bash users: prefix commands that contain `/verifiscale` with `MSYS_NO_PATHCONV=1`, otherwise the path is rewritten and Odoo reports "Invalid tag".  PowerShell is unaffected.

Start the stack:
```powershell
docker compose up -d
```

Install the module in a dev database:
```powershell
docker compose run --rm odoo odoo -d verifiscale_dev -i verifiscale --stop-after-init
```

Upgrade after changes:
```powershell
docker compose run --rm odoo odoo -d verifiscale_dev -u verifiscale --stop-after-init
```

Run the tests:
```powershell
docker compose run --rm odoo odoo -d verifiscale_test -i verifiscale --test-enable --test-tags /verifiscale --stop-after-init
```

---

## 10. Phased build plan

Everything is built in the **same module**. Each phase adds menus, tabs and models. Legend: ☐ to do · ◐ in progress · ☑ done · ⏳ waiting on a decision or input

### Phase 0 — Foundations · S · ☑ done 2026-12-03
- ☑ Docker stack, `.env.example`, `.gitignore`, pre-commit, GitHub Actions (fresh install + upgrade + tests)
- ☑ `verifiscale` skeleton: manifest, app menu root, empty menus from §3, privilege + 4 groups, `fr.po`
- **Done when:** the app installs on an empty Odoo 19 CE database without warnings and CI is green.

### Phase 1 — Core: tenancy, taxpayers, cases · M · ☑ done 2026-12-04
- ☑ Brigade, taxpayer, audit case (per-company `CAS-YYYY-NNNN` sequence, statuses, LPF dates in order, chatter), case form tabs (empty placeholders), kanban by status
- ☑ Multi-company and brigade record rules; append-only audit log (create, status change, delete)
- ☑ **Access tests first:** company A cannot read, open, export or create in company B (spec story 13); 25 tests pass
- ☑ Demo data (1 brigade, 3 taxpayers, 3 cases), French translations
- **Done when:** spec stories 1, 2, 6 and 13 pass as automated tests.
- ⏳ **Provisional, to confirm against the current VerifiScale code or with the user:**
  - NIU format `^[A-Z]\d{12}[A-Z]$` (14 characters), unique per company
  - Case types: VGC, VP, CSP named; CI, CT, EF kept as codes only until their labels are confirmed
  - Statuses Planning → Fieldwork → Report → Notified → Closed; reopen by Administrator only
  - Transitions: Auditor starts fieldwork; Brigade Chief moves to report, notifies and closes (Q6/Q7)
  - LPF dates: notice, fieldwork start/end, reassessment notice, final notice
  - Auditor sees cases assigned to them, created by them, or in a brigade they belong to or lead

### Phase 2 — Data import pipeline · L · ☑ done 2026-12-04
- ☑ Dataset, TB, GL and fixed-asset line models (lean, bulk SQL insert); CSV/XLSX readers; heuristic column mapping (French and English headers)
- ☑ Mapping step with samples, preview and balance check; acknowledgement for unbalanced files; re-import replaces the previous dataset
- ☑ Files over 50,000 rows are queued and processed by a cron with progress
- ☑ Mapping grid: OWL widget `verifiscale_mapping_grid` (one card per column with samples, required badge, targets already used disabled), 2026-12-05

### Phase 2b — Same-instance General Ledger reading · S · ☑ done 2026-12-04
- ☑ Company setting, guard (Accounting installed + allowed), pull wizard, snapshot into GL and TB datasets, audit-log entry; menu hidden when unavailable; CI job with `account`

### Phase 3 — Controls A/B/C/D/H · L · ☑ done 2026-12-04
- ☑ Pure-Python `engine/` with `rates.py` and a control registry; catalogue synced from the code
- ☑ Run wizard, run and finding models, findings by severity, verdicts (dismiss needs a reason), supervisor validation
- ⏳ **34 controls** implemented (A01–A12, B01–B08, C01–C05, D01–D04 + D10, H01–H05), not the 143 of the current catalogue; results not yet compared with recorded outputs of the current app.

### Phase 4 — IS analyses, registries, BEAC rates · XL · ☑ done 2026-12-04
- ☑ 10 IS analysis kinds with line overrides and reasons; amount to add back feeds control C01
- ☑ Insurer and donee registries (shared); BEAC daily cron with fallback to the last rate and an admin activity on failure

### Phase 5 — Returns, proofs, reconciliations, supplier invoices · L · ☑ done 2026-12-04
- ☑ Returns (monthly, DMM, annual) per tax type with proofs, unpaid balance and late flag; IS instalments menu
- ☑ Reconciliations: TB vs GL, suppliers (40), customers (41), inventory, bank (52), IS instalments, VAT; refresh
- ☑ Supplier invoices with mandatory-mention checks and control D10
- Deviation: reconciliation lines use a standard list, not an OWL grid.

### Phase 6 — Optional AI reading · M · ☑ done 2026-12-04
- ☑ Settings (system admins): toggle, API key, model (default `claude-opus-5-5`); `services/ai_reader.py` through the official `anthropic` SDK, imported lazily
- ☑ Returns/DMM and supplier invoices (PDF or image), import column mapping; every call, failed ones too, in the audit log; tests mock the API
- ☐ Donations and personnel reading not built (their analyses come from the ledger).

### Phase 7 — Reports, invitations, audit log completion · M · ☑ done 2026-12-04
- ☑ Consolidated findings PDF (QWeb) and donations CSV, both logged as exports
- ☑ Invitation wizard (VeriFiscale admin): Odoo signup link, no password, one role, inviter's company only, optional brigade; logged
- ☑ Tests for stories 3, 5 and 12

### Phase 8 — Roles split & hardening · M · ☑ done 2026-12-04
- ☑ Supervisor validation; brigade chief transitions; assignment of auditors and brigade reserved to chiefs and admins
- ☑ Cases Dashboard (graph, pivot); indexes on hot filters
- ☑ End-to-end flow test as restricted users only (stories 14–16)
- ☑ Browser tour `verifiscale_audit_flow` as a restricted auditor (upload, mapping, run, findings); Chrome is optional in the image (`INSTALL_CHROME=1`, `docker-compose.browser.yml`) and CI builds with it, 2026-12-05
- ☑ A4/Q6/Q7 approved as built on 2026-12-04; the rules are in one place (`TRANSITIONS`, `ASSIGNMENT_FIELDS`).

### Decided with the user (2026-12-04)
- ☑ Role split and brigade scoping (A4, Q6, Q7): kept as built, four roles with brigades
- ☑ AI reading (Q9): taxpayer documents may be sent to Anthropic, opt-in per database (off by default, key set by a system admin, every call logged)
- ☑ Tax rates and limits in `engine/rates.py` for 2025: VAT 19.25 %, IS 33 % / 27.5 % (turnover ≤ 3 bn), minimum tax 2.2 % / 5.5 %, cash payments ≥ 100,000, small equipment ≥ 500,000, donations ≤ 0.5 % of turnover, shareholder interest ≤ BEAC + 2 points
- ☑ LPF and filing deadlines: notice ≥ 15 days, fieldwork ≤ 3 months, 30 days to reply, 4-year prescription, monthly returns by the 15th of the next month
- ☑ NIU format `^[A-Z]\d{12}[A-Z]$`, unique per company
- ☑ SYSCOHADA account prefixes of the IS analyses

### Aligned with the current VerifiScale app (2026-12-04, `verifiscale` 19.0.1.1.0)
- ☑ Control catalogue: all 143 entries loaded from `data/controls_catalog.json` (title, automated, data needed); legal references and severities copied from it; engine controls renamed to catalogue codes (`A13-1`, `F1`…), engine-only checks coded `-X<n>`; old codes archived on upgrade
- ☑ Depreciation: CGI art. 7 rate table with asset-name keywords and SYSCOHADA prefix fallback, ±0.5 point tolerance
- ☑ The 26 dataset kinds of the current app; old kinds mapped by `migrations/19.0.1.1.0`
- ☑ Case types CI (contrôle inopiné), CT (contrôle thématique), EF (enquête fiscale)
- ☑ Status flow with the **Contradictory** phase (Planning → Fieldwork → Contradictory → Report → Notified → Closed); LPF dates now include the taxpayer reply
- ☑ Supplier-invoice mentions split into catalogue controls F1, F2, F4, F5
- ☑ BEAC reader: TIAO read from the BEAC home page, as the current app does

### Catalogue coverage (2026-12-04, `verifiscale` 19.0.1.2.0)
- ☑ Every catalogue entry marked automatable has an engine check (127 entries), except **H8** (penalty rate of 30/100/150 % depends on the auditor's good-faith assessment of the reassessed tax)
- The 15 entries the catalogue marks manual stay manual: A6, A7, A10, A11, B1, B2, B5, B6, B7, B10, C8, D8, D13, E9, F15
- ☑ Payroll registers are read line by line (`verifiscale.payroll.line`); supplier invoices capture every legal mention (CGI art. 150) and the context of CGI art. 143; returns cover CNPS, CFC, FNE, RAV, rent withholding, IRCM, patente, property tax, stamp duty, annual IS, and tax notices
- Each check's limits (data not captured, approximations) are in its docstring

### Confirmed with the user (2026-12-04)
- ☑ VAT deduction deadline: 31 Dec of invoice year + 2 (F10)
- ☑ Late interest: each started month counts in full, 1.5 %, capped at 50 % (H7)
- ☑ IS instalments: 2.2 % (actual regime) / 5.5 % (simplified) of monthly turnover (C2, G11); the catalogue's "¼ of IS N-1" is outdated
- ☑ RAV scale, CFC employer 1.5 %, patente of N assessed on turnover of N-1
- ☑ Accounts where the catalogue differs from SYSCOHADA Révisé: 4451 VAT on assets (catalogue 4456), 4449 VAT credit (4431), rents 6221/6222 (6232 is leasing), land 22 (21)

### Decided with the user (2026-12-05)
- ☑ Users (Q2): **audit and accounting firms**. Brigades are shown as **teams** (technical names unchanged); the LPF procedure tab and the H controls are **optional per company** (Settings → Audit Procedure, on by default)
- ☑ One organisation = one Odoo company (Q5)
- ☑ Licence stays **LGPL-3** (Q11)
- ☑ Rent withholding (E16): 5 % for an individual landlord, 10 % for any other, exempt landlords recorded by the auditor
- ☑ Patente (I2): rate entered per taxpayer for its activity class; the scale by class is not modelled

### Completed (2026-12-05, `verifiscale` 19.0.1.4.0)
- ☑ Captured data: shareholders with holding % (C14-2/3 ≥ 25 %, C18 ≥ 10 %), landlords with status (E16 per landlord), expatriate flag on payroll lines (C13), patente rate and class on the taxpayer (I2), sector benchmarks table (G3, G10; ships empty)
- ☑ The eight remaining tabular kinds read line by line: FEC and journals (into the ledger; one source of entries per year: GL, else FEC, else journals), supplier and customer sub-ledgers, aged balances, bank statements, inventory listing; reconciliations against the TB and engine-only checks A-X5, A-X6, G-X1 to G-X5
- ☑ Realistic trial: a seeded trading company (5,955 ledger lines, 114 returns, 246 payroll lines) with 33 irregularities, all caught; false positives on clean books brought from 51 to the 5 expected informational findings; locked in by `tests/test_realistic.py`; demo loader `scripts/load_demo_case.py`
- ☑ Migration from the old app: `scripts/legacy_export.py` (old database and files to one archive, no passwords) and the admin wizard *Import from the old VerifiScale* (organisation → company, users matched by email or invited, verdicts kept as overrides)
- ☑ Production deployment: `docker-compose.prod.yml` (PostgreSQL, Odoo, Caddy HTTPS), backup and deploy scripts, [DEPLOYMENT.md](DEPLOYMENT.md)

### Still open
- Needs the user: production server, domain, SMTP account; access to the old server to run the export and the switchover date; AI reading checked with the user's own Anthropic key
- H8 stays manual (penalty rate depends on the auditor's good-faith assessment)
- Known overlaps reported by the trial, kept for now: E13 and E14 on the same missing CNPS month; E10 (twice) and G7 on the same unpaid bonuses; the VAT reconciliation still reads VAT after settlement entries (D controls use `cat_d.vat_books`); a comparative N-1 trial balance adds its year to the case
---

## 11. Testing strategy & open technical questions

### Test entry points (from the spec)
| Entry point | Proves |
|-------------|--------|
| Engine functions on sample data (no database) | Same results as today, including around the 100k and 500k XAF thresholds |
| Dataset mapping preview + confirm | Row counts, totals, balance check; a re-import replaces the old lines |
| Case *Run controls* | A run is recorded, findings are saved, totals are correct |
| Each IS analysis + override | The amount to add back changes on override |
| Restricted user of another company or brigade | Isolation holds (stories 13, 14) |
| Browser tour | Upload → mapping → run controls → findings, as a restricted user |

All tests are tagged `verifiscale`, `post_install`, `-at_install` and run as restricted users. CI does a **fresh install and an upgrade**.

### Open technical questions (from the spec, limited to what affects the build)
| # | Question | Affects |
|---|----------|---------|
| Q2 | ☑ Decided 2026-12-05: audit and accounting firms; teams, LPF tab optional per company | Roles, teams, LPF tab |
| Q5 | ☑ Decided 2026-12-05: one organisation = one Odoo company | Multi-company design |
| Q6/Q7 | ☑ Decided 2026-12-04: keep brigades and separate Superviseur and Chef de brigade rights | Phase 8 |
| Q9 | ☑ Decided 2026-12-04: Anthropic kept, opt-in per database with the client's own key | Phase 6 |
| Q10/Q11 | Source English with French translation; ☑ licence LGPL-3 (2026-12-05) | Manifest, i18n |
| — | Full list of the 26 file kinds, case statuses and IS analysis fields | Phases 1–4: read from the current VerifiScale code |
| — | `queue_job` vs native cron for large imports | Phase 2 |

---

## 12. Progress log

| Date | Change |
|------|--------|
| 2026-12-03 | First roadmap (multi-module draft) |
| 2026-12-03 | Rewritten from the *Specification & Migration Plan*: **single `verifiscale` module**, capabilities, menu and tab structure, phases aligned to the spec's user stories |
| 2026-12-03 | **Phase 0 done:** Docker stack (Odoo 19 + Postgres 16), pre-commit (ruff, pylint-odoo), CI (lint, fresh install + tests, upgrade), `verifiscale` 19.0.0.1.0 with privilege + 4 roles, menu skeleton, settings app block, fr.po, 3 passing tests |
| 2026-12-03 | Menu layout 1 (Accounting style) applied: Dashboard, Cases, Audit, Compliance, Reporting, Configuration |
| 2026-12-03 | Full-screen app home page via OCA `web_responsive` 19.0 (pinned commit `caa6808`, baked into the Docker image, installed alongside `verifiscale`) |
| 2026-12-04 | **Phase 1 done:** brigades, taxpayers (NIU), audit cases (sequence, status flow with role checks, LPF dates, kanban, tabs), append-only audit log, company and brigade record rules, demo data, French translations; `verifiscale` 19.0.0.2.0, 25 passing tests |
| 2026-12-04 | **Phases 2 and 2b done:** import pipeline (CSV/XLSX, mapping, balance check, queued large files) and same-instance General Ledger reading |
| 2026-12-04 | **Phase 3 done:** controls engine, 34 controls in categories A, B, C, D, H, verdicts and supervisor validation |
| 2026-12-04 | **Phase 4 done:** 10 IS analyses with overrides, insurer and donee registries, BEAC daily rate |
| 2026-12-04 | **Phase 5 done:** returns, payment proofs, 7 reconciliations, supplier invoice checks (D10) |
| 2026-12-04 | **Phase 6 done:** optional AI reading through the Claude API (`anthropic` SDK, off by default, logged) |
| 2026-12-04 | **Phase 7 done:** findings PDF, donations CSV, invitation wizard (`auth_signup`) |
| 2026-12-04 | **Phase 8 done:** Cases Dashboard, chief-only assignment, indexes, end-to-end flow test; `verifiscale` 19.0.1.0.0, 98 passing tests, French translations refreshed (625 of 626 strings) |
| 2026-12-04 | **Provisional items aligned with the current app:** 143-entry catalogue, CGI depreciation table, 26 dataset kinds, Contradictory phase, taxpayer-reply date, BEAC reader; `verifiscale` 19.0.1.1.0, 102 passing tests |
| 2026-12-04 | **All automatable catalogue controls implemented** (all but H8), payroll register import, invoice mentions and new tax types; `verifiscale` 19.0.1.2.0, 215 passing tests |
| 2026-12-04 | **VAT returns carry the collected / deductible split** (goods and services, fixed assets, credit brought forward): D22–D24, D26 and the VAT reconciliation compare it exactly; `verifiscale` 19.0.1.3.0, 219 passing tests |
| 2026-12-05 | **Everything left that needs no outside input:** captured data (shareholders, landlords, expatriates, patente, sector benchmarks), the eight remaining file kinds read line by line, realistic trial with false positives fixed, migration export and import wizard, production deployment files, OWL mapping grid and browser tour, teams and optional LPF procedure for firms; `verifiscale` 19.0.1.4.0, 311 passing tests |
| 2026-12-27 | **CGI 2026 update** (`verifiscale` 19.0.1.5.0): reduced VAT rate of 10 % from 2026 (D1), dividend IRCM at 11 % for turnover ≤ 3 bn and 33 % for tax-haven shareholders (G12), separate 5 % limit for elite sports donations (C9 and the donations analysis), IGS regime (2.2 % public withholding in E5, no VAT in D2); full CGI 2026 and SYSCOHADA texts under `docs/`, project instructions in `CLAUDE.md` |

### References
- *VerifiScale on Odoo 19 — Specification & Migration Plan* ([PDF](VerifiScale%20on%20Odoo%2019%20%E2%80%94%20Specification%20%26%20Migration%20Plan.pdf))
- [Odoo 19.0 ORM changelog](https://www.odoo.com/documentation/19.0/developer/reference/backend/orm/changelog.html)
- [Odoo 19.0 developer documentation](https://www.odoo.com/documentation/19.0/developer.html)
- [Odoo 19.0 source install](https://www.odoo.com/documentation/19.0/administration/on_premise/source.html)
