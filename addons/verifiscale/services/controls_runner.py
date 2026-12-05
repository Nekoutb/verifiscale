"""Adapter: Odoo case records → engine.CaseData → engine.run."""

from ..engine import core, rates

TB_FIELDS = [
    "account_code",
    "account_name",
    "opening_debit",
    "opening_credit",
    "period_debit",
    "period_credit",
    "closing_debit",
    "closing_credit",
]
GL_FIELDS = [
    "date",
    "journal",
    "entry_ref",
    "account_code",
    "account_name",
    "label",
    "partner",
    "debit",
    "credit",
]
FA_FIELDS = [
    "asset_code",
    "name",
    "account_code",
    "acquisition_date",
    "gross_value",
    "depreciation_rate",
    "depreciation_year",
    "accumulated_depreciation",
    "net_value",
]
PAYROLL_FIELDS = [
    "employee_id",
    "employee_name",
    "month",
    "gross_salary",
    "benefits_in_kind",
    "taxable_salary",
    "irpp_withheld",
    "cnps_employee",
    "cnps_employer",
    "cfc_employee",
    "rav",
]
LPF_FIELDS = [
    "date_notice",
    "date_fieldwork_start",
    "date_fieldwork_end",
    "date_reassessment",
    "date_taxpayer_reply",
    "date_final_notice",
]


def _lines(env, model, case, year, fields):
    datasets = env["verifiscale.dataset"].search(
        [
            ("case_id", "=", case.id),
            ("fiscal_year", "=", year),
            ("state", "=", "done"),
            (
                "kind",
                "=",
                {
                    "verifiscale.tb.line": "tb",
                    "verifiscale.gl.line": "gl",
                    "verifiscale.fa.line": "fa",
                    "verifiscale.payroll.line": "payroll",
                }[model],
            ),
        ]
    )
    if not datasets:
        return []
    rows = env[model].search_read([("dataset_id", "in", datasets.ids)], fields, order="id")
    for row in rows:
        row.pop("id", None)
        for key, value in row.items():
            if value is False and key not in ("date", "acquisition_date", "month"):
                row[key] = (
                    ""
                    if key
                    in (
                        "account_code",
                        "account_name",
                        "label",
                        "partner",
                        "journal",
                        "entry_ref",
                        "asset_code",
                        "name",
                        "employee_id",
                        "employee_name",
                    )
                    else 0.0
                )
            elif value is False:
                row[key] = None
    return rows


def build_case_data(case, add_backs=None):
    env = case.env
    years = list(range(case.year_from, case.year_to + 1))
    data = core.CaseData(years=years, rates=rates.get_rates(case.year_to))
    data.regime = case.taxpayer_id.regime or "reel"
    labels = {f: case._fields[f].get_description(env)["string"] for f in LPF_FIELDS}
    data.case = {f: case[f] or None for f in LPF_FIELDS}
    data.case.update({"case_type": case.case_type, "state": case.state, "date_labels": labels})
    for year in years:
        data.tb[year] = _lines(env, "verifiscale.tb.line", case, year, TB_FIELDS)
        data.gl[year] = _lines(env, "verifiscale.gl.line", case, year, GL_FIELDS)
        data.fa[year] = _lines(env, "verifiscale.fa.line", case, year, FA_FIELDS)
        data.payroll[year] = _lines(env, "verifiscale.payroll.line", case, year, PAYROLL_FIELDS)
    data.add_backs = add_backs if add_backs is not None else case._is_add_backs_by_year()
    if add_backs is None:
        for analysis in case.is_analysis_ids:
            data.analysed.setdefault(analysis.fiscal_year, set()).add(analysis.kind)
    for inv in case.supplier_invoice_ids:
        year = inv.invoice_date.year if inv.invoice_date else case.year_to
        data.invoices.setdefault(year, []).append(inv._engine_vals())
    data.returns = [
        {
            "id": r.id,
            "tax_type": r.tax_type,
            "document_kind": r.document_kind,
            "period": r.period,
            "fiscal_year": r.fiscal_year,
            "base": r.base,
            "tax_due": r.tax_due,
            "tax_paid": r.tax_paid,
            "date_filed": r.date_filed or None,
            "reference": r.reference or "",
            **{f: r[f] or 0.0 for f in core.VAT_SPLIT_FIELDS},
        }
        for r in case.tax_return_ids
    ]
    data.proofs = [
        {
            "return_id": p.return_id.id or None,
            "tax_type": p.tax_type,
            "date": p.date,
            "amount": p.amount,
            "reference": p.reference or "",
        }
        for p in case.payment_proof_ids
    ]
    taxpayer = case.taxpayer_id
    data.taxpayer = {
        "name": taxpayer.name or "",
        "niu": taxpayer.niu or "",
        "regime": taxpayer.regime or "reel",
        "sector": taxpayer.sector or "",
        "rccm": taxpayer.rccm or "",
        "capital": taxpayer.capital or 0.0,
    }
    return data


def run_controls(case, categories):
    data = build_case_data(case)
    return core.run(data, categories=categories)


def add_registries(env, data):
    """Registries and BEAC rates used by the IS analyses."""
    from ..engine.is_analyses import normalise_name  # noqa: PLC0415

    data.insurers = {
        normalise_name(name) for name in env["verifiscale.insurer"].sudo().search([]).mapped("name")
    }
    data.donees = {
        normalise_name(d.name): d.approved
        for d in env["verifiscale.donee"].sudo().with_context(active_test=False).search([])
        if d.active or not d.approved
    }
    Rate = env["verifiscale.beac.rate"]
    for year in data.years:
        rate = Rate._rate_at(f"{year}-12-31")
        if rate is not None:
            data.beac_rates[year] = rate
