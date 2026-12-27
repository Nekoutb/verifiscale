"""Adapter: Odoo case records → engine.CaseData → engine.run."""

from ..engine import core, is_analyses, rates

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
    "expatriate",
]
SUBLEDGER_FIELDS = [
    "side",
    "line_type",
    "partner_code",
    "partner_name",
    "account_code",
    "date",
    "journal",
    "entry_ref",
    "label",
    "due_date",
    "matching",
    "debit",
    "credit",
]
AGING_FIELDS = [
    "side",
    "partner_code",
    "partner_name",
    "account_code",
    "document_ref",
    "document_date",
    "due_date",
    "balance",
    "not_due",
    "due_1_30",
    "due_31_60",
    "due_61_90",
    "due_over_90",
    "due_older",
]
BANK_FIELDS = [
    "account_code",
    "line_type",
    "date",
    "value_date",
    "entry_ref",
    "label",
    "debit",
    "credit",
    "balance",
]
INVENTORY_FIELDS = [
    "item_code",
    "item_name",
    "account_code",
    "category",
    "location",
    "unit",
    "quantity",
    "unit_cost",
    "value",
]
# Accounting entries of a year come from ONE source, never merged (no double
# loading): the general ledger when there is one, else the FEC, else the
# journals (all the journal files of the year together).
ENTRY_SOURCES = ("gl", "fec", "journal")
LPF_FIELDS = [
    "date_notice",
    "date_fieldwork_start",
    "date_fieldwork_end",
    "date_reassessment",
    "date_taxpayer_reply",
    "date_final_notice",
]


def _datasets(env, case, year, kinds):
    return env["verifiscale.dataset"].search(
        [
            ("case_id", "=", case.id),
            ("fiscal_year", "=", year),
            ("state", "=", "done"),
            ("kind", "in", kinds),
        ]
    )


def _lines(env, model, case, year, fields, kinds=None):
    datasets = _datasets(
        env,
        case,
        year,
        kinds
        or (
            {
                "verifiscale.tb.line": "tb",
                "verifiscale.gl.line": "gl",
                "verifiscale.fa.line": "fa",
                "verifiscale.payroll.line": "payroll",
            }[model],
        ),
    )
    if not datasets:
        return []
    rows = env[model].search_read([("dataset_id", "in", datasets.ids)], fields, order="id")
    for row in rows:
        row.pop("id", None)
        for key, value in row.items():
            if value is False and key not in (
                "date",
                "acquisition_date",
                "month",
                "due_date",
                "document_date",
                "value_date",
            ):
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
                        "side",
                        "line_type",
                        "partner_code",
                        "partner_name",
                        "matching",
                        "document_ref",
                        "item_code",
                        "item_name",
                        "category",
                        "location",
                        "unit",
                    )
                    else 0.0
                )
            elif value is False:
                row[key] = None
    return rows


def _entries(env, case, year):
    """Ledger lines of the year and the kind of file they come from."""
    for kind in ENTRY_SOURCES:
        rows = _lines(env, "verifiscale.gl.line", case, year, GL_FIELDS, kinds=(kind,))
        if rows:
            return rows, kind
    return [], None


def _other_entries(env, case, year, used):
    """Movement per account of the entry sources the controls do not use, to
    reconcile the sources between them (totals only, the lines stay in SQL)."""
    totals = {}
    for kind in ENTRY_SOURCES:
        datasets = _datasets(env, case, year, (kind,)) if kind != used else None
        if not datasets:
            continue
        groups = env["verifiscale.gl.line"]._read_group(
            [("dataset_id", "in", datasets.ids)], ["account_code"], ["debit:sum", "credit:sum"]
        )
        totals[kind] = {
            code or "": (debit or 0.0) - (credit or 0.0) for code, debit, credit in groups
        }
    return totals


def build_case_data(case, add_backs=None):
    env = case.env
    years = list(range(case.year_from, case.year_to + 1))
    data = core.CaseData(years=years, rates=rates.get_rates(case.year_to))
    data.regime = case.taxpayer_id.regime or "reel"
    data.sports_donees = {
        is_analyses.normalise_name(d.name)
        for d in env["verifiscale.donee"]
        .sudo()
        .search([("sports", "=", True), ("approved", "=", True)])
    }
    labels = {f: case._fields[f].get_description(env)["string"] for f in LPF_FIELDS}
    data.case = {f: case[f] or None for f in LPF_FIELDS}
    data.case.update({"case_type": case.case_type, "state": case.state, "date_labels": labels})
    for year in years:
        data.tb[year] = _lines(env, "verifiscale.tb.line", case, year, TB_FIELDS)
        data.gl[year], source = _entries(env, case, year)
        if source:
            data.entries_source[year] = source
            data.entries_other[year] = _other_entries(env, case, year, source)
        data.subledgers[year] = _lines(
            env,
            "verifiscale.subledger.line",
            case,
            year,
            SUBLEDGER_FIELDS,
            kinds=("sub_ledger_ap", "sub_ledger_ar"),
        )
        data.aging[year] = _lines(
            env, "verifiscale.aging.line", case, year, AGING_FIELDS, kinds=("ap_aging", "ar_aging")
        )
        data.bank[year] = _lines(
            env, "verifiscale.bank.line", case, year, BANK_FIELDS, kinds=("bank_statement",)
        )
        data.inventory[year] = _lines(
            env,
            "verifiscale.inventory.line",
            case,
            year,
            INVENTORY_FIELDS,
            kinds=("inventory_listing",),
        )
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
        # shareholders, landlords, patente rate and class (captured by hand)
        **taxpayer._engine_vals(),
    }
    # Sector benchmarks of G3 and G10: the figures matching the taxpayer's sector
    data.rates.update(env["verifiscale.sector.benchmark"]._engine_rates(taxpayer))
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
    donees = env["verifiscale.donee"].sudo().with_context(active_test=False).search([])
    data.donees = {normalise_name(d.name): d.approved for d in donees if d.active or not d.approved}
    data.sports_donees = {normalise_name(d.name) for d in donees if d.active and d.sports}
    Rate = env["verifiscale.beac.rate"]
    for year in data.years:
        rate = Rate._rate_at(f"{year}-12-31")
        if rate is not None:
            data.beac_rates[year] = rate
