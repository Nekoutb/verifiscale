"""Realistic demo data set: one Cameroonian trading company, one fiscal year.

COMPTOIR DU WOURI DEMO SARL is a fictional building-materials and hardware
trader in Douala (real regime, turnover about 1.3 bn XAF). The generator
simulates its bookkeeping for 2023 and 2024 with the same rules and keeps:

* the 2023 closing trial balance (comparative year);
* for 2024: the general ledger (journals VT, AC, BQ, CA, PA, OD and the
  opening entries AN), the trial balance derived from it, the fixed-asset
  register, the payroll register, the returns filed with their payment
  proofs, a sample of supplier invoices and the LPF dates of the audit.

Everything is derived from the simulated entries, so the file is internally
consistent: returns are computed from the books, the registers agree with
the accounts, and every tax is paid on time. ``build(anomalies=...)`` seeds
named irregularities (``ANOMALIES``) into the 2024 books or documents.

Pure Python and deterministic (seeded): usable without Odoo
(``build().data`` is an engine ``CaseData``), through the import wizard
(``Demo.csv``, ``load_case``) and by ``scripts/load_demo_case.py``. Odoo is
only touched by the ``load_*`` functions, through the records they are given.
"""

import base64
import calendar
import csv
import dataclasses
import datetime
import io
import random

from ..engine import core, rates

SEED = 20241231
YEAR = 2024
VAT = 0.1925
IS_RATE = 0.275  # 25 % + 10 % CAC: turnover below 3 bn
INSTALMENT_RATE = 0.022
IRCM = 0.165
# IRCM on dividends of a company with turnover within 3 bn: 10 % + CAC (CGI art. 70 (2))
IRCM_DIVIDENDS = 0.11
TSR = 0.15

TAXPAYER = {
    "name": "COMPTOIR DU WOURI DEMO SARL",
    "niu": "M061812345678P",
    "regime": "reel",
    "sector": "Commerce général : négoce de matériaux de construction et quincaillerie",
    "rccm": "RC/DLA/2018/B/4521",
    "capital": 100_000_000,
    "address": "Rue Joss, Akwa, BP 4521 Douala",
}
MANAGER = "ESSOMBA Jean-Paul"
SHAREHOLDERS = [
    {"name": MANAGER, "percentage": 70.0, "kind": "individual", "niu": "P047512398761K"},
    {
        "name": "NGONO ESSOMBA Clarisse",
        "percentage": 30.0,
        "kind": "individual",
        "niu": "P058212457703R",
    },
]
SHOP_LANDLORD = "FOTSO Emmanuel"
DEPOT_LANDLORD = "SCI LES PALMIERS DE BONAPRISO"
VILLA_LANDLORD = "MBARGA Hélène"
LANDLORDS = [
    {"name": SHOP_LANDLORD, "status": "individual", "niu": "P036911274405D"},
    {"name": DEPOT_LANDLORD, "status": "other", "niu": "M091500087312Q"},
    {"name": VILLA_LANDLORD, "status": "individual", "niu": "P027008813396T"},
]
# LPF dates of an audit in the report phase (general audit, notified in 2026).
CASE = {
    "date_notice": datetime.date(2026, 2, 2),
    "date_fieldwork_start": datetime.date(2026, 3, 2),
    "date_fieldwork_end": datetime.date(2026, 5, 22),
    "date_reassessment": datetime.date(2026, 6, 30),
    "date_taxpayer_reply": None,
    "date_final_notice": None,
    "case_type": "vgc",
    "state": "report",
    "date_labels": {},
}

CHART = {
    "101000": "Capital social",
    "111000": "Réserve légale",
    "121000": "Report à nouveau créditeur",
    "131000": "Résultat net : bénéfice",
    "162000": "Emprunts auprès des établissements de crédit",
    "213000": "Logiciels et sites internet",
    "222000": "Terrains nus",
    "234000": "Aménagements de bureaux et agencements",
    "241000": "Matériel et outillage industriel et commercial",
    "244100": "Matériel de bureau",
    "244200": "Matériel informatique",
    "244400": "Mobilier de bureau",
    "245100": "Matériel automobile",
    "281300": "Amortissements des logiciels",
    "283400": "Amortissements des aménagements et agencements",
    "284100": "Amortissements du matériel et outillage",
    "284410": "Amortissements du matériel de bureau",
    "284420": "Amortissements du matériel informatique",
    "284440": "Amortissements du mobilier de bureau",
    "284500": "Amortissements du matériel de transport",
    "311000": "Marchandises",
    "401100": "Fournisseurs locaux",
    "401200": "Fournisseurs étrangers",
    "409100": "Fournisseurs, avances et acomptes versés",
    "411100": "Clients",
    "419100": "Clients, avances et acomptes reçus",
    "422000": "Personnel, rémunérations dues",
    "431100": "CNPS, cotisations sociales",
    "441000": "État, impôt sur les bénéfices",
    "442800": "État, autres impôts et taxes (CFC patronal, FNE)",
    "443100": "État, TVA facturée sur ventes",
    "443200": "État, TVA autoliquidée sur prestations importées",
    "444100": "État, TVA due",
    "444900": "État, crédit de TVA à reporter",
    "445100": "État, TVA récupérable sur immobilisations",
    "445200": "État, TVA récupérable sur achats",
    "445400": "État, TVA récupérable sur services extérieurs",
    "447100": "État, IRPP et CAC retenus sur salaires",
    "447200": "État, CFC salarial retenu",
    "447300": "État, redevance audiovisuelle retenue",
    "447400": "État, retenues sur loyers",
    "447500": "État, taxe spéciale sur le revenu (TSR)",
    "447600": "État, retenues sur honoraires et commissions",
    "447800": "État, IRCM retenu",
    "449200": "État, acomptes d'impôt sur les sociétés versés",
    "462000": "Associés, comptes courants",
    "465000": "Associés, dividendes à payer",
    "471000": "Débiteurs et créditeurs divers, compte d'attente",
    "476000": "Charges constatées d'avance",
    "481000": "Fournisseurs d'investissements",
    "485000": "Créances sur cessions d'immobilisations",
    "521100": "Banque Commerciale du Littoral, compte courant",
    "571100": "Caisse siège",
    "585000": "Virements de fonds",
    "601100": "Achats de marchandises au Cameroun",
    "601200": "Achats de marchandises importées",
    "601500": "Frais sur achats de marchandises (douane, transit)",
    "603100": "Variations des stocks de marchandises",
    "604300": "Produits d'entretien",
    "604700": "Fournitures de bureau",
    "605100": "Eau",
    "605200": "Électricité",
    "605300": "Carburants et lubrifiants",
    "605600": "Achats de petit matériel et outillage",
    "612000": "Transports sur ventes",
    "618100": "Voyages et déplacements",
    "622200": "Locations de bâtiments",
    "622300": "Locations de matériels et outillages",
    "624200": "Entretien et réparations des biens mobiliers",
    "624300": "Maintenance",
    "625100": "Assurances multirisques",
    "627100": "Annonces, insertions et publicité",
    "628100": "Frais de téléphone et internet",
    "631800": "Autres frais bancaires",
    "632200": "Commissions et courtages sur ventes",
    "632400": "Honoraires des professions réglementées",
    "632800": "Divers frais et rémunérations d'intermédiaires",
    "637100": "Personnel extérieur : gardiennage et sécurité",
    "638300": "Réceptions",
    "638400": "Missions",
    "641100": "Impôts fonciers et taxes annexes",
    "641200": "Patentes, licences et taxes annexes",
    "641300": "Taxes sur appointements et salaires",
    "646100": "Droits d'enregistrement",
    "646200": "Droits de timbre",
    "647100": "Pénalités et amendes fiscales",
    "658200": "Dons",
    "661100": "Appointements, salaires et commissions",
    "661200": "Primes et gratifications",
    "661700": "Avantages en nature",
    "664100": "Charges sociales sur rémunérations du personnel national",
    "671200": "Intérêts des emprunts",
    "674100": "Intérêts des comptes courants d'associés",
    "681200": "Dotations aux amortissements des immobilisations incorporelles",
    "681300": "Dotations aux amortissements des immobilisations corporelles",
    "701100": "Ventes de marchandises au Cameroun",
    "701200": "Ventes de marchandises hors Région (exportations)",
    "706100": "Services vendus : transport et livraison",
    "781000": "Transferts de charges d'exploitation",
    "812000": "Valeurs comptables des cessions d'immobilisations corporelles",
    "822000": "Produits des cessions d'immobilisations corporelles",
    "891000": "Impôts sur les bénéfices de l'exercice",
}
PARTNER_ACCOUNTS = ("40", "41", "46", "48")

CUSTOMERS = (
    "SOCIETE NOUVELLE DE CONSTRUCTION DU LITTORAL SARL",
    "SOCIETE NOUVELLE DE CONSTRUCTION DU LITTORAL SARL",
    "BATIMENTS ET TRAVAUX DU SUD SA",
    "BATIMENTS ET TRAVAUX DU SUD SA",
    "ENTREPRISE TCHOUA BTP",
    "ENTREPRISE TCHOUA BTP",
    "ETS KAMDEM ET FILS",
    "ETS KAMDEM ET FILS",
    "QUINCAILLERIE LA CONFIANCE",
    "ETS NJOYA MATERIAUX",
    "SOCIETE IMMOBILIERE DU MOUNGO SA",
    "ETS TALLA ET FRERES",
    "MENUISERIE MODERNE DE NDOKOTI",
    "HOTEL RESIDENCE LES COCOTIERS SARL",
    "COOPERATIVE DES PLANTEURS DE PENJA",
    "ETS BELLO HAMADOU",
    "PHARMACIE DE LA MAIRIE SARL",
    "CABINET D'ARCHITECTURE ATANGANA",
)
EXPORT_CUSTOMERS = (
    "CROSS RIVER BUILDING SUPPLIES LTD",
    "IKOM HARDWARE AND PLUMBING LTD",
)
GOODS = (
    "ciment et fers à béton",
    "tôles et profilés",
    "carrelage et sanitaires",
    "peinture et enduits",
    "tuyauterie PVC et raccords",
    "quincaillerie et visserie",
    "bois et contreplaqués",
    "matériel électrique",
)
# Local suppliers: key -> (name, invoice prefix, city, descriptions)
GOODS_SUPPLIERS = (
    (
        "CIMENTERIE DU LITTORAL SA",
        "CL",
        "Zone industrielle de Bonabéri, Douala",
        ("Ciment CPJ 42.5 en sacs de 50 kg", "Ciment CPJ 32.5 en sacs de 50 kg"),
    ),
    (
        "ACIERIES DU WOURI SA",
        "AW",
        "Zone industrielle de Bassa, Douala",
        ("Fers à béton HA 8, 10 et 12", "Tôles ondulées galvanisées et profilés"),
    ),
    (
        "SOCIETE CAMEROUNAISE DE PEINTURES SA",
        "SCP",
        "Boulevard de la République, Douala",
        ("Peinture vinylique blanche 25 kg (lot de seaux)", "Enduits et vernis bâtiment"),
    ),
    (
        "TUYAUTERIE ET PLASTIQUES DU CAMEROUN SARL",
        "TPC",
        "Ndokoti, Douala",
        ("Tuyaux PVC pression et raccords", "Pompes de surface et surpresseurs"),
    ),
    (
        "SOCIETE DE DISTRIBUTION DE CARREAUX SARL",
        "SDC",
        "Rue des Écoles, Akwa, Douala",
        ("Carrelage grès cérame 60x60", "Sanitaires et robinetterie"),
    ),
    (
        "ETS MBOUDA BOIS ET DERIVES",
        "MBD",
        "Marché du bois, Bépanda, Douala",
        ("Contreplaqués et bois de coffrage", "Outillage électroportatif (perceuses, meuleuses)"),
    ),
)
FOREIGN_SUPPLIERS = (
    (
        "GUANGZHOU HARDWARE TRADING CO LTD",
        "Guangzhou, Chine",
        "Quincaillerie, visserie et serrures",
    ),
    ("AZULEJOS LEVANTE SL", "Castellón, Espagne", "Carreaux de faïence et grès émaillé"),
)
FORWARDER = "TRANSIT ET LOGISTIQUE DU PORT SARL"
ACCOUNTANT = "CABINET FIDUCIAIRE NKONGSAMBA ET ASSOCIES"
SALES_AGENT = "NDJOCK Bertrand"
INSURER = "ASSURANCES DU GOLFE SA"
BANK = "BANQUE COMMERCIALE DU LITTORAL"
FOREIGN_SERVICE = "SOFTLINE SOLUTIONS SAS"
ADDRESSES = {
    FORWARDER: "Rue du Port, Bonanjo, Douala",
    ACCOUNTANT: "Avenue de Gaulle, Bonanjo, Douala",
    DEPOT_LANDLORD: "Rue Koloko, Bonapriso, Douala",
    "SOCIETE D'ELECTRICITE DU LITTORAL SA": "Avenue Ahmadou Ahidjo, Douala",
    "COMPAGNIE DES EAUX DE DOUALA SA": "Rue Franqueville, Bonanjo, Douala",
    "TELECOM AFRIQUE CENTRALE SA": "Boulevard de la Liberté, Akwa, Douala",
    "SECURITE VIGILANCE SARL": "Bali, Douala",
    "GARAGE MECANIQUE DU ROND-POINT SARL": "Rond-point Deido, Douala",
    "TRANSPORTS NKAM EXPRESS SARL": "Gare routière de Bonabéri, Douala",
    "IMPRIMERIE DU PORT SARL": "Rue Gallieni, Akwa, Douala",
    "PAPETERIE DU CENTRE": "Rue Castelnau, Akwa, Douala",
    "STATION SERVICE DU ROND-POINT": "Rond-point Deido, Douala",
    "CAMEROUN POIDS LOURDS SA": "Zone industrielle de Bassa, Douala",
    "INFORMATIQUE SERVICES DU LITTORAL SARL": "Rue Njo-Njo, Bonapriso, Douala",
    "QUINCAILLERIE INDUSTRIELLE DE BASSA SARL": "Zone industrielle de Bassa, Douala",
    "HOTEL LE MONT FEBE PALACE SA": "Quartier Bastos, Yaoundé",
}
# Recurring overheads: account, supplier, label, low, high, VAT account, months
OVERHEADS = (
    ("605200", "SOCIETE D'ELECTRICITE DU LITTORAL SA", "Électricité", 650, 900, "445400", 1),
    ("605100", "COMPAGNIE DES EAUX DE DOUALA SA", "Eau", 60, 110, "445400", 1),
    (
        "628100",
        "TELECOM AFRIQUE CENTRALE SA",
        "Téléphone et internet",
        320,
        420,
        "445400",
        1,
    ),
    ("637100", "SECURITE VIGILANCE SARL", "Gardiennage magasin et dépôt", 950, 950, "445400", 1),
    (
        "624200",
        "GARAGE MECANIQUE DU ROND-POINT SARL",
        "Entretien et réparation des camions",
        250,
        700,
        "445400",
        1,
    ),
    ("612000", "TRANSPORTS NKAM EXPRESS SARL", "Transport sur ventes", 600, 1200, "445400", 1),
    ("604700", "PAPETERIE DU CENTRE", "Fournitures de bureau", 120, 260, "445200", 1),
    ("605300", "STATION SERVICE DU ROND-POINT", "Carburant véhicules", 1300, 1900, None, 1),
    (
        "627100",
        "IMPRIMERIE DU PORT SARL",
        "Dépliants et affiches publicitaires",
        400,
        900,
        "445400",
        3,
    ),
)
# Small expenses paid from the till, all below the 100 000 cash limit.
PETTY = (
    ("618100", "Taxi et déplacements urbains", 5, 25, 4),
    ("604300", "Produits d'entretien des locaux", 15, 45, 2),
    ("638300", "Réception clients (rafraîchissements)", 35, 85, 1),
    ("638400", "Frais de mission", 40, 95, 2),
)
CITIES = ("Yaoundé", "Bafoussam", "Kribi", "Limbé", "Nkongsamba", "Edéa")
SEASON = (0.93, 0.96, 1.03, 1.0, 1.05, 0.98, 0.9, 0.88, 1.0, 1.08, 1.1, 1.09)

# Staff: id, name, job, monthly gross, benefit in kind, first month, last month
EMPLOYEES = (
    ("E001", MANAGER, "Gérant", 1_800_000, 270_000, 1, 12),
    ("E002", "NGO BIYONG Marthe", "Directrice administrative et financière", 950_000, 0, 1, 12),
    ("E003", "TCHAKOUNTE Serge", "Responsable commercial", 780_000, 0, 1, 12),
    ("E004", "ABENA Christine", "Chef comptable", 620_000, 0, 1, 12),
    ("E005", "MOUKOKO Alain", "Responsable du dépôt", 480_000, 0, 1, 12),
    ("E006", "FOUDA Thérèse", "Comptable", 340_000, 0, 1, 12),
    ("E007", "NJIKAM Ibrahim", "Commercial", 310_000, 0, 1, 12),
    ("E008", "EBOA Patrice", "Commercial", 295_000, 0, 1, 12),
    ("E009", "KENFACK Rosine", "Caissière principale", 260_000, 0, 1, 12),
    ("E010", "MBIDA Joseph", "Caissier", 210_000, 0, 1, 12),
    ("E011", "ONANA Félicité", "Assistante de direction", 245_000, 0, 1, 12),
    ("E012", "TAMO Gabriel", "Magasinier", 185_000, 0, 1, 12),
    ("E013", "NDONGO Pascal", "Magasinier", 175_000, 0, 1, 12),
    ("E014", "BILOA Jeanne", "Vendeuse comptoir", 160_000, 0, 1, 12),
    ("E015", "ETOUNDI Marc", "Vendeur comptoir", 155_000, 0, 1, 12),
    ("E016", "SIMO Bertrand", "Chauffeur poids lourd", 190_000, 0, 1, 12),
    ("E017", "MANGA Désiré", "Chauffeur-livreur", 150_000, 0, 1, 12),
    ("E018", "OWONA Hervé", "Manutentionnaire", 95_000, 0, 1, 12),
    ("E019", "ZANG Blaise", "Agent d'entretien (temps partiel)", 58_000, 0, 1, 12),
    ("E020", "NGUEMA Carine", "Vendeuse comptoir", 150_000, 0, 4, 12),
    ("E021", "BEYALA Simon", "Manutentionnaire", 90_000, 0, 1, 9),
)

# Fixed assets: code, name, account, depreciation account, acquired, gross, rate
ASSETS = (
    (
        "I001",
        "Terrain Bonabéri (lotissement industriel)",
        "222000",
        "",
        (2019, 3, 15),
        85_000_000,
        0,
    ),
    (
        "I002",
        "Agencements et installations magasin Akwa",
        "234000",
        "283400",
        (2019, 6, 1),
        38_000_000,
        0.10,
    ),
    (
        "I003",
        "Rayonnages métalliques dépôt Bassa",
        "244400",
        "284440",
        (2019, 6, 15),
        12_500_000,
        0.10,
    ),
    ("I004", "Chariot élévateur Toyota 3 T", "241000", "284100", (2020, 2, 10), 18_000_000, 0.20),
    ("I005", "Groupe électrogène 60 kVA", "241000", "284100", (2021, 9, 1), 14_500_000, 0.20),
    ("I006", "Photocopieur Canon iR", "244100", "284410", (2022, 3, 1), 2_400_000, 0.20),
    (
        "I007",
        "Climatiseurs split bureaux (lot de 6)",
        "244100",
        "284410",
        (2022, 5, 1),
        3_300_000,
        0.20,
    ),
    (
        "I008",
        "Serveur Dell PowerEdge et onduleur",
        "244200",
        "284420",
        (2021, 11, 15),
        4_800_000,
        0.25,
    ),
    ("I009", "Ordinateurs portables (lot de 6)", "244200", "284420", (2022, 9, 1), 3_900_000, 0.25),
    (
        "I010",
        "Logiciel de gestion commerciale et comptable",
        "213000",
        "281300",
        (2022, 1, 10),
        6_000_000,
        1 / 3,
    ),
    (
        "I011",
        "Mobilier de bureau direction et accueil",
        "244400",
        "284440",
        (2019, 7, 1),
        5_200_000,
        0.10,
    ),
    ("I012", "Camion Renault Kerax 6x4", "245100", "284500", (2020, 6, 1), 52_000_000, 0.20),
    ("I013", "Fourgon Toyota Hiace", "245100", "284500", (2021, 4, 1), 16_500_000, 0.25),
    (
        "I014",
        "Pick-up Toyota Hilux double cabine",
        "245100",
        "284500",
        (2021, 10, 1),
        19_800_000,
        0.25,
    ),
    (
        "I015",
        "Véhicule de direction Toyota Prado",
        "245100",
        "284500",
        (2022, 7, 1),
        34_000_000,
        0.25,
    ),
    (
        "I016",
        "Coffre-fort et caisses enregistreuses",
        "244100",
        "284410",
        (2019, 6, 20),
        2_800_000,
        0.20,
    ),
    (
        "I017",
        "Outillage d'atelier et de découpe",
        "241000",
        "284100",
        (2023, 4, 1),
        4_200_000,
        0.20,
    ),
    (
        "I018",
        "Camion Mercedes Actros (occasion)",
        "245100",
        "284500",
        (2024, 5, 15),
        45_000_000,
        0.20,
    ),
    (
        "I019",
        "Ordinateurs de bureau (lot de 5)",
        "244200",
        "284420",
        (2024, 6, 12),
        3_600_000,
        0.25,
    ),
)
ASSET_SUPPLIERS = {
    "I017": "QUINCAILLERIE INDUSTRIELLE DE BASSA SARL",
    "I018": "CAMEROUN POIDS LOURDS SA",
    "I019": "INFORMATIQUE SERVICES DU LITTORAL SARL",
}
# The pick-up is sold on 30 September 2024 (with VAT).
DISPOSAL = ("I014", (2024, 9, 30), 6_500_000, "ETS TALLA ET FRERES")

# Balance sheet at 1 January 2023 (retained earnings 121000 balance it).
OPENING_2023 = {
    "101000": -100_000_000,
    "111000": -12_000_000,
    "131000": -62_000_000,
    "162000": -180_000_000,
    "311000": 195_000_000,
    "401100": -78_000_000,
    "411100": 96_000_000,
    "431100": -1_250_000,
    "441000": -7_800_000,
    "442800": -200_000,
    "444100": -6_200_000,
    "447100": -1_150_000,
    "447200": -80_000,
    "447300": -60_000,
    "447400": -200_000,
    "447600": -60_000,
    "462000": -48_000_000,
    "476000": 2_000_000,
    "521100": 64_000_000,
    "571100": 900_000,
}

# Seeded irregularities: key -> (what is wrong, controls expected to catch it).
ANOMALIES = {
    "unbalanced_entry": (
        "ledger line of a purchase invoice short by 45 000 (entry unbalanced in the export)",
        ("A1", "A13-3", "A13c"),
    ),
    "backdated_entry": ("cash entry dated before the entries numbered before it", ("A3",)),
    "suspense_account": ("bank receipt of 3 400 000 left on 471 at year end", ("A-X2",)),
    "prior_year_correction": (
        "950 000 electricity of 2023 booked as an expense of 2024",
        ("A12",),
    ),
    "depreciation_rate": ("laptops depreciated at 50 % instead of 25 %", ("B-X4",)),
    "over_depreciated": ("safe depreciated 200 000 beyond its cost", ("B-X3",)),
    "cash_payment": ("supplier balance of 850 000 paid in cash", ("C4",)),
    "donations": ("donation of 9 000 000: total above 0.5 % of turnover", ("C9",)),
    "penalty": ("640 000 of late-payment penalties deducted", ("C19",)),
    "small_equipment": ("equipment of 1 450 000 expensed on 6056", ("C15",)),
    "unpaid_is_instalment": (
        "August IS instalment declared but never paid",
        ("C20-1", "G11", "H7"),
    ),
    "vat_underdeclared": (
        "October VAT return: 20 000 000 of sales and 3 850 000 of VAT left out",
        ("D15", "D16", "D22", "D27", "D3", "G1"),
    ),
    "missing_vat_return": ("no VAT return for April", ("D17", "D27", "D3", "G1")),
    "late_vat": ("March VAT return filed and paid on 29 April", ("D18", "D20", "H7")),
    "invoice_cash": (
        "sampled garage invoice above 100 000 settled in cash",
        ("F9", "F13", "D4", "C4"),
    ),
    "invoice_no_niu": ("sampled invoice without the supplier NIU", ("F1", "C5")),
    "invoice_no_dgi": ("sampled invoice without DGI e-invoice reference", ("F7", "C6", "D4")),
    "invoice_duplicate": ("supplier invoice booked and captured twice", ("F-X1",)),
    "salaries_off_payroll": (
        "6 500 000 of year-end bonuses booked outside the payroll and the DIPE",
        ("E10", "G7"),
    ),
    "rent_no_withholding": (
        "shop rent paid without the 5 % withholding from July",
        ("E16",),
    ),
    "fees_no_withholding": ("lawyer's fees of 3 000 000 paid without withholding", ("E6",)),
    "foreign_service": (
        "6 000 000 of technical assistance from a non-resident: no TSR, no VAT self-assessed",
        ("G14", "D25", "C11"),
    ),
    "ircm_underdeclared": ("IRCM on dividends withheld at 5 % instead of 11 %", ("G12",)),
    "lpf_dates": (
        "fieldwork 10 days after the notice, reassessment 75 days after fieldwork",
        ("H2", "H6"),
    ),
    "unpaid_patente": ("patente notice assessed but not paid", ("I1",)),
    "irpp_underwithheld": (
        "manager's IRPP withheld at 60 % of the scale, no audiovisual levy",
        ("E1", "I5"),
    ),
    "is_return_below_books": (
        "annual IS return 4 000 000 below the tax booked",
        ("C22-1", "C22-2"),
    ),
    "missing_cnps_return": ("September CNPS neither declared nor paid", ("E13", "E14")),
    "sale_purchase_cycle": (
        "sale to and purchase from the same partner for the same amount within 12 days",
        ("G9",),
    ),
    "vat_on_hotel": ("VAT deducted on a hotel invoice", ("D6",)),
    "wrong_vat_rate": ("sales invoice with VAT at 17.5 % (CAC left out)", ("D1",)),
    "shareholder_interest_rate": (
        "shareholder current account remunerated at 9 %",
        ("C14-1",),
    ),
    "shareholder_vehicle_rent": (
        "vehicle rented from the majority shareholder",
        ("C18",),
    ),
}


# ------------------------------------------------------------------ helpers
def _date(parts):
    return datetime.date(*parts)


def _month_end(year, month):
    return datetime.date(year, month, calendar.monthrange(year, month)[1])


HOLIDAYS = ((1, 1), (5, 1), (5, 20), (12, 25))


def _closed(date):
    """Shops and banks are closed on Sundays and public holidays."""
    return date.weekday() == 6 or (date.month, date.day) in HOLIDAYS


def _workday(date, back=False):
    while _closed(date):
        date += datetime.timedelta(days=-1 if back else 1)
    return date


def _workdays(year, month):
    last = calendar.monthrange(year, month)[1]
    days = [datetime.date(year, month, d) for d in range(1, last + 1)]
    return [d for d in days if not _closed(d)]


def _tax_day(year, month):
    """Filing and payment day of the taxes of ``month``: by the 15th of the
    following month."""
    following = core.add_months(datetime.date(year, month, 1), 1)
    return _workday(following.replace(day=13 + month % 3), back=True)


def _period(date):
    return f"{date:%m/%Y}"


def _niu(index, letter="M"):
    digits = (index * 7_919_317 + 31_200_000_000) % 10**12
    return f"{letter}{digits:012d}{'ABCDEFGHJKLMNP'[index % 14]}"


def irpp_monthly(taxable, cnps):
    """IRPP + 10 % CAC withheld on a monthly salary (CGI art. 29, 34, 69)."""
    costs = min(taxable * 0.30, 400_000)
    yearly = max((taxable - costs - cnps) * 12 - 500_000, 0)
    tax, lower = 0.0, 0
    for upper, pct in ((2_000_000, 0.10), (3_000_000, 0.15), (5_000_000, 0.25), (None, 0.35)):
        if upper is None or yearly <= upper:
            tax += (yearly - lower) * pct
            break
        tax += (upper - lower) * pct
        lower = upper
    return round(tax * 1.10 / 12)


def rav_monthly(gross):
    """Audiovisual levy by bracket of monthly gross salary."""
    scale = (
        (50_000, 0),
        (100_000, 750),
        (200_000, 1_950),
        (300_000, 3_250),
        (400_000, 4_550),
        (500_000, 5_850),
        (600_000, 7_150),
        (700_000, 8_450),
        (800_000, 9_750),
        (900_000, 11_050),
        (1_000_000, 12_350),
    )
    return next((amount for upper, amount in scale if gross <= upper), 13_000)


def depreciation(asset, year, tweaks=()):
    """``(charge of the year, accumulated at year end)`` of an asset: straight
    line from the first day of the month of acquisition, stopped at its
    disposal. ``tweaks`` are the seeded anomalies."""
    code, _name, _account, _dep, acquired, gross, rate = asset
    if not rate or year < acquired[0]:
        return 0, 0
    accumulated = charge = 0
    for y in range(acquired[0], year + 1):
        pct = rate
        if y == YEAR and code == "I009" and "depreciation_rate" in tweaks:
            pct = rate * 2
        months = 13 - acquired[1] if y == acquired[0] else 12
        if code == DISPOSAL[0] and y == DISPOSAL[1][0]:
            months = DISPOSAL[1][1]
        elif code == DISPOSAL[0] and y > DISPOSAL[1][0]:
            months = 0
        charge = min(round(gross * pct * months / 12), gross - accumulated)
        if y == YEAR and code == "I016" and "over_depreciated" in tweaks:
            charge += 200_000
        accumulated += charge
    return charge, accumulated


class _Entry:
    __slots__ = ("date", "journal", "kind", "label", "lines", "partner", "prefix", "ref", "seq")

    def __init__(self, journal, date, label, lines, partner, prefix, kind, seq):
        self.journal, self.date, self.label, self.lines = journal, date, label, lines
        self.partner, self.prefix, self.kind, self.seq = partner, prefix, kind, seq
        self.ref = ""

    def text(self, label=None):
        label = self.label if label is None else label
        if callable(label):
            label = label()
        return label.replace("{ref}", self.ref)

    def net(self, prefixes):
        return sum(line[1] - line[2] for line in self.lines if line[0].startswith(prefixes))


PAYSLIP_AMOUNTS = (
    "gross_salary",
    "benefits_in_kind",
    "taxable_salary",
    "irpp_withheld",
    "cnps_employee",
    "cnps_employer",
    "cfc_employee",
    "rav",
)


class _Sim:
    """Bookkeeping of one fiscal year. ``run`` posts the entries, files the
    returns and closes the year; ``finalise`` numbers the entries and derives
    the ledger and the trial balance."""

    def __init__(self, year, scale, cost, opening, carry, prior_turnover, anomalies=()):
        self.year, self.scale, self.cost = year, scale, cost
        self.yy = year % 100
        self.prior_turnover = prior_turnover
        self.an = frozenset(anomalies) if year == YEAR else frozenset()
        self.rng = random.Random(SEED + year)
        self.opening = {code: value for code, value in opening.items() if value}
        self.entries = list(carry)
        self.carry = []
        self.returns, self.proofs, self.sample, self.payroll = [], [], [], []
        self.withholdings = {}
        self.goods_sales = [0] * 13
        self.purchase_count = 0
        self._seq = 0
        self._numbers = {}
        self.gl, self.tb, self.fa, self.stats = [], [], [], {}

    # ------------------------------------------------------------ primitives
    def rnd(self):
        return self.rng.random()

    def between(self, low, high):
        return low + int(self.rnd() * (high - low + 1))

    def pick(self, items):
        return items[int(self.rnd() * len(items))]

    def amount(self, low, high, step=1000, scale=True):
        value = (low + (high - low) * self.rnd()) * (self.scale if scale else 1)
        return max(int(round(value / step)) * step, step)

    def post(self, journal, date, label, lines, partner="", prefix=None, kind=""):
        lines = [tuple(line) for line in lines if line[1] or line[2]]
        if sum(line[1] for line in lines) != sum(line[2] for line in lines):
            raise ValueError(f"Unbalanced entry: {label}")
        self._seq += 1
        entry = _Entry(
            journal, date, label, lines, partner, prefix or journal, kind, (self.year, self._seq)
        )
        (self.entries if date.year <= self.year else self.carry).append(entry)
        return entry

    def pay(self, date, label, lines, partner="", kind=""):
        return self.post("BQ", date, label, lines, partner=partner, kind=kind)

    def month_net(self, month, prefixes):
        """Net debit of the month on ``prefixes``, VAT settlements left out."""
        return sum(
            e.net(prefixes)
            for e in self.entries
            if e.date.month == month and e.date.year == self.year and e.kind != "vat"
        )

    def total(self, prefixes):
        return sum(e.net(prefixes) for e in self.entries)

    def declare(self, tax_type, month, base, due, kind="monthly", filed=None, paid=None, **more):
        """File a return for ``month`` and, unless ``paid`` is 0, pay it."""
        period = datetime.date(self.year, month, 1)
        filed = filed or _tax_day(self.year, month)
        pay_date = more.pop("pay_date", None) or filed
        ret = {
            "id": len(self.returns) + 1,
            "tax_type": tax_type,
            "document_kind": kind,
            "period": period,
            "fiscal_year": self.year,
            "base": float(base),
            "tax_due": float(due),
            "tax_paid": 0.0,
            "date_filed": filed,
            "reference": f"{tax_type.upper()}-{period:%Y%m}",
            **dict.fromkeys(core.VAT_SPLIT_FIELDS, 0.0),
        }
        ret.update(more)
        self.returns.append(ret)
        paid = due if paid is None else paid
        if paid > 0:
            self.proof(ret, pay_date, paid)
        return ret

    def proof(self, ret, date, amount):
        self.proofs.append(
            {
                "return_id": ret["id"],
                "tax_type": ret["tax_type"],
                "date": date,
                "amount": float(amount),
                "reference": f"QUIT-{date:%Y%m%d}-{len(self.proofs) + 1:03d}",
            }
        )
        ret["tax_paid"] += float(amount)

    def supplier_number(self, prefix):
        if prefix not in self._numbers:
            self._numbers[prefix] = self.between(100, 900)
        self._numbers[prefix] += self.between(3, 40)
        return f"{prefix}/{self.year}/{self._numbers[prefix]:05d}"

    def capture(self, entry, supplier, number, day, description, ht, vat, account, paid, **more):
        """Add a supplier invoice to the sample captured by the auditor."""
        index = sum(ord(c) * (i + 1) for i, c in enumerate(supplier)) % 9_000
        local = not more.get("is_import")
        count = len(self.sample) + 1
        inv = {
            "id": count,
            "supplier_name": supplier,
            "supplier_niu": _niu(index) if local else "",
            "invoice_number": number,
            "invoice_date": day,
            "description": description,
            "amount_untaxed": float(ht),
            "amount_vat": float(vat),
            "amount_total": float(ht + vat),
            "supplier_address": ADDRESSES.get(supplier, "Douala"),
            "supplier_rccm": f"RC/DLA/{2004 + index % 16}/B/{1_000 + index}" if local else "",
            "supplier_regime": "reel" if local else "other",
            "supplier_fca_active": "yes" if local else "unknown",
            "customer_name": TAXPAYER["name"],
            "customer_niu": TAXPAYER["niu"],
            "dgi_reference": f"DGI{day:%y%m%d}{index:04d}{count:03d}" if local else "",
            "vat_exempt": False,
            "exempt_mention": False,
            "payment_method": "bank",
            "payment_date": paid,
            "vat_deduction_date": _month_end(day.year, day.month) if vat else None,
            "account_code": account,
            "entry_ref": entry,
            "is_import": False,
            "customs_ref": "",
            "customs_value": 0.0,
            "forwarder": "",
        }
        inv.update(more)
        self.sample.append(inv)
        return inv

    # ----------------------------------------------------------------- sales
    def invoice(self, day, customer, ht, transport=0, goods="", vat_rate=VAT, delay=None):
        vat = round((ht + transport) * vat_rate)
        total = ht + transport + vat
        entry = self.post(
            "VT",
            day,
            f"Facture {{ref}} {customer} – {goods}",
            [
                ("411100", total, 0),
                ("701100", 0, ht),
                ("706100", 0, transport, f"Livraison sur facture {{ref}} {customer}"),
                ("443100", 0, vat, f"TVA sur facture {{ref}} {customer}"),
            ],
            partner=customer,
            prefix="FV",
        )
        self.goods_sales[day.month] += ht
        delay = self.between(18, 62) if delay is None else delay
        self.pay(
            _workday(day + datetime.timedelta(days=delay)),
            lambda: f"Règlement {customer} facture {entry.ref}",
            [("521100", total, 0), ("411100", 0, total)],
            partner=customer,
        )
        return entry

    def sales(self):
        year = self.year
        for month in range(1, 13):
            days = _workdays(year, month)
            season = SEASON[month - 1]
            for _i in range(round(30 * season)):
                day, customer, goods = self.pick(days), self.pick(CUSTOMERS), self.pick(GOODS)
                ht = int((400_000 + 5_200_000 * self.rnd() ** 2) * self.scale / 500) * 500
                transport = self.amount(40_000, 180_000, 500, scale=False)
                self.invoice(day, customer, ht, transport if self.rnd() < 0.2 else 0, goods)
            for day in days:
                ht = int((1_050_000 + 900_000 * self.rnd()) * season * self.scale / 5) * 5
                vat = round(ht * VAT)
                self.post(
                    "CA",
                    day,
                    f"Recette comptoir du {day:%d/%m/%Y} (ventes au comptant)",
                    [("571100", ht + vat, 0), ("701100", 0, ht), ("443100", 0, vat)],
                )
                self.goods_sales[month] += ht
            for _i in range(2):
                day, customer = self.pick(days), self.pick(EXPORT_CUSTOMERS)
                ht = self.amount(1_800_000, 3_400_000)
                entry = self.post(
                    "VT",
                    day,
                    f"Facture export {{ref}} {customer} (exportation Nigeria, hors TVA)",
                    [("411100", ht, 0), ("701200", 0, ht)],
                    partner=customer,
                    prefix="FV",
                )
                self.goods_sales[month] += ht
                self.pay(
                    _workday(day + datetime.timedelta(days=self.between(30, 60))),
                    lambda customer=customer, entry=entry: (
                        f"Virement reçu {customer} facture {entry.ref}"
                    ),
                    [("521100", ht, 0), ("411100", 0, ht)],
                    partner=customer,
                )
            if month % 2 == 0:
                day, customer = self.pick(days), self.pick(CUSTOMERS)
                ht = self.amount(120_000, 420_000, 500)
                vat = round(ht * VAT)
                self.post(
                    "VT",
                    day,
                    f"Avoir {{ref}} {customer} – retour de marchandises",
                    [("701100", ht, 0), ("443100", vat, 0), ("411100", 0, ht + vat)],
                    partner=customer,
                    prefix="AV",
                )
                self.goods_sales[month] -= ht

    # ------------------------------------------------------------- purchases
    def purchase(self, day, supplier, ht, description=None, pay=True):
        name, prefix, city, descriptions = supplier
        number = self.supplier_number(prefix)
        description = description or self.pick(descriptions)
        vat = round(ht * VAT)
        entry = self.post(
            "AC",
            day,
            f"Facture {number} {name} – {description}",
            [("601100", ht, 0), ("445200", vat, 0), ("401100", 0, ht + vat)],
            partner=name,
        )
        paid = _workday(day + datetime.timedelta(days=self.between(25, 50)))
        if pay:
            self.pay(
                paid,
                f"Virement {name} facture {number}",
                [("401100", ht + vat, 0), ("521100", 0, ht + vat)],
                partner=name,
            )
        self.purchase_count += 1
        if self.purchase_count % 17 == 5:
            self.capture(
                entry,
                name,
                number,
                day,
                description,
                ht,
                vat,
                "601100",
                paid,
                supplier_address=city,
            )
        return entry

    def purchases(self):
        year = self.year
        for month in range(1, 13):
            days = _workdays(year, month)
            target = 0.80 * self.cost * self.goods_sales[month] * (0.92 + 0.2 * self.rnd())
            weights = [0.5 + self.rnd() for _i in range(self.between(10, 14))]
            for weight in weights:
                supplier, day = self.pick(GOODS_SUPPLIERS), self.pick(days)
                ht = max(round(target * weight / sum(weights) / 1000) * 1000, 1000)
                self.purchase(day, supplier, ht)
            if month in (2, 5, 8, 11):
                self.import_goods(month, days)

    def import_goods(self, month, days):
        """A container from a foreign supplier: the supplier's invoice, duties
        and import VAT paid to customs on the DAU, and the forwarder's fee."""
        name, city, description = FOREIGN_SUPPLIERS[(month // 3) % 2]
        day = days[8]
        value = 0.158 * self.cost * 3 * self.goods_sales[month] * (0.95 + 0.1 * self.rnd())
        value = round(value / 1000) * 1000
        number = f"INV-{self.yy}{month:02d}-{self.between(100, 999)}"
        cleared = _workday(day + datetime.timedelta(days=9))
        dau = f"DAU C {self.between(10_000, 99_999)} du {cleared:%d/%m/%Y}"
        entry = self.post(
            "AC",
            day,
            f"Facture {number} {name} – {description} (importation)",
            [("601200", value, 0), ("401200", 0, value)],
            partner=name,
        )
        # the deposit paid on the order before the year end is set off
        advance = self.opening.get("409100", 0) if month == 2 else 0
        if advance:
            self.post(
                "OD",
                day,
                f"Imputation de l'acompte sur facture {number} {name}",
                [("401200", advance, 0), ("409100", 0, advance)],
                partner=name,
            )
        paid = _workday(day + datetime.timedelta(days=30))
        self.pay(
            paid,
            f"Transfert international {name} facture {number}",
            [("401200", value - advance, 0), ("521100", 0, value - advance)],
            partner=name,
        )
        duties = round(value * 0.20)
        vat = round((value + duties) * VAT)
        self.pay(
            cleared,
            f"Droits de douane et TVA à l'importation {dau}",
            [("601500", duties, 0), ("445200", vat, 0), ("521100", 0, duties + vat)],
        )
        fee = round(value * 0.025 / 1000) * 1000
        fee_vat = round(fee * VAT)
        fee_number = self.supplier_number("TLP")
        fee_day = _workday(cleared + datetime.timedelta(days=2))
        fee_entry = self.post(
            "AC",
            fee_day,
            f"Facture {fee_number} {FORWARDER} – transit et manutention {dau}",
            [("601500", fee, 0), ("445400", fee_vat, 0), ("401100", 0, fee + fee_vat)],
            partner=FORWARDER,
        )
        fee_paid = _workday(fee_day + datetime.timedelta(days=15))
        self.pay(
            fee_paid,
            f"Virement {FORWARDER} facture {fee_number}",
            [("401100", fee + fee_vat, 0), ("521100", 0, fee + fee_vat)],
            partner=FORWARDER,
        )
        self.capture(
            entry,
            name,
            number,
            day,
            description,
            value,
            0,
            "601200",
            paid,
            is_import=True,
            customs_ref=dau,
            customs_value=float(value),
            forwarder=FORWARDER,
            supplier_address=city,
        )
        if month == 5:
            self.capture(
                fee_entry,
                FORWARDER,
                fee_number,
                fee_day,
                f"Transit et manutention portuaire {dau}",
                fee,
                fee_vat,
                "601500",
                fee_paid,
            )

    # ------------------------------------------------------------- overheads
    def overheads(self):
        year = self.year
        sampled = {(0, 3), (2, 6), (3, 9), (4, 4), (5, 10), (6, 2), (8, 6)}
        for month in range(1, 13):
            days = _workdays(year, month)
            for index, (account, supplier, what, low, high, vat_account, every) in enumerate(
                OVERHEADS
            ):
                if month % every:
                    continue
                day = days[3 + 2 * index]
                ht = self.amount(low * 1000, high * 1000, 500, scale=False)
                vat = round(ht * VAT) if vat_account else 0
                number = self.supplier_number("".join(w[0] for w in supplier.split()[:3]))
                entry = self.post(
                    "AC",
                    day,
                    f"Facture {number} {supplier} – {what} {month:02d}/{year}",
                    [(account, ht, 0), (vat_account or "445400", vat, 0), ("401100", 0, ht + vat)],
                    partner=supplier,
                )
                paid = _workday(day + datetime.timedelta(days=20))
                cash = (index, month) == (4, 4) and "invoice_cash" in self.an
                self.post(
                    "CA" if cash else "BQ",
                    paid,
                    f"{'Règlement en espèces' if cash else 'Virement'} {supplier} facture {number}",
                    [("401100", ht + vat, 0), ("571100" if cash else "521100", 0, ht + vat)],
                    partner=supplier,
                )
                if (index, month) in sampled:
                    inv = self.capture(
                        entry,
                        supplier,
                        number,
                        day,
                        f"{what} {month:02d}/{year}",
                        ht,
                        vat,
                        account,
                        paid,
                    )
                    if cash:
                        inv["payment_method"] = "cash"
                    if index == 2 and "invoice_no_dgi" in self.an:
                        inv["dgi_reference"] = ""
            # bank charges, debited by the bank at month end
            fee = self.amount(45_000, 80_000, 100, scale=False)
            fee_vat = round(fee * VAT)
            self.pay(
                _workday(_month_end(year, month), back=True),
                f"Frais de tenue de compte et commissions bancaires {month:02d}/{year}",
                [("631800", fee, 0), ("445400", fee_vat, 0), ("521100", 0, fee + fee_vat)],
            )

    def petty_cash(self):
        year = self.year
        for month in range(1, 13):
            days = _workdays(year, month)
            for account, what, low, high, count in PETTY:
                for _i in range(count):
                    day = self.pick(days)
                    amount = self.amount(low * 1000, high * 1000, 500, scale=False)
                    label = what
                    if account == "638400":
                        label = f"{what} {self.pick(CITIES)} – {self.pick(EMPLOYEES[1:8])[1]}"
                    self.post(
                        "CA",
                        day,
                        label,
                        [(account, amount, 0), ("571100", 0, amount)],
                        kind="petty",
                    )
            if month in (3, 7, 11):
                # small invoice with VAT paid in cash, below the cash limit
                supplier = "PAPETERIE DU CENTRE"
                ht = (38_000, 52_000, 46_500)[month // 4]
                vat = round(ht * VAT)
                number = self.supplier_number("PDC")
                day = days[10]
                entry = self.post(
                    "CA",
                    day,
                    f"Facture {number} {supplier} – fournitures de bureau (espèces)",
                    [("604700", ht, 0), ("445200", vat, 0), ("571100", 0, ht + vat)],
                )
                self.capture(
                    entry,
                    supplier,
                    number,
                    day,
                    "Fournitures de bureau (ramettes, cartouches)",
                    ht,
                    vat,
                    "604700",
                    day,
                    payment_method="cash",
                )

    # -------------------------------------------- rents, fees and commissions
    def rents(self):
        year = self.year
        for month in range(1, 13):
            tag = f"{month:02d}/{year}"
            day = _workday(datetime.date(year, month, 5))
            base = withheld = 0
            for what, landlord, rent in (
                ("magasin Akwa", SHOP_LANDLORD, 1_500_000),
                ("villa de fonction du gérant", VILLA_LANDLORD, 450_000),
            ):
                kept = round(rent * 0.05)
                if what.startswith("magasin") and month >= 7 and "rent_no_withholding" in self.an:
                    kept = 0
                self.pay(
                    day,
                    f"Loyer {what} {tag} – {landlord}",
                    [
                        ("622200", rent, 0),
                        ("447400", 0, kept, f"Retenue 5 % sur loyer {what} {tag} – {landlord}"),
                        ("521100", 0, rent - kept),
                    ],
                )
                base, withheld = base + rent, withheld + kept
            # warehouse rented from a company: invoice with VAT, 10 % withheld
            rent, vat = 1_200_000, round(1_200_000 * VAT)
            number = f"LOY-{year}-{month:02d}"
            invoice_day = _workday(datetime.date(year, month, 2))
            entry = self.post(
                "AC",
                invoice_day,
                f"Facture {number} {DEPOT_LANDLORD} – loyer entrepôt Bassa {tag}",
                [("622200", rent, 0), ("445400", vat, 0), ("401100", 0, rent + vat)],
                partner=DEPOT_LANDLORD,
            )
            kept = round(rent * 0.10)
            self.pay(
                day,
                f"Virement {DEPOT_LANDLORD} loyer entrepôt Bassa {tag}",
                [
                    ("401100", rent + vat, 0),
                    (
                        "447400",
                        0,
                        kept,
                        f"Retenue 10 % sur loyer entrepôt Bassa {tag} – {DEPOT_LANDLORD}",
                    ),
                    ("521100", 0, rent + vat - kept),
                ],
                partner=DEPOT_LANDLORD,
            )
            if month in (2, 8):
                self.capture(
                    entry,
                    DEPOT_LANDLORD,
                    number,
                    invoice_day,
                    f"Loyer entrepôt Bassa {tag}",
                    rent,
                    vat,
                    "622200",
                    day,
                )
            base, withheld = base + rent, withheld + kept
            self.withholdings.setdefault(month, {})["rent_withholding"] = (base, withheld)
            if "shareholder_vehicle_rent" in self.an:
                self.post(
                    "OD",
                    _workday(datetime.date(year, month, 3)),
                    f"Location véhicule Toyota Fortuner {tag} – {MANAGER}",
                    [("622300", 350_000, 0), ("462000", 0, 350_000)],
                    partner=MANAGER,
                )

    def fees(self):
        year = self.year
        for month in range(1, 13):
            tag = f"{month:02d}/{year}"
            base = withheld = 0
            if month % 3 == 0:
                quarter = f"T{month // 3} {year}"
                ht = 1_500_000
                vat = round(ht * VAT)
                number = f"H{self.yy}-{month // 3:03d}"
                day = _workday(datetime.date(year, month, 18))
                entry = self.post(
                    "AC",
                    day,
                    f"Facture {number} {ACCOUNTANT} – honoraires tenue de comptabilité {quarter}",
                    [("632400", ht, 0), ("445400", vat, 0), ("401100", 0, ht + vat)],
                    partner=ACCOUNTANT,
                )
                paid = _workday(datetime.date(year, month, 27))
                kept = round(ht * 0.05)
                self.pay(
                    paid,
                    f"Virement {ACCOUNTANT} facture {number}",
                    [
                        ("401100", ht + vat, 0),
                        ("447600", 0, kept, f"Retenue 5 % sur honoraires {quarter} – {ACCOUNTANT}"),
                        ("521100", 0, ht + vat - kept),
                    ],
                    partner=ACCOUNTANT,
                )
                if month in (3, 9):
                    self.capture(
                        entry,
                        ACCOUNTANT,
                        number,
                        day,
                        f"Honoraires de tenue de comptabilité {quarter}",
                        ht,
                        vat,
                        "632400",
                        paid,
                    )
                base, withheld = base + ht, withheld + kept
            commission = self.amount(250_000, 600_000, 500)
            day = _workday(datetime.date(year, month, 24))
            self.post(
                "AC",
                day,
                f"Commission sur ventes {tag} – {SALES_AGENT} (apporteur d'affaires)",
                [("632200", commission, 0), ("401100", 0, commission)],
                partner=SALES_AGENT,
            )
            kept = round(commission * 0.10)
            self.pay(
                _workday(day + datetime.timedelta(days=2)),
                f"Virement {SALES_AGENT} commission sur ventes {tag}",
                [
                    ("401100", commission, 0),
                    ("447600", 0, kept, f"Retenue 10 % sur commission {tag} – {SALES_AGENT}"),
                    ("521100", 0, commission - kept),
                ],
                partner=SALES_AGENT,
            )
            self.withholdings.setdefault(month, {})["withholding"] = (
                base + commission,
                withheld + kept,
            )

    def remit_withholdings(self):
        """Rent, fee and commission withholdings are declared and paid over by
        the 15th of the following month, in one transfer."""
        for month in range(1, 13):
            lines = []
            for tax_type, account in (("rent_withholding", "447400"), ("withholding", "447600")):
                base, withheld = self.withholdings[month][tax_type]
                if withheld:
                    self.declare(tax_type, month, base, withheld)
                    lines.append((account, withheld, 0))
            total = sum(line[1] for line in lines)
            self.pay(
                _tax_day(self.year, month),
                f"Reversement des retenues à la source {month:02d}/{self.year}",
                [*lines, ("521100", 0, total)],
            )

    # ---------------------------------------------------------------- payroll
    def payslips(self, month):
        year = self.year
        lines = []
        for emp_id, name, _job, base, benefit, first, last in EMPLOYEES:
            if not first <= month <= last:
                continue
            if year != YEAR:
                base = round(base * 0.95 / 1000) * 1000
                benefit = round(benefit * 0.95 / 1000) * 1000
            # 13th month paid in December to the staff present all year
            gross = base * 2 if month == 12 and (first, last) == (1, 12) else base
            taxable = gross + benefit
            cnps = round(min(gross, 750_000) * 0.042)
            irpp = irpp_monthly(taxable, cnps) if gross >= 62_000 else 0
            rav = rav_monthly(gross)
            if emp_id == "E001" and "irpp_underwithheld" in self.an:
                irpp, rav = round(irpp * 0.6), 0
            lines.append(
                {
                    "employee_id": emp_id,
                    "employee_name": name,
                    "month": datetime.date(year, month, 1),
                    "gross_salary": float(gross),
                    "benefits_in_kind": float(benefit),
                    "taxable_salary": float(taxable),
                    "irpp_withheld": float(irpp),
                    "cnps_employee": float(cnps),
                    "cnps_employer": float(round(min(gross, 750_000) * 0.1295)),
                    "cfc_employee": float(round(taxable * 0.01)),
                    "rav": float(rav),
                    "expatriate": False,
                }
            )
        return lines

    def payroll_run(self):
        year = self.year
        for month in range(1, 13):
            tag = f"{month:02d}/{year}"
            lines = self.payslips(month)
            self.payroll += lines
            sums = {key: int(sum(r[key] for r in lines)) for key in PAYSLIP_AMOUNTS}
            gross, benefit = sums["gross_salary"], sums["benefits_in_kind"]
            taxable, irpp, rav = sums["taxable_salary"], sums["irpp_withheld"], sums["rav"]
            cnps, employer, cfc = sums["cnps_employee"], sums["cnps_employer"], sums["cfc_employee"]
            net = gross - cnps - irpp - cfc - rav
            cfc_employer, fne = round(taxable * 0.015), round(taxable * 0.01)
            day = _workday(datetime.date(year, month, 26), back=True)
            housing = f"Paie {tag} – avantages en nature (logement du gérant)"
            self.post(
                "PA",
                day,
                f"Paie {tag} – salaires bruts",
                [
                    ("661100", gross, 0),
                    ("661700", benefit, 0, housing),
                    ("781000", 0, benefit, housing),
                    ("431100", 0, cnps, f"Paie {tag} – CNPS part salariale"),
                    ("447100", 0, irpp, f"Paie {tag} – IRPP et CAC retenus"),
                    ("447200", 0, cfc, f"Paie {tag} – CFC part salariale"),
                    ("447300", 0, rav, f"Paie {tag} – redevance audiovisuelle"),
                    ("422000", 0, net, f"Paie {tag} – salaires nets à payer"),
                ],
            )
            self.post(
                "PA",
                day,
                f"Paie {tag} – charges patronales",
                [
                    ("664100", employer, 0, f"Paie {tag} – CNPS part patronale"),
                    ("431100", 0, employer, f"Paie {tag} – CNPS part patronale"),
                    ("641300", cfc_employer + fne, 0, f"Paie {tag} – CFC patronal et FNE"),
                    ("442800", 0, cfc_employer + fne, f"Paie {tag} – CFC patronal et FNE"),
                ],
            )
            self.pay(
                _workday(day + datetime.timedelta(days=2)),
                f"Virement des salaires {tag}",
                [("422000", net, 0), ("521100", 0, net)],
            )
            capped = int(sum(min(r["gross_salary"], 750_000) for r in lines))
            self.declare("irpp", month, taxable, irpp)
            self.declare("cfc", month, taxable, cfc + cfc_employer)
            self.declare("fne", month, taxable, fne)
            self.declare("rav", month, gross, rav)
            self.pay(
                _tax_day(year, month),
                f"Règlement DIPE {tag} (IRPP, CFC, FNE, RAV)",
                [
                    ("447100", irpp, 0),
                    ("447200", cfc, 0),
                    ("447300", rav, 0),
                    ("442800", cfc_employer + fne, 0),
                    ("521100", 0, irpp + cfc + rav + cfc_employer + fne),
                ],
            )
            if month == 9 and "missing_cnps_return" in self.an:
                continue
            self.declare("cnps", month, capped, cnps + employer)
            self.pay(
                _tax_day(year, month),
                f"Règlement des cotisations CNPS {tag}",
                [("431100", cnps + employer, 0), ("521100", 0, cnps + employer)],
            )
        if "salaries_off_payroll" in self.an:
            self.pay(
                datetime.date(year, 12, 20),
                "Primes exceptionnelles de fin d'année (hors bulletins de paie)",
                [("661200", 6_500_000, 0), ("521100", 0, 6_500_000)],
            )

    # ------------------------------------------------- financing and one-offs
    def financing(self):
        year = self.year
        balance = -self.opening.get("162000", 0)
        for month in range(1, 13):
            interest = round(balance * 0.09 / 12)
            self.pay(
                _workday(datetime.date(year, month, 25)),
                f"Échéance emprunt {BANK} n° 2021-0457 {month:02d}/{year}",
                [
                    ("162000", 2_500_000, 0),
                    ("671200", interest, 0, f"Intérêts emprunt n° 2021-0457 {month:02d}/{year}"),
                    ("521100", 0, 2_500_000 + interest),
                ],
            )
            balance -= 2_500_000
        # allocation of the previous year's result and dividends
        result = -self.opening.get("131000", 0)
        reserve = max(min(round(result * 0.10), 20_000_000 + self.opening.get("111000", 0)), 0)
        dividends = 30_000_000 if year == YEAR else 25_000_000
        meeting = datetime.date(year, 6, 28)
        self.post(
            "OD",
            meeting,
            f"Affectation du résultat {year - 1} – AGO du {meeting:%d/%m/%Y}",
            [
                ("131000", result, 0),
                ("111000", 0, reserve),
                ("465000", 0, dividends),
                ("121000", 0, result - reserve - dividends),
            ],
        )
        ircm = round(dividends * (0.05 if "ircm_underdeclared" in self.an else IRCM_DIVIDENDS))
        self.pay(
            datetime.date(year, 7, 10),
            f"Paiement des dividendes {year - 1} aux associés",
            [
                ("465000", dividends, 0),
                ("447800", 0, ircm, f"IRCM retenu sur dividendes {year - 1}"),
                ("521100", 0, dividends - ircm),
            ],
        )
        self.declare("ircm", 7, dividends, ircm)
        self.pay(
            _tax_day(year, 7),
            f"Reversement IRCM sur dividendes {year - 1}",
            [("447800", ircm, 0), ("521100", 0, ircm)],
        )

    def one_offs(self):
        year = self.year
        # business licence, assessed on the previous year's turnover
        patente = round(self.prior_turnover * 0.00159 / 100) * 100
        unpaid = "unpaid_patente" in self.an
        self.post(
            "OD" if unpaid else "BQ",
            datetime.date(year, 2, 26),
            f"Patente {year} – avis d'imposition",
            [("641200", patente, 0), ("442800" if unpaid else "521100", 0, patente)],
        )
        self.declare(
            "patente",
            1,
            self.prior_turnover,
            patente,
            kind="notice",
            filed=datetime.date(year, 2, 26),
            paid=0 if unpaid else None,
        )
        land = ASSETS[0][5]
        tax = round(land * 0.001)
        self.pay(
            datetime.date(year, 3, 12),
            f"Taxe foncière {year} – terrain Bonabéri",
            [("641100", tax, 0), ("521100", 0, tax)],
        )
        self.declare("foncier", 1, land, tax, kind="notice", filed=datetime.date(year, 3, 12))
        self.pay(
            datetime.date(year, 1, 18),
            f"Enregistrement du bail du magasin Akwa {year}",
            [
                ("646100", 900_000, 0),
                ("646200", 30_000, 0, "Timbres fiscaux sur bail du magasin Akwa"),
                ("521100", 0, 930_000),
            ],
        )
        for month, donee in (
            (5, "Orphelinat Sainte-Thérèse de Bonabéri"),
            (8, "Association des jeunes de Bali (tournoi de vacances)"),
        ):
            self.pay(
                datetime.date(year, month, 16),
                f"Don {donee}",
                [("658200", 1_000_000, 0), ("521100", 0, 1_000_000)],
            )
        premium = 4_200_000 if year == YEAR else 4_000_000
        self.pay(
            datetime.date(year, 7, 1),
            f"Prime d'assurance multirisque et flotte 07/{year}-06/{year + 1} – {INSURER}",
            [("625100", premium, 0), ("521100", 0, premium)],
        )
        self.post(
            "OD",
            datetime.date(year, 12, 31),
            f"Charges constatées d'avance – assurance 01-06/{year + 1}",
            [("476000", premium // 2, 0), ("625100", 0, premium // 2)],
        )
        self.post(
            "OD",
            datetime.date(year + 1, 1, 2),
            f"Extourne des charges constatées d'avance – assurance 01-06/{year + 1}",
            [("625100", premium // 2, 0), ("476000", 0, premium // 2)],
        )
        # software maintenance by a non-resident: TSR withheld at payment and
        # VAT self-assessed (reverse charge)
        ht = 4_000_000
        day = datetime.date(year, 8, 5)
        number = f"SL-{year}-0{self.between(100, 999)}"
        what = "Maintenance annuelle du logiciel de gestion"
        self_assessed = f"TVA autoliquidée sur facture {number} {FOREIGN_SERVICE}"
        entry = self.post(
            "AC",
            day,
            f"Facture {number} {FOREIGN_SERVICE} – {what} (prestataire non résident)",
            [
                ("624300", ht, 0),
                ("401200", 0, ht),
                ("445400", round(ht * VAT), 0, self_assessed),
                ("443200", 0, round(ht * VAT), self_assessed),
            ],
            partner=FOREIGN_SERVICE,
        )
        paid = datetime.date(year, 8, 28)
        tsr = round(ht * TSR)
        self.pay(
            paid,
            f"Transfert international {FOREIGN_SERVICE} facture {number}",
            [
                ("401200", ht, 0),
                ("447500", 0, tsr, f"TSR 15 % retenue sur facture {number} {FOREIGN_SERVICE}"),
                ("521100", 0, ht - tsr),
            ],
            partner=FOREIGN_SERVICE,
        )
        self.declare("tsr", 8, ht, tsr)
        self.pay(
            _tax_day(year, 8),
            f"Reversement TSR 08/{year}",
            [("447500", tsr, 0), ("521100", 0, tsr)],
        )
        self.capture(
            entry,
            FOREIGN_SERVICE,
            number,
            day,
            what,
            ht,
            0,
            "624300",
            paid,
            is_import=True,
            supplier_address="Montpellier, France",
        )
        # advances at year end
        customer = CUSTOMERS[0]
        self.pay(
            datetime.date(year, 12, 20),
            f"Avance sur commande {customer} (chantier de Kribi)",
            [("521100", 5_000_000, 0), ("419100", 0, 5_000_000)],
            partner=customer,
        )
        self.post(
            "OD",
            datetime.date(year + 1, 1, 22),
            f"Imputation de l'avance sur commande {customer}",
            [("419100", 5_000_000, 0), ("411100", 0, 5_000_000)],
            partner=customer,
        )
        # deposit on the container ordered for February (see import_goods)
        supplier = FOREIGN_SUPPLIERS[0][0]
        self.pay(
            datetime.date(year, 12, 18),
            f"Acompte sur commande {supplier} (proforma PI-{self.yy}12)",
            [("409100", 8_000_000, 0), ("521100", 0, 8_000_000)],
            partner=supplier,
        )

    def assets(self):
        year = self.year
        for code, name, account, _dep, acquired, gross, _rate in ASSETS:
            if acquired[0] != year or code not in ASSET_SUPPLIERS:
                continue
            supplier = ASSET_SUPPLIERS[code]
            day = _date(acquired)
            vat = round(gross * VAT)
            number = self.supplier_number("".join(w[0] for w in supplier.split()[:3]))
            entry = self.post(
                "AC",
                day,
                f"Facture {number} {supplier} – {name}",
                [(account, gross, 0), ("445100", vat, 0), ("481000", 0, gross + vat)],
                partner=supplier,
            )
            paid = _workday(day + datetime.timedelta(days=30))
            self.pay(
                paid,
                f"Virement {supplier} facture {number}",
                [("481000", gross + vat, 0), ("521100", 0, gross + vat)],
                partner=supplier,
            )
            self.capture(entry, supplier, number, day, name, gross, vat, account, paid)
        code, when, price, buyer = DISPOSAL
        if when[0] != year:
            return
        asset = next(a for a in ASSETS if a[0] == code)
        day = _date(when)
        charge, accumulated = depreciation(asset, year, self.an)
        vat = round(price * VAT)
        self.post(
            "OD",
            day,
            f"Dotation aux amortissements {when[1]} mois – {asset[1]} cédé",
            [("681300", charge, 0), (asset[3], 0, charge)],
        )
        self.post(
            "OD",
            day,
            f"Sortie d'actif – {asset[1]} cédé le {day:%d/%m/%Y}",
            [
                (asset[3], accumulated, 0),
                ("812000", asset[5] - accumulated, 0),
                (asset[2], 0, asset[5]),
            ],
        )
        self.post(
            "OD",
            day,
            f"Cession {asset[1]} à {buyer}",
            [
                ("485000", price + vat, 0),
                ("822000", 0, price),
                ("443100", 0, vat, f"TVA sur cession {asset[1]}"),
            ],
            partner=buyer,
        )
        self.pay(
            _workday(day + datetime.timedelta(days=8)),
            f"Encaissement cession {asset[1]} – {buyer}",
            [("521100", price + vat, 0), ("485000", 0, price + vat)],
            partner=buyer,
        )

    # ------------------------------------------------------ seeded anomalies
    def seed(self):
        """Irregular entries of the anomaly variants (no random draw: the rest
        of the year stays what it is in the clean file)."""
        year, an = self.year, self.an
        if "suspense_account" in an:
            self.pay(
                datetime.date(year, 11, 14),
                "Virement reçu – donneur d'ordre à identifier",
                [("521100", 3_400_000, 0), ("471000", 0, 3_400_000)],
            )
        if "prior_year_correction" in an:
            supplier = OVERHEADS[0][1]
            self.post(
                "AC",
                datetime.date(year, 3, 20),
                f"Régularisation facture électricité exercice {year - 1} – {supplier}",
                [("605200", 950_000, 0), ("401100", 0, 950_000)],
                partner=supplier,
            )
            self.pay(
                datetime.date(year, 4, 5),
                f"Virement {supplier} régularisation {year - 1}",
                [("401100", 950_000, 0), ("521100", 0, 950_000)],
                partner=supplier,
            )
        if "cash_payment" in an:
            supplier = GOODS_SUPPLIERS[5][0]
            self.post(
                "CA",
                datetime.date(year, 5, 22),
                f"Règlement en espèces du solde {supplier}",
                [("401100", 850_000, 0), ("571100", 0, 850_000)],
                partner=supplier,
            )
        if "donations" in an:
            self.pay(
                datetime.date(year, 10, 10),
                "Don Fondation Espoir du Littoral",
                [("658200", 9_000_000, 0), ("521100", 0, 9_000_000)],
            )
        if "penalty" in an:
            self.pay(
                datetime.date(year, 9, 12),
                "Pénalités de retard sur cotisations CNPS du 2e trimestre",
                [("647100", 640_000, 0), ("521100", 0, 640_000)],
            )
        if "small_equipment" in an:
            supplier = "QUINCAILLERIE INDUSTRIELLE DE BASSA SARL"
            ht, vat = 1_450_000, round(1_450_000 * VAT)
            self.post(
                "AC",
                datetime.date(year, 6, 6),
                f"Facture QIB/{year}/00412 {supplier} – nettoyeurs haute pression et compresseur",
                [("605600", ht, 0), ("445200", vat, 0), ("401100", 0, ht + vat)],
                partner=supplier,
            )
            self.pay(
                datetime.date(year, 6, 26),
                f"Virement {supplier} facture QIB/{year}/00412",
                [("401100", ht + vat, 0), ("521100", 0, ht + vat)],
                partner=supplier,
            )
        if "fees_no_withholding" in an:
            lawyer = "CABINET D'AVOCATS EYOUM ET PARTENAIRES"
            ht, vat = 3_000_000, round(3_000_000 * VAT)
            self.post(
                "AC",
                datetime.date(year, 4, 18),
                f"Facture 2024-117 {lawyer} – honoraires recouvrement de créances clients",
                [("632400", ht, 0), ("445400", vat, 0), ("401100", 0, ht + vat)],
                partner=lawyer,
            )
            self.pay(
                datetime.date(year, 5, 3),
                f"Virement {lawyer} facture 2024-117",
                [("401100", ht + vat, 0), ("521100", 0, ht + vat)],
                partner=lawyer,
            )
        if "foreign_service" in an:
            consultant = "BUREAU CONSEIL DIGITAL SARL"
            what = "Assistance technique au paramétrage du logiciel de gestion"
            day = datetime.date(year, 10, 7)
            entry = self.post(
                "AC",
                day,
                f"Facture BCD-2024-088 {consultant} – {what} (prestataire non résident, Abidjan)",
                [("632800", 6_000_000, 0), ("401200", 0, 6_000_000)],
                partner=consultant,
            )
            paid = datetime.date(year, 10, 30)
            self.pay(
                paid,
                f"Transfert international {consultant} facture BCD-2024-088",
                [("401200", 6_000_000, 0), ("521100", 0, 6_000_000)],
                partner=consultant,
            )
            self.capture(
                entry,
                consultant,
                "BCD-2024-088",
                day,
                what,
                6_000_000,
                0,
                "632800",
                paid,
                is_import=True,
                supplier_address="Plateau, Abidjan, Côte d'Ivoire",
            )
        if "sale_purchase_cycle" in an:
            partner = "ETS NJOYA MATERIAUX"
            self.invoice(datetime.date(year, 8, 12), partner, 5_000_000, goods=GOODS[1], delay=30)
            self.post(
                "AC",
                datetime.date(year, 8, 24),
                f"Facture NJ/{year}/0231 {partner} – tôles et profilés",
                [("601100", 5_000_000, 0), ("445200", 962_500, 0), ("401100", 0, 5_962_500)],
                partner=partner,
            )
            self.pay(
                datetime.date(year, 9, 23),
                f"Virement {partner} facture NJ/{year}/0231",
                [("401100", 5_962_500, 0), ("521100", 0, 5_962_500)],
                partner=partner,
            )
        if "vat_on_hotel" in an:
            hotel = "HOTEL LE MONT FEBE PALACE SA"
            self.post(
                "AC",
                datetime.date(year, 11, 8),
                f"Facture 24-11-0457 {hotel} – hébergement séminaire des commerciaux",
                [("638400", 800_000, 0), ("445400", 154_000, 0), ("401100", 0, 954_000)],
                partner=hotel,
            )
            self.pay(
                datetime.date(year, 11, 18),
                f"Virement {hotel} facture 24-11-0457",
                [("401100", 954_000, 0), ("521100", 0, 954_000)],
                partner=hotel,
            )
        if "wrong_vat_rate" in an:
            self.invoice(
                datetime.date(year, 2, 14),
                CUSTOMERS[4],
                4_000_000,
                goods=GOODS[0],
                vat_rate=0.175,
                delay=30,
            )
        if "invoice_duplicate" in an:
            first = next(inv for inv in self.sample if inv["account_code"] == "601100")
            copy = self.post(
                "AC",
                _workday(first["invoice_date"] + datetime.timedelta(days=21)),
                first["entry_ref"].label,
                first["entry_ref"].lines,
                partner=first["supplier_name"],
            )
            self.sample.append({**first, "id": len(self.sample) + 1, "entry_ref": copy})
        if "invoice_no_niu" in an:
            next(inv for inv in self.sample if inv["account_code"] == "612000")["supplier_niu"] = ""

    # ----------------------------------------------- treasury, VAT, income tax
    def deposits(self):
        """The till is emptied into the bank whenever it holds more than
        2.5 M at the end of a working day."""
        by_day = {}
        for entry in self.entries:
            if entry.date.year == self.year:
                by_day[entry.date] = by_day.get(entry.date, 0) + entry.net(("571100",))
        till = self.opening.get("571100", 0)
        day, slip = datetime.date(self.year, 1, 1), 0
        while day.year == self.year:
            till += by_day.get(day, 0)
            if not _closed(day) and till > 2_500_000:
                amount = (till - 600_000) // 5_000 * 5_000
                slip += 1
                label = f"Versement d'espèces en banque, bordereau n° {self.yy}{slip:04d}"
                self.post("CA", day, label, [("585000", amount, 0), ("571100", 0, amount)])
                self.pay(day, label, [("521100", amount, 0), ("585000", 0, amount)])
                till -= amount
            day += datetime.timedelta(days=1)

    def vat(self):
        """Monthly settlement of VAT, return built from the books and payment."""
        year = self.year
        credit = self.opening.get("444900", 0)
        for month in range(1, 13):
            tag = f"{month:02d}/{year}"
            sales_vat = -self.month_net(month, ("443100",))
            reverse = -self.month_net(month, ("443200",))
            assets = self.month_net(month, ("445100",))
            goods = self.month_net(month, ("445200",))
            services = self.month_net(month, ("445400",))
            net = sales_vat + reverse - assets - goods - services - credit
            new_credit = max(-net, 0)
            self.post(
                "OD",
                _month_end(year, month),
                f"Liquidation de la TVA {tag}",
                [
                    ("443100", sales_vat, 0),
                    ("443200", reverse, 0),
                    ("445100", 0, assets),
                    ("445200", 0, goods),
                    ("445400", 0, services),
                    ("444100", 0, max(net, 0)),
                    ("444900", max(new_credit - credit, 0), max(credit - new_credit, 0)),
                ],
                kind="vat",
            )
            # declared turnover: sales and the proceeds of asset disposals
            base = -self.month_net(month, ("70", "822"))
            declared = {
                "vat_collected": float(sales_vat + reverse),
                "vat_deductible": float(goods + services),
                "vat_deductible_assets": float(assets),
                "vat_credit_forward": float(credit),
            }
            due, filed = net, _tax_day(year, month)
            if month == 10 and "vat_underdeclared" in self.an:
                base -= 20_000_000
                due -= 3_850_000
                declared["vat_collected"] -= 3_850_000
            if month == 3 and "late_vat" in self.an:
                filed = datetime.date(year, 4, 29)
            credit = new_credit
            if month == 4 and "missing_vat_return" in self.an:
                continue
            self.declare("tva", month, base, due, filed=filed, paid=max(due, 0), **declared)
            if due > 0:
                self.pay(
                    filed, f"Paiement de la TVA {tag}", [("444100", due, 0), ("521100", 0, due)]
                )

    def instalments(self):
        """Monthly IS instalment: 2.2 % of the month's turnover, paid by the
        15th of the following month. December's is paid after the closing,
        against the tax payable."""
        year = self.year
        for month in range(1, 13):
            base = -self.month_net(month, ("70",))
            due = round(base * INSTALMENT_RATE)
            day = _tax_day(year, month)
            unpaid = month == 8 and "unpaid_is_instalment" in self.an
            self.declare("is_instalment", month, base, due, paid=0 if unpaid else None)
            if not unpaid:
                self.pay(
                    day,
                    f"Acompte d'impôt sur les sociétés {month:02d}/{year} (2,2 % du CA)",
                    [("449200" if day.year == year else "441000", due, 0), ("521100", 0, due)],
                )

    def closing(self):
        year = self.year
        end = datetime.date(year, 12, 31)
        # depreciation of the assets held at year end
        charges = {}
        for asset in ASSETS:
            code, _name, account, dep, acquired, gross, rate = asset
            if acquired[0] > year or (code == DISPOSAL[0] and year >= DISPOSAL[1][0]):
                continue
            charge, accumulated = depreciation(asset, year, self.an)
            if code == "I009" and "depreciation_rate" in self.an:
                rate *= 2
            self.fa.append(
                {
                    "asset_code": code,
                    "name": asset[1],
                    "account_code": account,
                    "acquisition_date": _date(acquired),
                    "gross_value": float(gross),
                    "depreciation_rate": round(rate * 100, 2),
                    "depreciation_year": float(charge),
                    "accumulated_depreciation": float(accumulated),
                    "net_value": float(gross - accumulated),
                }
            )
            if charge:
                expense = "681200" if account.startswith("21") else "681300"
                charges[expense] = charges.get(expense, 0) + charge
                charges[dep] = charges.get(dep, 0) - charge
        self.post(
            "OD",
            end,
            f"Dotations aux amortissements de l'exercice {year}",
            [(code, max(v, 0), max(-v, 0)) for code, v in sorted(charges.items())],
        )
        # stock count: cost of goods sold at the year's cost ratio
        opening = self.opening.get("311000", 0)
        purchases = self.total(("601",))
        final = round((opening + purchases - self.cost * sum(self.goods_sales)) / 1000) * 1000
        self.post(
            "OD",
            end,
            f"Annulation du stock initial de marchandises au 01/01/{year}",
            [("603100", opening, 0), ("311000", 0, opening)],
        )
        self.post(
            "OD",
            end,
            f"Stock final de marchandises, inventaire physique du 31/12/{year}",
            [("311000", final, 0), ("603100", 0, final)],
        )
        # interest on the shareholder's current account, IRCM withheld
        rate = 0.09 if "shareholder_interest_rate" in self.an else 0.05
        interest = round(-self.opening.get("462000", 0) * rate)
        ircm = round(interest * IRCM)
        self.post(
            "OD",
            end,
            f"Intérêts du compte courant d'associé {year} ({rate:.0%}) – {MANAGER}",
            [
                ("674100", interest, 0),
                ("447800", 0, ircm, f"IRCM retenu sur intérêts du compte courant {year}"),
                ("462000", 0, interest - ircm),
            ],
            partner=MANAGER,
        )
        self.declare("ircm", 12, interest, ircm)
        self.pay(
            _tax_day(year, 12),
            f"Reversement IRCM sur intérêts du compte courant {year}",
            [("447800", ircm, 0), ("521100", 0, ircm)],
        )
        # income tax: 27.5 % of the taxable result rounded down to the
        # thousand (CGI art. 17), not below the minimum tax
        result = -self.total(("6", "7", "81", "82", "83", "84", "85", "86", "87", "88"))
        turnover = -self.total(("70",))
        taxable = max(result, 0) // 1000 * 1000
        tax = max(round(taxable * IS_RATE), round(turnover * INSTALMENT_RATE))
        paid = self.total(("449200",))
        self.post(
            "OD",
            end,
            f"Impôt sur les sociétés de l'exercice {year}",
            [("891000", tax, 0), ("441000", 0, tax)],
        )
        self.post(
            "OD",
            end,
            f"Imputation des acomptes d'impôt sur les sociétés {year}",
            [("441000", paid, 0), ("449200", 0, paid)],
        )
        instalments = sum(r["tax_paid"] for r in self.returns if r["tax_type"] == "is_instalment")
        filed = datetime.date(year + 1, 3, 14)
        declared_tax, declared_base = tax, taxable
        if "is_return_below_books" in self.an:
            declared_tax, declared_base = tax - 4_000_000, taxable - 14_545_000
        balance = max(declared_tax - instalments, 0)
        self.declare(
            "is", 12, declared_base, declared_tax, kind="annual", filed=filed, paid=balance
        )
        if tax - instalments > 0:
            self.pay(
                filed,
                f"Solde de l'impôt sur les sociétés {year}",
                [("441000", tax - instalments, 0), ("521100", 0, tax - instalments)],
            )
        self.stats.update(turnover=turnover, result=result, taxable=taxable, tax=tax)

    # ------------------------------------------------------------ the result
    def run(self):
        self.sales()
        self.purchases()
        self.overheads()
        self.petty_cash()
        self.rents()
        self.fees()
        self.remit_withholdings()
        self.payroll_run()
        self.financing()
        self.one_offs()
        self.assets()
        self.seed()
        self.deposits()
        self.vat()
        self.instalments()
        self.closing()
        self.finalise()
        return self

    def finalise(self):
        year = self.year
        entries = [e for e in self.entries if e.date.year == year]
        opening = [(code, max(v, 0), max(-v, 0)) for code, v in sorted(self.opening.items())]
        if opening:
            entries.append(
                _Entry(
                    "AN",
                    datetime.date(year, 1, 1),
                    f"À nouveaux au 01/01/{year}",
                    opening,
                    "",
                    "AN",
                    "opening",
                    (0, 0),
                )
            )
        entries.sort(key=lambda e: (e.date, e.seq))
        counters = {}
        for entry in entries:
            key = (entry.journal, entry.prefix)
            counters[key] = counters.get(key, 0) + 1
            entry.ref = f"{entry.prefix}{self.yy}-{counters[key]:05d}"
        if "backdated_entry" in self.an:
            june = [e for e in entries if e.kind == "petty" and e.date.month == 6]
            june[-1].date = datetime.date(year, 6, 3)
        movements, bank, low = {}, self.opening.get("521100", 0), None
        for entry in entries:
            text = entry.text()
            for line in entry.lines:
                code, debit, credit = line[0], line[1], line[2]
                self.gl.append(
                    {
                        "date": entry.date,
                        "journal": entry.journal,
                        "entry_ref": entry.ref,
                        "account_code": code,
                        "account_name": CHART[code],
                        "label": entry.text(line[3]) if len(line) > 3 else text,
                        "partner": entry.partner if code.startswith(PARTNER_ACCOUNTS) else "",
                        "debit": float(debit),
                        "credit": float(credit),
                    }
                )
                if entry.kind == "opening":
                    continue
                total = movements.setdefault(code, [0, 0])
                total[0] += debit
                total[1] += credit
                if code == "521100":
                    bank += debit - credit
            low = bank if low is None else min(low, bank)
        self.next_opening = {}
        for code in sorted(set(movements) | set(self.opening)):
            start = self.opening.get(code, 0)
            debit, credit = movements.get(code, (0, 0))
            end = start + debit - credit
            self.tb.append(
                {
                    "account_code": code,
                    "account_name": CHART[code],
                    "opening_debit": float(max(start, 0)),
                    "opening_credit": float(max(-start, 0)),
                    "period_debit": float(debit),
                    "period_credit": float(credit),
                    "closing_debit": float(max(end, 0)),
                    "closing_credit": float(max(-end, 0)),
                }
            )
            if code[0] in "12345":
                self.next_opening[code] = end
            else:
                self.next_opening["131000"] = self.next_opening.get("131000", 0) + end
        for inv in self.sample:
            inv["entry_ref"] = inv["entry_ref"].ref
        if "unbalanced_entry" in self.an:
            line = next(
                r
                for r in self.gl
                if r["journal"] == "AC" and r["date"].month == 3 and r["credit"] > 45_000
            )
            line["credit"] -= 45_000
        self.stats.update(lowest_bank=low, entries=len(entries), lines=len(self.gl))


# ---------------------------------------------------------------- the data set
def _opening_2023():
    """Balance sheet at 1 January 2023: the assets held and their depreciation
    come from ``ASSETS``; retained earnings balance it."""
    opening = dict(OPENING_2023)
    for asset in ASSETS:
        _code, _name, account, dep, acquired, gross, _rate = asset
        if acquired[0] >= YEAR - 1:
            continue
        opening[account] = opening.get(account, 0) + gross
        accumulated = depreciation(asset, YEAR - 2)[1]
        if accumulated:
            opening[dep] = opening.get(dep, 0) - accumulated
    opening["121000"] = -sum(opening.values())
    return opening


def _carry_2023():
    """Settlement in 2023 of the receivables, payables and taxes of the
    opening balance sheet."""
    first = YEAR - 1
    items = []

    def add(journal, date, label, lines, partner=""):
        seq = (first - 1, len(items) + 1)
        items.append(_Entry(journal, _workday(date), label, lines, partner, journal, "", seq))

    receivables = (24_000_000, 21_500_000, 17_000_000, 14_500_000, 11_000_000, 8_000_000)
    for index, amount in enumerate(receivables):
        customer = CUSTOMERS[index * 2]
        add(
            "BQ",
            datetime.date(first, 1, 9) + datetime.timedelta(days=7 * index),
            f"Règlement {customer} factures de décembre",
            [("521100", amount, 0), ("411100", 0, amount)],
            customer,
        )
    payables = (22_000_000, 18_500_000, 15_000_000, 12_500_000, 10_000_000)
    for index, amount in enumerate(payables):
        supplier = GOODS_SUPPLIERS[index][0]
        add(
            "BQ",
            datetime.date(first, 1, 6) + datetime.timedelta(days=8 * index),
            f"Virement {supplier} factures de décembre",
            [("401100", amount, 0), ("521100", 0, amount)],
            supplier,
        )
    due = datetime.date(first, 1, 13)
    add(
        "BQ",
        due,
        "Paiement de la TVA de décembre",
        [("444100", 6_200_000, 0), ("521100", 0, 6_200_000)],
    )
    add(
        "BQ",
        due,
        "Règlement DIPE de décembre (IRPP, CFC, FNE, RAV)",
        [
            ("447100", 1_150_000, 0),
            ("447200", 80_000, 0),
            ("447300", 60_000, 0),
            ("442800", 200_000, 0),
            ("521100", 0, 1_490_000),
        ],
    )
    add(
        "BQ",
        due,
        "Règlement des cotisations CNPS de décembre",
        [("431100", 1_250_000, 0), ("521100", 0, 1_250_000)],
    )
    add(
        "BQ",
        due,
        "Reversement des retenues à la source de décembre",
        [("447400", 200_000, 0), ("447600", 60_000, 0), ("521100", 0, 260_000)],
    )
    add(
        "BQ",
        due,
        "Acompte d'impôt sur les sociétés de décembre",
        [("441000", 2_300_000, 0), ("521100", 0, 2_300_000)],
    )
    add(
        "BQ",
        datetime.date(first, 3, 15),
        "Solde de l'impôt sur les sociétés",
        [("441000", 5_500_000, 0), ("521100", 0, 5_500_000)],
    )
    add(
        "OD",
        datetime.date(first, 1, 2),
        "Extourne des charges constatées d'avance – assurance",
        [("625100", 2_000_000, 0), ("476000", 0, 2_000_000)],
    )
    return items


_PRIOR = []


def _prior_year():
    """The 2023 books: simulated once, never seeded with anomalies."""
    if not _PRIOR:
        sim = _Sim(YEAR - 1, 0.96, 0.676, _opening_2023(), _carry_2023(), 1_150_000_000)
        _PRIOR.append(sim.run())
    return _PRIOR[0]


FILES = (
    ("tb", YEAR - 1, f"balance_{YEAR - 1}.csv"),
    ("tb", YEAR, f"balance_{YEAR}.csv"),
    ("gl", YEAR, f"grand_livre_{YEAR}.csv"),
    ("fa", YEAR, f"immobilisations_{YEAR}.csv"),
    ("payroll", YEAR, f"livre_de_paie_{YEAR}.csv"),
)
# CSV columns of each file: header -> record key (French headers of the usual
# accounting exports, recognised by the import wizard).
COLUMNS = {
    "tb": (
        ("N° compte", "account_code"),
        ("Intitulé du compte", "account_name"),
        ("Solde initial débit", "opening_debit"),
        ("Solde initial crédit", "opening_credit"),
        ("Mouvement débit", "period_debit"),
        ("Mouvement crédit", "period_credit"),
        ("Solde débit", "closing_debit"),
        ("Solde crédit", "closing_credit"),
    ),
    "gl": (
        ("Date", "date"),
        ("Journal", "journal"),
        ("N° pièce", "entry_ref"),
        ("Compte", "account_code"),
        ("Intitulé du compte", "account_name"),
        ("Libellé", "label"),
        ("Tiers", "partner"),
        ("Débit", "debit"),
        ("Crédit", "credit"),
    ),
    "fa": (
        ("Code", "asset_code"),
        ("Désignation", "name"),
        ("Compte", "account_code"),
        ("Date acquisition", "acquisition_date"),
        ("Valeur brute", "gross_value"),
        ("Taux", "depreciation_rate"),
        ("Dotation", "depreciation_year"),
        ("Amortissements cumulés", "accumulated_depreciation"),
        ("Valeur nette", "net_value"),
    ),
    "payroll": (
        ("Matricule", "employee_id"),
        ("Nom et prénoms", "employee_name"),
        ("Mois", "month"),
        ("Salaire brut", "gross_salary"),
        ("Avantages en nature", "benefits_in_kind"),
        ("Salaire taxable", "taxable_salary"),
        ("IRPP", "irpp_withheld"),
        ("CNPS salarié", "cnps_employee"),
        ("CNPS patronale", "cnps_employer"),
        ("CFC", "cfc_employee"),
        ("RAV", "rav"),
    ),
}


def _cell(key, value):
    if isinstance(value, datetime.date):
        return f"{value:%m/%Y}" if key == "month" else f"{value:%d/%m/%Y}"
    if isinstance(value, float):
        return f"{value:.0f}" if value == int(value) else f"{value:.2f}"
    return value


@dataclasses.dataclass
class Demo:
    """The data set: ``data`` for the engine, ``csv`` for the import wizard."""

    data: core.CaseData
    anomalies: tuple
    stats: dict

    def rows(self, kind, year):
        return getattr(self.data, kind)[year]

    def csv(self, kind, year):
        """Text of the CSV export (``;`` separated) of one file of ``FILES``."""
        out = io.StringIO()
        writer = csv.writer(out, delimiter=";", lineterminator="\n")
        writer.writerow([header for header, _key in COLUMNS[kind]])
        for row in self.rows(kind, year):
            writer.writerow([_cell(key, row[key]) for _header, key in COLUMNS[kind]])
        return out.getvalue()


def build(anomalies=()):
    """The demo data set, clean or seeded with the named ``ANOMALIES``."""
    anomalies = tuple(anomalies)
    unknown = set(anomalies) - set(ANOMALIES)
    if unknown:
        raise ValueError(f"Unknown anomalies: {sorted(unknown)}")
    prior = _prior_year()
    sim = _Sim(
        YEAR, 1.0, 0.678, prior.next_opening, prior.carry, prior.stats["turnover"], anomalies
    ).run()
    case = dict(CASE)
    if "lpf_dates" in anomalies:
        case.update(
            date_fieldwork_start=datetime.date(2026, 2, 12),
            date_fieldwork_end=datetime.date(2026, 4, 30),
            date_reassessment=datetime.date(2026, 7, 14),
        )
    data = core.CaseData(years=[YEAR - 1, YEAR], rates=rates.get_rates(YEAR))
    data.regime = TAXPAYER["regime"]
    data.case = case
    data.taxpayer = {
        **{key: TAXPAYER[key] for key in ("name", "niu", "regime", "sector", "rccm")},
        "capital": float(TAXPAYER["capital"]),
        "shareholders": [dict(s) for s in SHAREHOLDERS],
        "landlords": [dict(ll) for ll in LANDLORDS],
        "patente_rate": 0.0,
        "patente_class": "",
    }
    data.tb = {YEAR - 1: [dict(r) for r in prior.tb], YEAR: sim.tb}
    data.gl = {YEAR - 1: [], YEAR: sim.gl}
    data.fa = {YEAR - 1: [], YEAR: sim.fa}
    data.payroll = {YEAR - 1: [], YEAR: sim.payroll}
    data.invoices = {YEAR: sim.sample}
    data.returns, data.proofs = sim.returns, sim.proofs
    if hasattr(data, "entries_source"):
        data.entries_source[YEAR] = "gl"
        data.entries_other[YEAR] = {}
    stats = {**sim.stats, "prior": dict(prior.stats)}
    return Demo(data, anomalies, stats)


# ------------------------------------------------- loading into the database
RETURN_FIELDS = (
    "tax_type",
    "document_kind",
    "period",
    "base",
    "tax_due",
    "date_filed",
    "reference",
    *core.VAT_SPLIT_FIELDS,
)


def load_taxpayer(env, company=None):
    """Create the demo taxpayer with its shareholders and landlords."""
    vals = {key: TAXPAYER[key] for key in ("name", "niu", "regime", "sector", "rccm", "capital")}
    street, _sep, city = TAXPAYER["address"].rpartition(", ")
    vals.update(
        street=street,
        city=city,
        shareholder_ids=[(0, 0, dict(s)) for s in SHAREHOLDERS],
        landlord_ids=[(0, 0, dict(ll)) for ll in LANDLORDS],
    )
    if company:
        vals["company_id"] = company.id
    return env["verifiscale.taxpayer"].create(vals)


def load_files(case, demo):
    """Import the CSV files of ``FILES`` into ``case`` through the import
    wizard, as the user of ``case.env``."""
    Wizard = case.env["verifiscale.import.wizard"]
    for kind, year, filename in FILES:
        wizard = Wizard.create(
            {
                "case_id": case.id,
                "kind": kind,
                "fiscal_year": year,
                "file": base64.b64encode(demo.csv(kind, year).encode()),
                "filename": filename,
            }
        )
        wizard.action_read_file()
        if not wizard.balanced:
            wizard.balance_ack = True
        wizard.action_confirm()


def load_documents(case, demo):
    """Enter the returns, their payment proofs and the sampled supplier
    invoices on ``case``, as the user of ``case.env``."""
    env = case.env
    returns = env["verifiscale.tax.return"].create(
        [
            {"case_id": case.id, **{field: ret[field] for field in RETURN_FIELDS}}
            for ret in demo.data.returns
        ]
    )
    by_id = {ret["id"]: record.id for ret, record in zip(demo.data.returns, returns, strict=True)}
    env["verifiscale.payment.proof"].create(
        [
            {
                "case_id": case.id,
                "return_id": by_id[proof["return_id"]],
                **{field: proof[field] for field in ("tax_type", "date", "amount", "reference")},
            }
            for proof in demo.data.proofs
        ]
    )
    env["verifiscale.supplier.invoice"].create(
        [
            {"case_id": case.id, **{key: value for key, value in inv.items() if key != "id"}}
            for invoices in demo.data.invoices.values()
            for inv in invoices
        ]
    )


def load_case(taxpayer, demo, user=None, **vals):
    """Create the audit case of ``taxpayer`` with the LPF dates of the data
    set, then load the files and documents into it as ``user`` (default: the
    user of ``taxpayer.env``). The case covers the comparative year too: a
    trial balance is only imported for a fiscal year of the case."""
    dates = {key: value for key, value in demo.data.case.items() if key.startswith("date_")}
    dates.pop("date_labels", None)
    case = taxpayer.env["verifiscale.audit.case"].create(
        {
            "taxpayer_id": taxpayer.id,
            "company_id": taxpayer.company_id.id,
            "case_type": demo.data.case["case_type"],
            "year_from": YEAR - 1,
            "year_to": YEAR,
            **dates,
            **vals,
        }
    )
    working = case.with_user(user) if user else case
    load_files(working, demo)
    load_documents(working, demo)
    if case.state != demo.data.case["state"]:
        # The status flow belongs to the brigade chief: not what is shown here.
        case.sudo()._apply_state(demo.data.case["state"])
    return case
