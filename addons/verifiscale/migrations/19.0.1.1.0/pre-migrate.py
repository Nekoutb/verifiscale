"""Map the provisional dataset kinds to the 26 kinds of the current app."""

from odoo.addons.verifiscale.models.verifiscale_dataset import DATASET_KINDS, LEGACY_KINDS


def migrate(cr, version):
    for old, new in LEGACY_KINDS.items():
        cr.execute("UPDATE verifiscale_dataset SET kind = %s WHERE kind = %s", [new, old])
    valid = tuple(key for key, _label in DATASET_KINDS)
    cr.execute("UPDATE verifiscale_dataset SET kind = 'contract' WHERE kind NOT IN %s", [valid])
