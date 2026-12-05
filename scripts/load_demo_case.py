"""Load the demonstration audit case into a database.

One trading SARL (real regime, turnover of about 1.3 billion XAF), fiscal
year 2024 with the 2023 closing trial balance: trial balances, general
ledger, fixed-asset register and payroll book imported through the import
wizard, tax returns, payment proofs and a sample of supplier invoices
entered on the case. The books carry the irregularities listed in
``ANOMALIES`` of ``addons/verifiscale/tests/realistic.py``; set
``VF_DEMO_CLEAN=1`` to load them without any.

Run it with the Odoo shell, from the repository root:

    docker compose exec -T odoo odoo shell -d <database> --no-http < scripts/load_demo_case.py

It does nothing when the demo taxpayer is already in the database. The case
is created for the current company, without brigade or auditors: assign them
from the case form. The controls are not run: use "Run Controls" on the case.
"""

import os

from odoo.addons.verifiscale.tests import realistic

env = globals()["env"]  # provided by ``odoo shell``
niu = realistic.TAXPAYER["niu"]
existing = env["verifiscale.taxpayer"].with_context(active_test=False).search([("niu", "=", niu)])
if existing:
    print(f"Demo taxpayer {niu} already loaded ({existing[0].display_name}): nothing to do.")
else:
    clean = os.environ.get("VF_DEMO_CLEAN", "").strip().lower() in ("1", "true", "yes")
    demo = realistic.build(() if clean else tuple(realistic.ANOMALIES))
    taxpayer = realistic.load_taxpayer(env, env.company)
    case = realistic.load_case(taxpayer, demo)
    env.cr.commit()
    print(
        f"Demo case {case.display_name} loaded for {taxpayer.display_name}: "
        f"{len(case.dataset_ids)} files, {len(case.tax_return_ids)} returns, "
        f"{len(case.payment_proof_ids)} payment proofs, "
        f"{len(case.supplier_invoice_ids)} supplier invoices; "
        f"{'clean books' if clean else f'{len(demo.anomalies)} seeded irregularities'}."
    )
