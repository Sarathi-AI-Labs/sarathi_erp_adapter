# SPDX-License-Identifier: GPL-3.0-only
"""P8-02: a style sheet parsed in one thread does not fail because another thread finished its own. Run:
bench --site <site> run-tests --app sarathi_erp_adapter --module sarathi_erp_adapter.tests.test_css_guard"""

import xml.dom

import cssutils
import frappe
from frappe.tests import IntegrationTestCase

from sarathi_erp_adapter import css_guard

# cssutils does not know colours with an alpha channel; alone it logs that and goes on.
SHEET = '@import "other.css"; a { color: #0000001a }'


def parse_while_another_finishes():
	"""Another thread has made its parser, which remembers the switch, before this parse starts, and ends in the middle of it. The
	fetcher runs in the middle of a parse, so it stands in for that thread."""
	other = cssutils.CSSParser()

	def finish_other(_url):
		other.parseString("b { color: red }")
		return None, ""

	return cssutils.CSSParser(fetcher=finish_other).parseString(SHEET)


class TestCssGuard(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(setattr, cssutils.log, "raiseExceptions", cssutils.log.raiseExceptions)
		cssutils.log.raiseExceptions = True  # as the library starts

	def test_without_the_guard_the_other_parse_turns_a_warning_into_an_error(self):
		with self.assertRaises(xml.dom.SyntaxErr):
			parse_while_another_finishes()

	def test_with_the_guard_the_sheet_is_parsed(self):
		css_guard.log_instead_of_raise()
		self.assertIn(
			"a",
			[rule.selectorText for rule in parse_while_another_finishes() if hasattr(rule, "selectorText")],
		)
		self.assertFalse(cssutils.log.raiseExceptions)  # and it stays so after a parse

	def test_every_request_sets_it(self):
		self.assertIn(
			"sarathi_erp_adapter.css_guard.log_instead_of_raise", frappe.get_hooks("before_request")
		)
