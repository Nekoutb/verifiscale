"""Tests of the catalogue controls of categories A, B, H."""

from odoo.tests import tagged

from .common import VeriFiscaleCase  # noqa: F401


@tagged("post_install", "-at_install", "verifiscale")
class TestCatABH(VeriFiscaleCase):
    pass
