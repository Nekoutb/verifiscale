"""Tests of the catalogue controls of categories D."""

from odoo.tests import tagged

from .common import VeriFiscaleCase  # noqa: F401


@tagged("post_install", "-at_install", "verifiscale")
class TestCatD(VeriFiscaleCase):
    pass
