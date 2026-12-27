# VeriFiscale: project instructions

VeriFiscale is a tax-audit workspace for audit and accounting firms in **Cameroon**, built as **one Odoo 19 Community module** (`addons/verifiscale`). It applies the **Cameroon General Tax Code (CGI)**, the **Tax Procedures Book (LPF)** and the **SYSCOHADA révisé** accounting framework. Read [README.md](README.md), [docs/ROADMAP.md](docs/ROADMAP.md) and [docs/CONVENTIONS.md](docs/CONVENTIONS.md) before changing code.

## Ground rules
- One module only, organised into menus and tabs. Do not split it into several modules.
- Odoo 19 rules and naming are in [docs/CONVENTIONS.md](docs/CONVENTIONS.md). `engine/` is pure Python with no Odoo imports.
- Every rate, threshold and deadline lives in `addons/verifiscale/engine/rates.py` (plus the `DEFAULTS` of each `engine/controls/cat_*.py`). A yearly finance-law change is an edit there, a year override in `BY_YEAR`, and a module version bump.
- Every finding carries a legal reference (`CGI art. …`, `LPF art. L …`, `SYSCOHADA art. …`). Take the article number from the full texts below, not from memory.
- Do not change a rate the owner has confirmed without asking. The values are the **CGI 2025** rates confirmed on 2026-12-04, updated to the **CGI 2026** text on 2026-12-27 at the owner's request. When a later text differs, propose the change and wait.
- Rules a Finance Law introduces apply from that fiscal year on, through `BY_YEAR` in `rates.py`. The LF 2026 circular (in `docs/cgi-2026/50-annexe-2-textes-reglementaires.md`, from the line "La présente circulaire précise les modalités d'application des dispositions fiscales nouvelles issues de la loi n° 2025/012") lists which articles changed in 2026.
- Run tests with Docker (`docker compose run --rm odoo odoo -d ci_test -i verifiscale --test-enable --test-tags /verifiscale --stop-after-init`), plus `pre-commit run --all-files`.

## Legal sources in this repository
| Source | Where | Language |
|--------|-------|----------|
| CGI 2026, full text (Books I–III, LPF, annexes) | [docs/cgi-2026/](docs/cgi-2026/README.md) | French |
| AUDCIF + SYSCOHADA révisé, full text | [docs/syscohada/](docs/syscohada/README.md) | French |

How to look something up: `grep -n "^### Article 17 bis" docs/cgi-2026/*.md`, `grep -n "^### Article L 24" docs/cgi-2026/*.md`, `grep -nE "^4452 " docs/syscohada/*.md`. Then read the lines that follow. These are machine conversions with known flaws (tables lose their layout, and LPF art. L 95–L 97 have interleaved columns), so check against the official PDF before you encode a value. Each folder's README lists the flaws.

## CGI 2026: key rules for the controls
CAC = *centimes additionnels communaux*, a 10 % surcharge on the principal tax. The module stores rates **with CAC included**.

| Topic | 2026 rule | Article | Module value |
|-------|-----------|---------|--------------|
| Corporate tax (IS) | 30 % (+CAC = 33 %); 25 % (+CAC = 27.5 %) if turnover ≤ 3 bn XAF; rate of 1 Jan 2014 for special regimes; base rounded down to 1,000 XAF | art. 17, 17 bis | `is_rate` 0.33, `is_rate_reduced` 0.275 ✔ |
| Reassessment under special regimes | Taxed at the ordinary IS rate in case of fraud or misuse | art. 17 ter | not modelled |
| Digital firms with significant presence | IS of 3 % of gross Cameroon revenue | art. 17 quater | not modelled |
| Annual IS return | 15 March (large companies), 15 April (medium companies and specialised centres) | art. 18 | |
| IS monthly instalment | 2 % of monthly turnover +CAC (2.2 %), paid by the 15th of the next month; IGS taxpayers 2 % +CAC; 14 % of gross margin (+CAC) for regulated-margin distributors; 10 % (20 % forestry) for firms not on a tax-office file | art. 21 | |
| Minimum tax (*minimum de perception*) | 2 % (or 14 % of gross margin) of prior-year turnover +CAC; simplified regime 5 % +CAC | art. 22–23 | `minimum_tax_rate` réel 0.022, simplifié 0.055, IGS 0.022 ✔ |
| Cash payments | Expenses ≥ 100,000 XAF per operation paid in cash are not deductible; VAT on them is not deductible either | art. 7, 143 | `cash_payment_limit` 100,000 ✔ |
| Donations | Deductible up to 0.5 % of turnover (approved bodies in Cameroon); a separate limit of 5 % for elite sports clubs and approved sports bodies | art. 7 A-5 | `donation_turnover_ratio` 0.005, `donation_sports_turnover_ratio` 0.05 (donee flag "Elite Sports") ✔ |
| Shareholder loan interest | Deductible up to the BEAC advance rate + 2 points; for ≥ 25 % shareholders also capped at 1.5 × equity (thin cap) and 25 % of pre-tax profit before interest and depreciation | art. 7 B | margin 0.02, ratios 0.25 ✔ |
| Foreign pension contributions | Employer contributions paid abroad deductible up to 15 % of base salary | art. 7 A-1 | `EXPAT_PENSION_RATIO` 0.15 ✔ |
| IRPP on salaries | Scale 10 % to 2 M, 15 % to 3 M, 25 % to 5 M, 35 % above, +CAC | art. 69 | `irpp_scale` ✔ |
| IRPP on business income | IS rate; at least 2 % of turnover +CAC | art. 69 (2) | |
| Investment income (IRCM) | 15 % (+CAC 16.5 %); 10 % (+CAC 11 %) for dividends of companies with turnover ≤ 3 bn XAF; 30 % (+CAC 33 %) to tax havens | art. 70 | `ircm_dividend_rate` 0.165, `_reduced` 0.11, `ircm_tax_haven_rate` 0.33 (shareholder flag "Tax Haven") ✔ |
| Withholding on public procurement | 5 % +CAC on invoices < 5 M XAF whatever the regime; 2 % +CAC for IGS taxpayers | art. 92 | 0.055, IGS 0.022, limit 5 M ✔ |
| Withholding on fees | 5 % on fees and commissions of liberal professions | art. 92 bis | 0.05 ✔ |
| VAT | 17.5 % (+CAC = 19.25 %); reduced rate 10 % from 2026 (social-housing loans, sales and rentals; exempt until 2025); zero rate 0 % | art. 142 | `vat_rate` 0.1925; `vat_reduced_rates` (0.10, 0.11) from 2026 ✔ |
| VAT payment and withholding | Paid when the return is filed; withheld at source by the State and listed bodies | art. 149 | |
| Excise duties | 50 / 30 / 25 / 12.5 / 5 / 2 % | art. 142 | |
| TSR (payments to non-residents) | 15 % general, 10 % medium, 3 % reduced; paid by the 15th of the next month | art. 225–228 | `tsr_rates` ✔ |
| Electronic invoicing | Invoicing and production tracked electronically by the DGI; non-compliant invoices are penalised | LPF art. L 8 bis | controls C6, F7 |

### LPF (tax procedures)
| Topic | 2026 rule | Article | Module value |
|-------|-----------|---------|--------------|
| Audit notice | Sent at least 15 days before the first visit, with mention of the right to an adviser and of the taxpayer charter, on pain of nullity | L 13 | `lpf_notice_min_days` 15 ✔ |
| Postponement | Taxpayer may ask within 15 days of the notice; the administration must accept it expressly | L 14 | |
| Written requests | Taxpayer answers within 30 days, otherwise taxation by default | L 22 | |
| Reassessment notice | Within 60 days of the end of fieldwork (closing report), on pain of nullity; taxpayer replies within 30 days | L 24 | `lpf_reply_days` 30 ✔ |
| Statute of limitations | Until the end of the 4th year after the year the tax became due; interrupted by the audit notice, a reassessment notice or an acknowledgement | L 34, L 35 | `lpf_prescription_years` 4 ✔ |
| Late-payment interest | 1.5 % a month, capped at 50 % | L 95, L 98 | |
| Penalties | Fixed fines of 1 M XAF (after formal notice), up to 5 M XAF for refusing to provide information, 50 M XAF for transfer-pricing documentation | L 99, L 104 | H8 is not automated (depends on good or bad faith) |
| On-site fieldwork length | At most 3 months from the effective start (closing report of L 19), extended by 9 months for transfer-pricing audits or treaty information requests; suspended by document requests | L 40 | `lpf_fieldwork_max_months` 3 ✔ (extensions not modelled) |

### Assumptions in the CGI 2026 update
- The VAT code does not say whether the CAC is added to the 10 % reduced rate: D1 accepts both 10 % and 11 % and lists those entries apart, without impact, for the auditor to check eligibility.
- The 10 %/30 % dividend rates, the 5 % sports-donation limit and the 2 % IGS withholding are not in the LF 2026 circular, so they predate 2026. Their start year is not in the code, so they apply to every year. If an audited year predates one of them, add a `BY_YEAR` entry.
- IGS taxpayers are treated like the other non-real regimes: they do not charge VAT (D2).

## SYSCOHADA révisé: key rules
| Topic | Rule | Reference |
|-------|------|-----------|
| Who keeps accounts | Every entity covered by the OHADA Uniform Acts, public or private, profit or non-profit, except those under public accounting rules | AUDCIF art. 1–2 |
| Accounting principles | Prudence, regularity, sincerity, transparency; double entry; dated, kept and filed supporting documents; chronological recording; in the official language and legal currency | AUDCIF art. 3, 17 |
| Full set of statements | Balance sheet, income statement, cash-flow statement and notes, which form one whole and give a true and fair view | AUDCIF art. 8 |
| Normal System vs SMT | Normal System by default; the Minimal Cash System (SMT) for small entities with turnover below 60 M XAF (trading), 40 M (crafts) or 30 M (services) | AUDCIF art. 11, 13 |
| Retention | Books and supporting documents kept for 10 years | AUDCIF art. 24 |
| Listed or public-offering entities | IFRS financial statements, in addition | AUDCIF art. 8 |
| Chart of accounts classes | 1 Long-term funds (equity, borrowings, provisions for risks); 2 Fixed assets; 3 Inventories; 4 Third parties (incl. accruals); 5 Cash; 6 Ordinary expenses; 7 Ordinary income; 8 Other expenses and income (HAO, profit-sharing, income tax); 9 Off-balance-sheet commitments and cost accounting (optional) | SYSCOHADA Title VII |
| HAO vs ordinary | HAO = non-recurring items outside ordinary activity (disposals of fixed assets, restructuring, disasters). An exceptionally large ordinary item stays ordinary. A prior-year omission is booked in the ordinary accounts of the year it is corrected | Title VII, class 8 |
| Cash accounts | No netting of debit and credit balances of class 5 on the balance sheet | Title VII, class 5 |
| Debt waivers | Received: account 846; granted: account 836 | Title VII, class 4 |
| Component approach | A fixed asset is split into significant parts with different useful lives | Title VII class 2; Title VIII ch. 4 |
| Statement models and mapping | Normal System balance sheet, income statement, cash-flow statement, notes, and the line-to-account mapping table | Title IX (ch. 3–7) |

For any other accounting question, such as leases, provisions, grants, foreign currency, long-term contracts, revaluation or first application, read the matching chapter of [Title VIII](docs/syscohada/23-titre-8-operations-specifiques.md).
