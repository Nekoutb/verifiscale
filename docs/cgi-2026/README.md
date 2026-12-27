# Cameroon General Tax Code (CGI) 2026: full text

The full text of the *Code Général des Impôts*, edition 2026 (updated to 1 January 2026, published by the DGI on www.impots.cm), converted from the official 906-page PDF into searchable Markdown. The text is in French, as published.

| File | Content |
|------|---------|
| [10-livre-premier-titre-1-impots-directs.md](10-livre-premier-titre-1-impots-directs.md) | Preliminary book; Book I Title I: corporate income tax (IS, art. 1–24), personal income tax (IRPP, art. 25–90), common provisions and incentives |
| [11-livre-premier-titre-2-tva-accises.md](11-livre-premier-titre-2-tva-accises.md) | Book I Title II: VAT and excise duties (art. 125–153) |
| [12-livre-premier-titres-3-5-taxes-diverses.md](12-livre-premier-titres-3-5-taxes-diverses.md) | Book I Titles III–V: other taxes, incl. the special income tax (TSR, art. 225–228), money-transfer tax, specific regimes (oil, mining, forestry, concessions, investment) |
| [13-livre-premier-titre-6-enregistrement-timbre.md](13-livre-premier-titre-6-enregistrement-timbre.md) | Book I Title VI: registration duties, stamp duty, curatorship |
| [20-livre-deuxieme-procedures-fiscales.md](20-livre-deuxieme-procedures-fiscales.md) | Book II: tax procedures (LPF, art. L 1 and following): audits, reassessment, penalties, collection, disputes |
| [30-livre-troisieme-fiscalite-locale.md](30-livre-troisieme-fiscalite-locale.md) | Book III: local taxation (patente/business licence, art. C …, CAC, local taxes) |
| [40-annexe-1-textes-legislatifs.md](40-annexe-1-textes-legislatifs.md) | Annex 1: legislative texts (CFC and FNE laws, finance-law provisions, investment incentives ordinance, PPP law, etc.) |
| [50-annexe-2-textes-reglementaires.md](50-annexe-2-textes-reglementaires.md) | Annex 2: regulations (decrees, orders, circulars, model documents) |

## How to search
- Every article detected as a heading starts with `### `, for example `### Article 17 bis` or `### Article L 24`. Run `grep -n "^### Article 92" docs/cgi-2026/*.md` and read from that line.
- Some articles begin in the middle of a paragraph and have no heading (for example `Article 149 quinquies`, `Article L 35 (nouveau)` inside L 34). If a heading search finds nothing, search the plain text: `grep -n "Article 149 quinquies" docs/cgi-2026/*.md`.
- Book III articles are numbered `C 1`, `C 2` and so on. The annexes restart their own numbering for each law or decree, so always check which law an `### ARTICLE 17` belongs to.

## Known flaws of the conversion
The text was extracted automatically with `pdftotext`, then the paragraphs were rejoined by a script. It is a working copy, not the official text:
- The PDF is set in two columns. In a few places, especially the penalty articles **L 95 to L 97** in Book II, sentences from the two columns are interleaved. Read those articles in the PDF.
- Tables (rate scales, tariffs, the depreciation table in art. 7) lost their layout: the values are there, but rows and columns run together.
- Headings and footnotes sometimes land in the middle of a paragraph.

Before you encode a rate, threshold or deadline from this text, check it against the official PDF (*Code Général des Impôts 2026*, DGI, www.impots.cm). The PDF is not stored in this repository.
