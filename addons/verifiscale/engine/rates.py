"""All tax rates and thresholds in one place (yearly Loi de Finances update).

Values are for CGI 2025, confirmed by the user on 2026-12-04, except the
maximum depreciation rates, which stay PROVISIONAL until checked against the
current VerifiScale app.
A yearly change is an edit here plus a module version bump.
"""

BASE = {
    # TVA: 17.5 % + 10 % additional council tax (CAC) = 19.25 %
    "vat_rate": 0.1925,
    # IS: 30 % + 10 % CAC = 33 %; reduced 25 % + CAC = 27.5 % (turnover ≤ 3 bn)
    "is_rate": 0.33,
    "is_rate_reduced": 0.275,
    "is_reduced_turnover_limit": 3_000_000_000,
    # Minimum tax (minimum de perception) on turnover, CAC included
    "minimum_tax_rate": {"reel": 0.022, "simplifie": 0.055, "default": 0.022},
    # Cash payments: expenses paid in cash from this amount are not deductible
    "cash_payment_limit": 100_000,
    # Small equipment: items from this amount should be capitalised
    "small_equipment_limit": 500_000,
    # Donations: deductible up to this share of turnover, approved donees only
    "donation_turnover_ratio": 0.005,
    # Shareholder current-account interest: deductible up to BEAC rate + margin
    "shareholder_interest_margin": 0.02,
    "beac_rate_default": 0.035,
    # Maximum depreciation rates by SYSCOHADA account prefix (longest prefix wins)
    # PROVISIONAL: not yet confirmed.
    "depreciation_max_rates": {
        "21": 0.20,  # intangible assets (software, etc.)
        "22": 0.0,  # land: not depreciable
        "23": 0.05,  # buildings
        "231": 0.05,
        "234": 0.10,  # fittings
        "24": 0.10,  # equipment
        "241": 0.10,  # industrial equipment
        "244": 0.10,  # office furniture and equipment
        "2444": 0.25,  # computer equipment
        "245": 0.25,  # transport equipment
    },
    # LPF procedure (confirmed 2026-12-04)
    "lpf_notice_min_days": 15,
    "lpf_fieldwork_max_months": 3,
    "lpf_reply_days": 30,
    "lpf_prescription_years": 4,
    # Accounting tolerance for balance checks, in XAF
    "tolerance": 1.0,
}

# Year-specific overrides, e.g. {2026: {"vat_rate": 0.1925}}
BY_YEAR = {}


def get_rates(year=None):
    rates = dict(BASE)
    rates.update(BY_YEAR.get(year, {}))
    return rates


def max_depreciation_rate(rates, account_code):
    table = rates["depreciation_max_rates"]
    for length in range(len(account_code), 1, -1):
        if account_code[:length] in table:
            return table[account_code[:length]]
    return None
