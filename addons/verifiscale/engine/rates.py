"""All tax rates and thresholds in one place (yearly Loi de Finances update).

Values are for CGI 2025, confirmed by the user on 2026-12-04, updated to the
CGI 2026 text (docs/cgi-2026/) on 2026-12-27 at the user's request. Rules that
the Finance Law 2026 introduced apply from fiscal year 2026 (``BY_YEAR``);
2026 rules not listed in the LF 2026 circular predate it and apply to every
year. The depreciation table is the CGI art. 7 table used by the current
VerifiScale app.
A yearly change is an edit here plus a module version bump.
"""

import collections
import re
import unicodedata

BASE = {
    # TVA: 17.5 % + 10 % additional council tax (CAC) = 19.25 %
    "vat_rate": 0.1925,
    # IS: 30 % + 10 % CAC = 33 %; reduced 25 % + CAC = 27.5 % (turnover ≤ 3 bn)
    "is_rate": 0.33,
    "is_rate_reduced": 0.275,
    "is_reduced_turnover_limit": 3_000_000_000,
    # Minimum tax (minimum de perception) on turnover, CAC included
    # (art. 21-23; IGS taxpayers pay a 2 % + CAC instalment, art. 21 (1) d)
    "minimum_tax_rate": {"reel": 0.022, "simplifie": 0.055, "igs": 0.022, "default": 0.022},
    # Cash payments: expenses paid in cash from this amount are not deductible
    "cash_payment_limit": 100_000,
    # Small equipment: items from this amount should be capitalised
    "small_equipment_limit": 500_000,
    # Donations: deductible up to this share of turnover, approved donees only
    "donation_turnover_ratio": 0.005,
    # Donations to elite sports clubs and approved sports bodies: own, higher
    # limit (CGI 2026 art. 7-A-5)
    "donation_sports_turnover_ratio": 0.05,
    # IRCM on dividends (art. 70): 15 % + CAC; 10 % + CAC when the paying
    # company's turnover is at most 3 bn; 30 % + CAC to a shareholder in a tax
    # haven (art. 8 ter)
    "ircm_dividend_rate": 0.165,
    "ircm_dividend_rate_reduced": 0.11,
    "ircm_dividend_reduced_turnover_limit": 3_000_000_000,
    "ircm_tax_haven_rate": 0.33,
    # Reduced VAT rates accepted on sales entries (art. 142 (4)); none before
    # the Finance Law 2026 (social housing was exempt until 2025-12-31)
    "vat_reduced_rates": (),
    # Shareholder current-account interest: deductible up to BEAC rate + margin
    "shareholder_interest_margin": 0.02,
    "beac_rate_default": 0.035,
    # Depreciation: a rate within ± 0.5 percentage point of the CGI rate is accepted
    "depreciation_rate_tolerance": 0.005,
    # LPF procedure (confirmed 2026-12-04)
    "lpf_notice_min_days": 15,
    "lpf_fieldwork_max_months": 3,
    "lpf_reply_days": 30,
    "lpf_prescription_years": 4,
    # Accounting tolerance for balance checks, in XAF
    "tolerance": 1.0,
}

# Year-specific overrides: rules introduced by a Finance Law, from its year on.
BY_YEAR = {
    # LF 2026: reduced VAT rate of 10 % on social housing (art. 142 (4)). The
    # code does not say whether the CAC is added to it: 10 % and 11 % are both
    # accepted.
    2026: {"vat_reduced_rates": (0.10, 0.11)},
}


def get_rates(year=None):
    """Rates for ``year``: BASE plus every BY_YEAR override up to that year."""
    rates = dict(BASE)
    if year is not None:
        for since in sorted(BY_YEAR):
            if since <= year:
                rates.update(BY_YEAR[since])
    return rates


# ------------------------------------------------------------ depreciation
# CGI 2025, art. 7 (D): straight-line rates by kind of asset.
AssetCategory = collections.namedtuple("AssetCategory", "code label rate keywords")

LAND = AssetCategory("land", "Land (not depreciable)", 0.0, ("terrain", "land", "parcelle"))
SOFTWARE = AssetCategory(
    "software",
    "Software and applications",
    1 / 3,
    ("logiciel", "software", "saas", "licence", "license", "erp", "application", "progiciel"),
)
IT_HARDWARE = AssetCategory(
    "it_hardware",
    "IT hardware (computers, servers, peripherals)",
    0.25,
    (
        "ordinateur",
        "ordi",
        "laptop",
        "computer",
        "pc",
        "serveur",
        "server",
        "informatique",
        "imprimante",
        "printer",
        "scanner",
        "switch",
        "router",
        "routeur",
        "ecran",
        "monitor",
        "clavier",
        "souris",
        "onduleur",
        "ups",
        "nas",
    ),
)
LIGHT_VEHICLES = AssetCategory(
    "light_vehicles",
    "Passenger cars and light commercial vehicles",
    0.25,
    (
        "vehicule",
        "voiture",
        "car",
        "auto",
        "automobile",
        "berline",
        "suv",
        "pickup",
        "tourisme",
        "utilitaire",
        "fourgon",
    ),
)
HEAVY_VEHICLES = AssetCategory(
    "heavy_vehicles",
    "Industrial vehicles and trucks",
    0.20,
    (
        "camion",
        "truck",
        "poidslourd",
        "remorque",
        "trailer",
        "tracteur",
        "tractor",
        "benne",
        "semiremorque",
    ),
)
MACHINERY = AssetCategory(
    "machinery",
    "Industrial machinery and tooling",
    0.20,
    (
        "machine",
        "outillage",
        "outil",
        "machinery",
        "compresseur",
        "groupeelectrogene",
        "generator",
        "pompe",
        "pump",
        "moteur",
        "motor",
        "presse",
        "press",
        "moule",
        "mould",
    ),
)
OFFICE_EQUIPMENT = AssetCategory(
    "office_equipment",
    "Office equipment",
    0.20,
    (
        "photocopieur",
        "copieur",
        "telephone",
        "fax",
        "phone",
        "calculatrice",
        "destructeur",
        "shredder",
    ),
)
OFFICE_FURNITURE = AssetCategory(
    "office_furniture",
    "Office furniture",
    0.10,
    (
        "mobilier",
        "furniture",
        "bureau",
        "chaise",
        "chair",
        "fauteuil",
        "armoire",
        "etagere",
        "table",
        "desk",
        "rayonnage",
        "shelf",
        "shelves",
    ),
)
AIR_CONDITIONING = AssetCategory(
    "air_conditioning",
    "Air conditioning and professional appliances",
    0.20,
    (
        "climatiseur",
        "clim",
        "airconditioning",
        "ac",
        "refrigerateur",
        "fridge",
        "congelateur",
        "freezer",
        "ventilateur",
        "ventilator",
    ),
)
LIGHT_CONSTRUCTIONS = AssetCategory(
    "light_constructions",
    "Light and dismountable constructions",
    0.20,
    ("constructionlegere", "demontable", "prefabrique", "prefab", "abri", "shed", "hangar"),
)
INDUSTRIAL_BUILDINGS = AssetCategory(
    "industrial_buildings",
    "Industrial buildings",
    0.05,
    ("batimentindustriel", "usine", "atelier", "entrepot", "warehouse", "factory"),
)
BUILDINGS = AssetCategory(
    "buildings",
    "Commercial and administrative buildings",
    0.05,
    (
        "batiment",
        "building",
        "immeuble",
        "construction",
        "siege",
        "showroom",
        "boutique",
        "magasin",
        "store",
        "shop",
        "office",
    ),
)
FITTINGS = AssetCategory(
    "fittings",
    "Fittings, fit-outs and installations",
    0.10,
    (
        "agencement",
        "amenagement",
        "installation",
        "fitout",
        "cloison",
        "partition",
        "menuiserie",
        "carrelage",
        "tiling",
        "peinture",
        "painting",
    ),
)
SMALL_TOOLS = AssetCategory(
    "small_tools",
    "Small tools and equipment (below the small-equipment limit)",
    1.0,
    ("petitoutillage", "petitmateriel", "smalltool", "consumable", "consommable"),
)
OTHER = AssetCategory("other", "Other fixed assets (to classify manually)", 0.20, ())

# Order breaks ties between keywords found at the same place in the name.
DEPRECIATION_CATEGORIES = (
    LAND,
    SOFTWARE,
    IT_HARDWARE,
    LIGHT_VEHICLES,
    HEAVY_VEHICLES,
    MACHINERY,
    OFFICE_EQUIPMENT,
    OFFICE_FURNITURE,
    AIR_CONDITIONING,
    LIGHT_CONSTRUCTIONS,
    INDUSTRIAL_BUILDINGS,
    BUILDINGS,
    FITTINGS,
    SMALL_TOOLS,
)

# Fallback when the asset name says nothing: SYSCOHADA Révisé account prefix
# (longest prefix wins).
DEPRECIATION_PREFIXES = {
    "22": LAND,
    "213": SOFTWARE,
    "231": INDUSTRIAL_BUILDINGS,
    "232": BUILDINGS,
    "233": BUILDINGS,
    "234": FITTINGS,
    "235": FITTINGS,
    "241": MACHINERY,
    "2441": OFFICE_EQUIPMENT,
    "2442": IT_HARDWARE,
    "2443": OFFICE_EQUIPMENT,
    "2444": OFFICE_FURNITURE,
    "245": LIGHT_VEHICLES,
}

# Keywords this short only match a whole word ("ac" must not match "machine").
_SHORT_KEYWORD = 3


def _normalise(text):
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    return re.findall(r"[a-z0-9]+", text)


def classify_asset(name, account_code="", gross_value=None, rates=None):
    """CGI art. 7 category of a fixed asset: name keywords first, then the
    account prefix, else *other* (20 %). The keyword found earliest in the
    name wins ("Climatiseurs ... bureaux" is air conditioning, not office
    furniture); at the same place the longer keyword, then the category
    order. Small tools only qualify below the small-equipment limit."""
    words = _normalise(name)
    compact = "".join(words)
    starts, offset = {}, 0
    for word in words:
        starts.setdefault(word, offset)
        offset += len(word)
    limit = (rates or BASE)["small_equipment_limit"]
    best = None
    for order, cat in enumerate(DEPRECIATION_CATEGORIES):
        if cat is SMALL_TOOLS and gross_value is not None and gross_value >= limit:
            continue
        for kw in cat.keywords:
            pos = starts.get(kw, -1) if len(kw) <= _SHORT_KEYWORD else compact.find(kw)
            if pos >= 0 and (best is None or (pos, -len(kw), order) < best[0]):
                best = ((pos, -len(kw), order), cat)
    if best:
        return best[1]
    code = account_code or ""
    for length in range(len(code), 1, -1):
        if code[:length] in DEPRECIATION_PREFIXES:
            return DEPRECIATION_PREFIXES[code[:length]]
    return OTHER


def max_depreciation_rate(rates, account_code, name="", gross_value=None):
    """Maximum yearly straight-line rate allowed for the asset (0.25 = 25 %)."""
    return classify_asset(name, account_code, gross_value, rates).rate


def depreciation_check(rates, asset):
    """Compare an asset's charge of the year with its CGI art. 7 rate.

    Returns ``(category, allowed charge, excess, flagged)``: the charge is
    flagged when above gross × (rate + 0.5 point); the excess is then measured
    against the exact rate. Land allows no charge at all.
    """
    cat = classify_asset(
        asset.get("name"), asset.get("account_code"), asset.get("gross_value"), rates
    )
    gross = asset.get("gross_value") or 0.0
    charge = asset.get("depreciation_year") or 0.0
    allowed = gross * cat.rate
    ceiling = gross * (cat.rate + rates["depreciation_rate_tolerance"]) if cat.rate else 0.0
    flagged = charge - ceiling > rates["tolerance"]
    return cat, allowed, (charge - allowed) if flagged else 0.0, flagged
