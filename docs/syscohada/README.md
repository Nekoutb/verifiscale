# SYSCOHADA révisé: full text

The full text of the *Acte uniforme relatif au droit comptable et à l'information financière* (AUDCIF, adopted 26 January 2017) and the revised OHADA accounting system (SYSCOHADA révisé, in force since 1 January 2018 for individual accounts), converted from a 1,204-page PDF into searchable Markdown. The text is in French, as published.

| File | Content | PDF pages |
|------|---------|-----------|
| [10-acte-uniforme-audcif.md](10-acte-uniforme-audcif.md) | Uniform Act, Titles I–IV: who must keep accounts, organisation, the full set of financial statements, valuation rules, retention and audit of accounts, consolidated and combined accounts, penalties | 11–68 |
| [20-titre-5-cadre-conceptuel.md](20-titre-5-cadre-conceptuel.md) | Title V: conceptual framework (users, principles, definitions of assets and liabilities, recognition and measurement) | 69–140 |
| [21-titre-6-definitions.md](21-titre-6-definitions.md) | Title VI: glossary of terms | 141–214 |
| [22-titre-7-plan-de-comptes-et-fonctionnement.md](22-titre-7-plan-de-comptes-et-fonctionnement.md) | Title VII: chart of accounts (classes 1–9) and how each account works | 215–542 |
| [23-titre-8-operations-specifiques.md](23-titre-8-operations-specifiques.md) | Title VIII: specific operations (41 chapters: R&D, components, borrowing costs, leases, impairment, inventories, provisions, grants, foreign currency, long-term contracts, revaluation, post-closing events, mergers, first application…) | 543–961 |
| [24-titre-9-etats-financiers-systeme-normal.md](24-titre-9-etats-financiers-systeme-normal.md) | Title IX: financial statements of the Normal System (balance sheet, income statement, cash-flow statement, notes, line-to-account mapping) | 962–1050 |
| [25-titre-10-systeme-minimal-tresorerie.md](25-titre-10-systeme-minimal-tresorerie.md) | Title X: Minimal Cash System (SMT) for small entities | 1051–1063 |
| [26-titre-11-nomenclatures.md](26-titre-11-nomenclatures.md) | Title XI: nomenclatures (activities, products) | 1064–1105 |
| [30-titres-12-13-comptes-consolides-combines.md](30-titres-12-13-comptes-consolides-combines.md) | Titles XII–XIII: consolidated and combined accounts | 1106–1204 |

## How to search
- Uniform Act articles are headings: `grep -n "^### Article 13" docs/syscohada/10-acte-uniforme-audcif.md`.
- Each account of the chart is kept on its own line, starting with its number: `grep -nE "^(4452|6587) " docs/syscohada/*.md`. The account's description and how it works follow later in Title VII, under its class.
- Titles, chapters and sections are `## ` headings.

## Known flaws of the conversion
The text was extracted automatically with `pdftotext`, then the paragraphs were rejoined by a script. It is a working copy, not the official text:
- Tables (financial statement models, the line-to-account mapping, journal-entry examples in Title VIII) lost their layout.
- Some page banners and page numbers remain in the middle of paragraphs.
- The source PDF was supplied by the project owner. It is not stored in this repository. For anything that matters, check the official OHADA text (Journal Officiel de l'OHADA, www.ohada.org).
