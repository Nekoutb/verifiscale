"""Tests of the catalogue controls of categories C."""

from odoo.tests import tagged

from .common import VeriFiscaleCase  # noqa: F401


@tagged("post_install", "-at_install", "verifiscale")
class TestCatC(VeriFiscaleCase):
    pass
