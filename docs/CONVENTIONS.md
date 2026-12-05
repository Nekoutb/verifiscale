# VeriFiscale — Coding conventions

Rules for the single `verifiscale` module (Odoo 19.0 Community). The checks marked **(lint)** are enforced by pre-commit/CI; the rest are reviewed by hand.

## Odoo 19 rules (verified against the `odoo:19.0` image)
| ✅ Do | ❌ Don't |
|------|---------|
| `_niu_uniq = models.Constraint('UNIQUE(company_id, niu)', '…')` | `_sql_constraints` (ignored in 19) |
| `self.env.cr`, `self.env.context`, `self.env.uid` | `self._cr`, `self._context`, `self._uid` |
| `@api.private` on every internal helper with a public name | Helpers callable over RPC by accident |
| `type='jsonrpc'` controllers (internal), `type='http'` + JSON (REST) | `type='json'` |
| `<list>`, `invisible="state != 'draft'"`, `readonly="…"` | `<tree>`, `attrs=`, `states=` |
| `<group>` in search views without attributes | `<group expand="0" string="Group By">` |
| Roles: `res.groups.privilege` + groups with `privilege_id`, `implied_ids`, `user_ids` | Flat groups with `category_id`, `users=` |
| `group_ids` on `res.users` and `ir.ui.menu` | `groups_id` |
| Window action `target`: `current`, `new`, `fullscreen`, `main` | `target="inline"` (install fails) |
| Long jobs: cron with progress notification + batch commits | Long HTTP requests |
| `odoo i18n export -l fr_FR verifiscale` | `--i18n-export` |

## Module layout
```
addons/verifiscale/
  models/      one model per file, file named after the model (verifiscale_audit_case.py)
  engine/      pure Python, NO odoo imports; rates in engine/rates.py
  services/    adapters Odoo records <-> engine
  wizard/  views/  report/  security/  data/  demo/  static/src/  i18n/  migrations/  tests/
```

## Naming
| Item | Pattern | Example |
|------|---------|---------|
| Model | `verifiscale.<noun>` | `verifiscale.audit.case` |
| View | `view_<model>_<type>` | `view_verifiscale_audit_case_form` |
| Action | `action_<model>` | `action_verifiscale_audit_case` |
| Menu | `menu_verifiscale_<area>` | `menu_verifiscale_cases` |
| Group | `group_verifiscale_<role>` | `group_verifiscale_auditor` |
| Record rule | `rule_<model>_<scope>` | `rule_verifiscale_audit_case_company` |

## Versioning & migrations
- Manifest version `19.0.X.Y.Z`. Bump **Y** (or X) on every schema change and add `migrations/19.0.X.Y.Z/` scripts when data must move.
- Phase 0 = `19.0.0.1.0`; the first functional release will be `19.0.1.0.0`.

## Language
- Source strings in **English**; French in `i18n/fr.po` (Q10 in the roadmap may switch this).
- After adding strings: `./scripts/dev.ps1 i18n`, then merge the new entries into `fr.po`.
- Currency XAF, dates DD/MM/YYYY.

## Security
- Every business model has `company_id` and a **global** multi-company rule.
- Tests run as **restricted users** created with `new_test_user`, never as admin.
- No secrets in the repo: `.env` only (ignored by git).

## Tests
- Tag every class `@tagged('post_install', '-at_install', 'verifiscale')`.
- Run: `./scripts/dev.ps1 test` (fresh DB, install, run `/verifiscale`).
- CI runs a fresh install with tests and then an upgrade.
- Browser tours (`tests/test_tour.py`, `static/tests/tours/`) need Chrome, which the default image leaves out: Odoo then reports them as skipped. CI builds the image with `--build-arg INSTALL_CHROME=1` (Google Chrome from Google's apt repository, amd64 only). Locally, build that image once under its own tag and run the tours with it: `docker compose -f docker-compose.yml -f docker-compose.browser.yml build odoo`, then `docker compose -f docker-compose.yml -f docker-compose.browser.yml run --rm odoo odoo -d verifiscale_tour -i verifiscale --test-enable --test-tags /verifiscale:TestTour --stop-after-init` (drop the database first to rerun).

## Lint (lint)
- `pre-commit run --all-files` — ruff (lint + format, line length 100), pylint-odoo, whitespace/XML/YAML checks, private-key detection.

## Commits
- Odoo-style prefixes: `[ADD]`, `[FIX]`, `[IMP]`, `[REF]`, `[DOC]`, `[I18N]`, followed by `verifiscale:` and a short summary.

## Third-party add-ons
- Kept **outside** `addons/verifiscale` and never a dependency of it: VeriFiscale must still install on a bare Odoo 19 CE.
- Baked into the Docker image at `/mnt/oca-addons`, each pinned to a reviewed commit (`docker/Dockerfile`, `ARG OCA_*_REF`). Bump the pin deliberately, then rebuild and rerun the tests.
- Current list:

| Add-on | Source | Why |
|--------|--------|-----|
| `web_responsive` | OCA/web 19.0 @ `caa6808` (2026-11-11), LGPL-3 | Full-screen app home page and menu search, as in Odoo Enterprise |
