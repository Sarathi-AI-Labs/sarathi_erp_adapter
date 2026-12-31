# SPDX-License-Identifier: GPL-3.0-only
"""For tests that buy, sell or make something: a site on the plan Frappe HR refuses that (hr_only.py), so they cannot run there."""

import unittest

import frappe

needs_books = unittest.skipIf(frappe.conf.get("sarathi_plan") == "hr", "this site is on the plan Frappe HR")
