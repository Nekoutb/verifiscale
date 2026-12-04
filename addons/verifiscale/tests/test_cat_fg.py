"""Tests of the catalogue controls of categories F, G."""

from odoo.tests import tagged

from .common import VeriFiscaleCase  # noqa: F401


@tagged("post_install", "-at_install", "verifiscale")
class TestCatFG(VeriFiscaleCase):
    pass
