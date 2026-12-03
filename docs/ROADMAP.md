# VeriFiscale — Development Roadmap

> **Status:** Planning · **Target platform:** Odoo 19.0 Community Edition · **First jurisdiction:** Cameroon
> This is the main planning document. Update it whenever a phase starts, finishes or changes scope (see the [Progress log](#13-progress-log)).

---

## Table of contents
1. [Vision & scope](#1-vision--scope)
2. [Tech stack & versions](#2-tech-stack--versions)
3. [Repository layout](#3-repository-layout)
4. [Architecture](#4-architecture)
5. [Data model (draft)](#5-data-model-draft)
6. [Security model](#6-security-model)
7. [Integration contracts](#7-integration-contracts)
8. [Coding conventions (Odoo 19)](#8-coding-conventions-odoo-19)
9. [Docker & dev workflow](#9-docker--dev-workflow)
10. [Phased roadmap](#10-phased-roadmap)
11. [Testing strategy](#11-testing-strategy)
12. [Risks & open questions](#12-risks--open-questions)
13. [Progress log](#13-progress-log)

---

## 1. Vision & scope

**VeriFiscale** is a fiscal verification application built on Odoo 19 Community. It **collects financial and tax data**, **normalises** it, and **checks it against tax rules**, starting with the **Cameroon tax code** (Code Général des Impôts, DGI and the SYSCOHADA framework). It then produces audit results, anomalies and reports.

### Operating modes
| Mode | Description |
|------|-------------|
| **Standalone** | VeriFiscale runs on its own Odoo instance, without the Accounting app. Data arrives through the **REST API** or **file uploads** (CSV/XLSX). |
| **Same-instance** | VeriFiscale is installed alongside Odoo Accounting. If an authorised person **allows** it, it reads the **General Ledger** directly in read-only mode. |
| **Remote Odoo** *(later)* | VeriFiscale pulls ledger data from *another* Odoo instance over RPC. |

### In scope (v1)
- Intake: API, file upload, and the same-instance General Ledger reader.
- Staging, normalisation and traceability of every imported record.
- A configurable rule engine, with Cameroon rules as a separate module.
- Results, anomalies, dashboards, and PDF/XLSX exports.
- Multi-company support, role-based access and a full audit trail.

### Out of scope (v1)
- Filing directly with DGI e-services (revisit once the DGI exposes a usable API).
- Writing to or correcting Odoo accounting data. VeriFiscale **never modifies** the ledger.
- Payroll and social contributions (CNPS). These may become a separate module later.
- Odoo Enterprise-only features.

### Waiting on the tax code document
The detailed rules and the final data model depend on the Cameroon tax code document the project owner will provide. Every place that depends on it is marked **⏳ TAX-CODE** in this file.

---

## 2. Tech stack & versions

| Component | Version / choice | Notes |
|-----------|------------------|-------|
| Odoo | **19.0 Community** | Official Docker image `odoo:19.0` |
| Python | **3.12** (Odoo 19 minimum: 3.10) | Supplied by the image |
| PostgreSQL | **16** (Odoo 19 minimum: 13) | `postgres:16` image |
| Containers | Docker + Docker Compose v2 | Same setup for dev and CI |
| Frontend | OWL 2, ES modules | Only for custom widgets and dashboards |
| Lint / format | `pre-commit`, `ruff`, `pylint-odoo`, `prettier` (XML/JS) | Run locally and in CI |
| Tests | `odoo-bin --test-enable --test-tags` | Run inside the container |
| Spreadsheet parsing | `openpyxl` (XLSX), stdlib `csv` | `openpyxl` already ships with Odoo |
| CI | GitHub Actions | Lint, then install, then test |

---

## 3. Repository layout

Target tree (built progressively; Phase 0 creates the skeleton):

```
VeriFiscale/
├── docker/
│   ├── Dockerfile              # FROM odoo:19.0 + extra pip deps
│   ├── odoo.conf               # addons_path, db filter, workers, etc.
│   └── entrypoint.sh           # optional: wait-for-db, auto-update in dev
├── docker-compose.yml          # services: odoo, db (+ optional pgadmin)
├── .env.example                # DB credentials, ports, admin password (no secrets committed)
├── addons/
│   ├── verifiscale_base/       # core models, security groups, menus, settings
│   ├── verifiscale_import/     # CSV/XLSX upload wizard, mapping templates, staging
│   ├── verifiscale_api/        # REST API controllers, API key auth, idempotency, audit
│   ├── verifiscale_account/    # OPTIONAL bridge: reads same-instance General Ledger
│   ├── verifiscale_rules/      # generic rule engine: rules, runs, results, anomalies
│   ├── verifiscale_cm/         # Cameroon tax rules & reference data  ⏳ TAX-CODE
│   └── verifiscale_reporting/  # QWeb PDF reports, XLSX exports, dashboards
├── docs/
│   ├── ROADMAP.md              # this file
│   ├── ARCHITECTURE.md         # (Phase 1) deeper design notes
│   ├── CONVENTIONS.md          # (Phase 0) coding rules extracted from §8
│   ├── DATA_MODEL.md           # (Phase 1) authoritative field-level model
│   └── API.md                  # (Phase 3) API reference + OpenAPI spec
├── scripts/                    # dev helpers (init db, run tests, lint)
├── .github/workflows/          # CI pipelines
├── .pre-commit-config.yaml
└── README.md
```

### Module dependency graph

```mermaid
graph TD
    base[verifiscale_base<br/>depends: base, mail]
    imp[verifiscale_import]
    api[verifiscale_api]
    acc[verifiscale_account<br/>+ depends: account<br/>auto_install]
    rules[verifiscale_rules]
    cm[verifiscale_cm]
    rep[verifiscale_reporting]

    base --> imp
    base --> api
    base --> acc
    base --> rules
    rules --> cm
    rules --> rep
```

**Design rules:**
- Core modules depend only on `base` and `mail`, so **VeriFiscale always runs standalone**.
- `verifiscale_account` is the only module that depends on `account`. It is declared `auto_install: True`, so it installs itself when both `verifiscale_base` and `account` are present.
- Country rules (`verifiscale_cm`) are kept separate from the engine (`verifiscale_rules`). Other jurisdictions can then be added as `verifiscale_<country>`.

---

## 4. Architecture

### Data flow

```mermaid
flowchart LR
    subgraph Intake
        A1[REST API<br/>verifiscale_api]
        A2[File upload<br/>verifiscale_import]
        A3[Same-instance GL reader<br/>verifiscale_account]
        A4[Remote Odoo connector<br/>Phase 7]
    end

    subgraph Staging
        B1[verifiscale.batch]
        B2[verifiscale.staging.line<br/>raw payload + errors]
    end

    subgraph Normalised
        C1[verifiscale.taxpayer]
        C2[verifiscale.transaction]
        C3[verifiscale.transaction.line]
    end

    subgraph Verification
        D1[verifiscale.rule]
        D2[verifiscale.check.run]
        D3[verifiscale.check.result]
    end

    subgraph Output
        E1[Dashboards]
        E2[PDF / XLSX reports]
        E3[API results endpoint]
    end

    A1 --> B1
    A2 --> B1
    A3 --> B1
    A4 --> B1
    B1 --> B2
    B2 -->|validate & map| C1
    B2 -->|validate & map| C2
    C2 --> C3
    C2 --> D2
    D1 --> D2
    D2 --> D3
    D3 --> E1
    D3 --> E2
    D3 --> E3
```

### Key principles
1. **Every channel goes through staging.** Raw data is stored unchanged in `verifiscale.staging.line` before it is mapped. This keeps traceability and lets rows be re-processed.
2. **Idempotency.** Each batch has a `source` and an `external_ref` that are unique together. Sending the same batch twice through the API or an upload returns the existing batch instead of creating a duplicate.
3. **Snapshots, not live links.** Even in same-instance mode, GL lines are **copied** into staging when they are pulled. An audit result can always be reproduced, even if the ledger changes afterwards.
4. **Multi-company.** Every business model has a `company_id`, and record rules filter by `company_ids`.
5. **Audit trail.** Batches, runs and results inherit `mail.thread` (chatter plus tracked fields). API and GL pulls are recorded in `verifiscale.access.log`.
6. **Long jobs run in the background.** Imports, GL pulls and rule runs over large sets use **Odoo 19 cron jobs with progress notification and batch commits**, never one long request.

### Same-instance General Ledger access (`verifiscale_account`)

Reading accounting data is **opt-in and controlled**:

| Control | Implementation |
|---------|----------------|
| Per-company switch | `res.company.verifiscale_gl_access_allowed` (Boolean, default `False`), shown in `res.config.settings` as "Allow VeriFiscale to read the General Ledger" |
| Who can switch it on | Only `account.group_account_manager` (accounting manager) |
| Who can pull | Members of the new group `verifiscale_account.group_gl_reader` |
| Scope | Wizard fields: journals, date range, **posted entries only** (`parent_state = 'posted'`), accounts (optional) |
| Read-only guarantee | The bridge only calls `search_read` / `read_group` on `account.move.line`, `account.move`, `account.account`, `account.tax` and `account.journal`. It has **no** write ACLs on `account.*` models. |
| Logging | Every pull creates a `verifiscale.access.log` entry (user, date, scope, row count, batch link) |
| Incremental sync | Cron resumes from the last `write_date` and the ID of the last line pulled, stored on a `verifiscale.gl.sync.state` record per company |

---

## 5. Data model (draft)

> ⚠️ **Provisional.** Field lists will be finalised in `docs/DATA_MODEL.md` once the tax code has been reviewed (⏳ TAX-CODE). All models use the `verifiscale.` prefix.

### `verifiscale_base`
| Model | Purpose | Key fields |
|-------|---------|------------|
| `verifiscale.taxpayer` | Entity being verified (company or person) | `name`, `niu` (Cameroon tax ID, unique per company), `rccm`, `tax_regime` (selection ⏳), `tax_center`, `partner_id` (optional link to `res.partner`), `company_id` |
| `verifiscale.fiscal.period` | Period under review | `name`, `date_from`, `date_to`, `period_type` (month/quarter/year), `state`, `company_id` |
| `verifiscale.transaction` | Normalised financial document (invoice, payment, journal entry) | `taxpayer_id`, `counterparty_niu`, `doc_type`, `doc_number`, `date`, `currency_id`, `amount_untaxed`, `amount_tax`, `amount_total`, `source_batch_id`, `source_ref`, `company_id` |
| `verifiscale.transaction.line` | Detail lines | `transaction_id`, `account_code`, `label`, `debit`, `credit`, `tax_code`, `tax_base`, `tax_amount` |
| `verifiscale.tax.code` | Reference tax codes (VAT, withholding, etc.) | `code`, `name`, `rate`, `tax_type`, `valid_from`, `valid_to` ⏳ |

### `verifiscale_import` / staging (shared with api, account)
| Model | Purpose | Key fields |
|-------|---------|------------|
| `verifiscale.batch` | One intake unit | `name` (sequence), `source` (`api`/`upload`/`gl_local`/`gl_remote`), `external_ref`, `state` (`draft→staged→validated→processed→error`), `line_count`, `error_count`, `company_id` |
| `verifiscale.staging.line` | Raw row | `batch_id`, `row_number`, `payload` (JSON), `state`, `error_message`, `transaction_id` |
| `verifiscale.import.template` | Column mapping for uploads | `name`, `file_type`, `mapping_line_ids`, `delimiter`, `date_format`, `decimal_separator` |

### `verifiscale_rules`
| Model | Purpose | Key fields |
|-------|---------|------------|
| `verifiscale.rule` | One verification rule | `code`, `name`, `description`, `legal_reference` (e.g. CGI article ⏳), `severity` (info/warning/blocking), `rule_type` (`python`/`domain`/`threshold`), `active`, `country_code` |
| `verifiscale.check.run` | One execution of a rule set | `period_id`, `taxpayer_ids`, `rule_ids`, `state`, `progress`, `started_at`, `finished_at` |
| `verifiscale.check.result` | Outcome per rule × record | `run_id`, `rule_id`, `transaction_id`, `status` (pass/fail/skip), `expected_value`, `actual_value`, `difference`, `message` |

### `verifiscale_api` / `verifiscale_account`
| Model | Purpose |
|-------|---------|
| `verifiscale.access.log` | Audit log of API calls and GL pulls |
| `verifiscale.gl.sync.state` | Incremental sync cursor per company (bridge only) |

Constraints are declared with `models.Constraint` (see §8). Examples: `UNIQUE(company_id, niu)` on taxpayer and `UNIQUE(company_id, source, external_ref)` on batch.

---

## 6. Security model

### Groups (in `verifiscale_base`)
| Group | Rights |
|-------|--------|
| `group_verifiscale_user` | Read taxpayers, transactions and results; upload files |
| `group_verifiscale_auditor` | User rights, plus launch check runs and comment on results |
| `group_verifiscale_manager` | Full configuration: rules, templates, periods, settings |
| `group_verifiscale_api` | Technical group for integration users; API endpoints only |
| `group_gl_reader` *(verifiscale_account)* | May pull General Ledger data, if the company allows it |

The groups form a hierarchy through `implied_ids`: Manager includes Auditor, which includes User. Users are assigned with the **Odoo 19 field name `group_ids`** (not `groups_id`).

### Rules
- Multi-company record rule on every business model: `[('company_id', 'in', company_ids)]`.
- `ir.model.access.csv` per module, with no unlinking of results or logs below Manager.
- Internal helper methods carry **`@api.private`**, so they cannot be called over RPC.
- API authentication uses **Odoo native API keys** (`res.users.apikeys`), sent as `Authorization: Bearer <key>`, and is checked against `group_verifiscale_api`.

---

## 7. Integration contracts

### REST API (`verifiscale_api`) — v1
Controllers use `type='http'`, `auth='none'` (with manual bearer-key auth) and `csrf=False`, with explicit JSON in and out. Odoo 19 renamed the RPC type `json` to `jsonrpc`; the public API does not use it.

| Method | Path | Purpose |
|--------|------|---------|
| `POST` | `/verifiscale/api/v1/batches` | Submit a batch of transactions (JSON). Requires the `Idempotency-Key` header. |
| `GET` | `/verifiscale/api/v1/batches/<id>` | Batch status and counts |
| `GET` | `/verifiscale/api/v1/batches/<id>/errors` | Staging-line errors |
| `POST` | `/verifiscale/api/v1/runs` | Start a check run |
| `GET` | `/verifiscale/api/v1/runs/<id>/results` | Paginated results |
| `GET` | `/verifiscale/api/v1/health` | Liveness check (no auth) |

**Error envelope:**
```json
{ "error": { "code": "VALIDATION_ERROR", "message": "…", "details": [ { "row": 12, "field": "niu", "issue": "invalid format" } ] } }
```
**Versioning:** the version is in the URL path (`/v1/`). Breaking changes go to `/v2/`. An OpenAPI 3 spec is kept in `docs/API.md`.

### File upload (`verifiscale_import`)
- Formats: CSV (UTF-8, `;` or `,`) and XLSX (first sheet or a named sheet).
- Downloadable template per `verifiscale.import.template`.
- Two-step wizard: **Upload & preview**, then **Validate & import**. Errors are shown per row and can be exported.

### Same-instance GL
See §4. Field mapping from `account.move.line` to `verifiscale.transaction.line`: `account_id.code`, `name`, `debit`, `credit`, `tax_ids`/`tax_line_id`, `tax_base_amount`, `partner_id.vat`.

---

## 8. Coding conventions (Odoo 19)

### Odoo 19-specific rules (sourced from the official changelog and migration guides)
| Topic | ✅ Do (Odoo 19) | ❌ Don't |
|-------|----------------|---------|
| SQL constraints | `_niu_uniq = models.Constraint('UNIQUE(company_id, niu)', 'NIU must be unique per company.')` | `_sql_constraints = [...]`, which Odoo 19 ignores or deprecates (the constraint is silently never created) |
| Env access | `self.env.cr`, `self.env.context`, `self.env.uid` | `self._cr`, `self._context`, `self._uid` (deprecated) |
| Legacy imports | `from odoo.fields import Domain` / `odoo.tools` | `odoo.osv` (deprecated) |
| RPC exposure | `@api.private` on internal public-named helpers | Public helpers that are callable over RPC by accident |
| JSON controllers | `type='jsonrpc'` (internal) or `type='http'` + JSON (REST) | `type='json'` |
| List views | `<list>` | `<tree>` |
| Visibility | `invisible="state != 'draft'"` | `attrs="{...}"`, `states=` |
| Search views | `<group>` without `expand`/`string` | `<group expand="0" string="Group By">` |
| User groups | `group_ids` on `res.users` | `groups_id` |
| Long jobs | Cron with progress notification and batch commits | One long-running request |
| Domains | Dynamic date expressions are allowed; remember `=` behaves like `in` | Assuming different semantics for `=`/`in` |
| Frontend | OWL 2 components, ES module `/** @odoo-module **/` assets | Legacy widgets |

### General conventions
- **Manifest version:** `19.0.MAJOR.MINOR.PATCH` (e.g. `19.0.1.0.0`). License `LGPL-3`.
- **File layout per module:** `models/`, `views/`, `security/`, `data/`, `demo/`, `wizard/`, `controllers/`, `report/`, `static/`, `tests/`, `i18n/`.
- **One model per Python file**, named after the model (`verifiscale_batch.py`).
- **XML IDs:** `view_<model>_<type>`, `action_<model>`, `menu_<area>`, `rule_<model>_company`.
- **i18n:** French (`fr.po`) first, English as the source strings.
- **Tests:** `@tagged('post_install', '-at_install', 'verifiscale')` so all project tests can be run with `--test-tags verifiscale`.
- **Commits:** Conventional-style prefixes `[ADD]`, `[FIX]`, `[IMP]`, `[REF]`, `[DOC]` (the Odoo community convention) followed by the module name.

These rules move to `docs/CONVENTIONS.md` in Phase 0.

---

## 9. Docker & dev workflow

### Services (`docker-compose.yml`)
| Service | Image | Ports | Volumes |
|---------|-------|-------|---------|
| `db` | `postgres:16` | — (internal) | `pgdata:/var/lib/postgresql/data` |
| `odoo` | build `docker/Dockerfile` (`FROM odoo:19.0`) | `8069:8069`, `8072:8072` | `./addons:/mnt/extra-addons`, `odoo-data:/var/lib/odoo`, `./docker/odoo.conf:/etc/odoo/odoo.conf` |
| `pgadmin` *(optional profile)* | `dpage/pgadmin4` | `5050:80` | — |

Configuration comes from `.env` (copied from `.env.example`, which is never committed with real values).

### Everyday commands (PowerShell)

Start the stack:
```powershell
docker compose up -d
```

Create a dev database and install the base module:
```powershell
docker compose run --rm odoo odoo -d verifiscale_dev -i verifiscale_base --stop-after-init
```

Upgrade a module after code changes:
```powershell
docker compose run --rm odoo odoo -d verifiscale_dev -u verifiscale_base --stop-after-init
```

Run the project test suite:
```powershell
docker compose run --rm odoo odoo -d verifiscale_test -i verifiscale_base --test-enable --test-tags verifiscale --stop-after-init
```

Follow the logs:
```powershell
docker compose logs -f odoo
```

In development, start Odoo with `--dev=all` (auto-reload Python and XML, QWeb debug) through the compose `command`.

---

## 10. Phased roadmap

Legend: ☐ to do · ◐ in progress · ☑ done · ⏳ blocked on input

### Phase 0 — Foundations
**Goal:** a reproducible dev environment and an empty module that installs.
- ☐ `docker/Dockerfile`, `docker/odoo.conf`, `docker-compose.yml`, `.env.example`
- ☐ `.gitignore`, `.pre-commit-config.yaml` (ruff, pylint-odoo, prettier)
- ☐ `addons/verifiscale_base` skeleton: manifest, `__init__`, an app menu root, security groups, an app icon
- ☐ `docs/CONVENTIONS.md` (extracted from §8)
- ☐ GitHub Actions: lint, then install `verifiscale_base`, then run tests
- ☐ `scripts/` helpers (PowerShell + sh)

**Definition of done:** `docker compose up` starts the stack, the VeriFiscale app appears in Apps and installs without warnings, and CI is green.

### Phase 1 — Core data model & UI
**Goal:** users can create taxpayers, periods and transactions by hand.
- ☐ Models: `verifiscale.taxpayer`, `verifiscale.fiscal.period`, `verifiscale.transaction`, `verifiscale.transaction.line`, `verifiscale.tax.code`
- ☐ List, form, search and kanban views; menus; sequences
- ☐ Security: ACLs, multi-company record rules, the group hierarchy
- ☐ Demo data (a fictitious Cameroonian company, NIU, a few invoices)
- ☐ `docs/DATA_MODEL.md`, `docs/ARCHITECTURE.md`
- ☐ Unit tests for constraints and computed fields

**Definition of done:** CRUD works across all models, the multi-company rule is tested, and there are no Odoo 19 deprecation warnings in the log.

### Phase 2 — Data intake: file uploads
**Goal:** bulk-load transactions from CSV or XLSX.
- ☐ `verifiscale_import`: batch, staging line, import template models
- ☐ Upload wizard (preview, then validate), per-row error reporting, error export
- ☐ Mapping engine: staging line to taxpayer, transaction and lines
- ☐ Background processing cron with progress for large files
- ☐ Sample templates and fixture files under `tests/data/`

**Definition of done:** a 10,000-row file imports in the background, bad rows are reported and the good ones processed, and re-uploading the same file is idempotent.

### Phase 3 — REST API
**Goal:** external systems push data and read results.
- ☐ `verifiscale_api`: bearer API-key auth, the endpoints in §7, the error envelope
- ☐ `Idempotency-Key` handling, payload size limits, basic rate limiting
- ☐ `verifiscale.access.log`
- ☐ `docs/API.md` with the OpenAPI 3 spec and curl/PowerShell examples
- ☐ HttpCase contract tests

**Definition of done:** an external client can submit a batch, poll its status and fetch results. Unauthorised calls are rejected and logged.

### Phase 3b — General Ledger bridge (same instance)
**Goal:** read Odoo Accounting data when it is allowed.
- ☐ `verifiscale_account` (depends on `verifiscale_base`, `account`; `auto_install`)
- ☐ Company setting "Allow VeriFiscale to read the General Ledger" (accounting manager only)
- ☐ `group_gl_reader`; pull wizard (journals, dates, posted only)
- ☐ Read-only mapping from `account.move.line` to staging, then normalised transactions
- ☐ Incremental sync cron with `verifiscale.gl.sync.state`
- ☐ Tests: access refused when the switch is off, refused without the group, and the ledger left unchanged after a pull

**Definition of done:** on a database with Accounting and demo entries, an allowed user pulls a period and sees matching totals (VeriFiscale debit/credit = GL debit/credit). With the setting off, the menu and actions are not available.

### Phase 4 — Rule engine
**Goal:** a generic, configurable verification pipeline.
- ☐ `verifiscale_rules`: rule, check run, check result models
- ☐ Rule types: threshold/comparison, domain-based, Python rule (sandboxed `safe_eval`)
- ☐ Run pipeline as a cron with progress and batch commits; re-runnable
- ☐ Results UI: pivot and graph by rule, severity and taxpayer; anomaly drill-down
- ☐ Generic sample rules (debit=credit balance, total = untaxed + tax, duplicate document numbers)

**Definition of done:** a run over 50,000 transaction lines finishes in the background, the results are reproducible, and the sample rules pass their tests.

### Phase 5 — Cameroon tax rules ⏳ TAX-CODE
**Goal:** encode the Cameroon tax code.
- ⏳ Review the tax code document and write a rule catalogue (`docs/RULES_CM.md`): rule, CGI article, formula, severity
- ⏳ `verifiscale_cm`: tax codes and rates (e.g. VAT and surcharges, withholding taxes, minimum tax, etc., as defined in the document), taxpayer regimes, NIU format validation
- ⏳ Implement the rules and a test case per rule with legal-reference fixtures
- ⏳ French labels and legal references on every result

**Definition of done:** every rule in the catalogue is implemented, tested and linked to its legal reference, and the project owner has reviewed the outputs.

### Phase 6 — Reporting & exports
- ☐ QWeb PDF audit report per taxpayer and period
- ☐ XLSX export of results and anomalies
- ☐ Dashboard (OWL 2): KPIs, anomaly trends, top failing rules
- ☐ Declaration helper exports ⏳ TAX-CODE (formats to be confirmed)

**Definition of done:** an auditor can produce a complete, branded audit pack for a period in one click.

### Phase 7 — Remote Odoo connector, hardening & release
- ☐ Connector to *other* Odoo instances (JSON-RPC/XML-RPC with an API key), reusing the Phase 3b mapping
- ☐ Performance: indexes, `read_group` aggregation, batch sizes
- ☐ Security review: ACL audit, API fuzzing, secrets handling
- ☐ Production Docker profile (workers, proxy mode, backups)
- ☐ User documentation (FR/EN), changelog, tag `19.0.1.0.0`

**Definition of done:** v1.0 is tagged, deployable from the documented steps, and has passed the security checklist.

---

## 11. Testing strategy

| Layer | Tool | Scope |
|-------|------|-------|
| Unit | `TransactionCase` | Constraints, computes, mapping functions, rule evaluation |
| Integration | `TransactionCase` + fixtures | Full import → normalise → run → results |
| HTTP / API | `HttpCase` | Auth, endpoints, error envelope, idempotency |
| Bridge | `TransactionCase` with `account` installed | Permission switch, read-only guarantee, totals reconciliation |
| UI *(selected)* | `HttpCase.start_tour` | Upload wizard, run launch |

- All tests are tagged `verifiscale` and run in CI on every push or pull request.
- Fixture files live in `addons/<module>/tests/data/`.
- Target: **≥ 80 % line coverage** on models and services (measured with `coverage run odoo-bin …` in CI).

---

## 12. Risks & open questions

| # | Risk / question | Impact | Mitigation / next step |
|---|-----------------|--------|------------------------|
| R1 | Tax code interpretation is ambiguous | Wrong audit results | Catalogue every rule with its article; the project owner reviews before implementation |
| R2 | Large data volumes (GL with millions of lines) | Slow runs or timeouts | Background crons, batch commits, SQL indexes, `read_group` aggregation |
| R3 | API exposed to the internet | Data leak | API keys, a dedicated group, rate limits, access log, HTTPS only behind a proxy |
| R4 | Reading GL data without proper consent | Compliance issue | Off by default, manager-only switch, dedicated group, logged pulls |
| R5 | Odoo 19 API drift (minor saas versions) | Breakage on upgrade | Pin the `odoo:19.0` image digest, run CI against the latest 19.0 |
| Q1 | Exact list of taxes and declarations in scope | Data model | ⏳ TAX-CODE |
| Q2 | Is VeriFiscale used by firms auditing *clients* (many taxpayers) or by companies auditing *themselves*? | Multi-taxpayer design | The model already supports many taxpayers per company; confirm |
| Q3 | Expected API clients and payload format | API contract | Confirm before Phase 3 |
| Q4 | Required output formats (DGI forms, DSF, etc.) | Reporting | ⏳ TAX-CODE |

---

## 13. Progress log

| Date | Phase | Change |
|------|-------|--------|
| 2026-12-03 | Planning | Roadmap created: Odoo 19 conventions researched, module architecture and phases defined, same-instance GL bridge added |

---

### References
- [Odoo 19.0 ORM changelog](https://www.odoo.com/documentation/19.0/developer/reference/backend/orm/changelog.html)
- [Odoo 19.0 developer documentation](https://www.odoo.com/documentation/19.0/developer.html)
- [Odoo 19.0 source install (Python/PostgreSQL requirements)](https://www.odoo.com/documentation/19.0/administration/on_premise/source.html)
- [Cybrosys — What developers need to know in Odoo 19](https://www.cybrosys.com/blog/overview-of-what-developers-need-to-know-in-odoo-19-technical-changes)
- [Deploymonkey — Migrate Odoo 18 to 19](https://deploymonkey.com/blog/migrate-odoo-18-to-19-complete-guide)
