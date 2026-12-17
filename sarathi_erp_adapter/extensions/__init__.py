# SPDX-License-Identifier: GPL-3.0-only
"""Behaviour added to existing DocTypes, one module per extension (story P1-09, architecture section 4.3).

The pattern, which every new extension follows:

1. A plain mixin class (it does not inherit from the DocType's controller) in its own module here.
2. Every method it adds or changes calls `super()` first, so the standard controller and every other app's extension still run.
3. Registered in `hooks.py` with `extend_doctype_class = {"<DocType>": "<dotted path to the mixin>"}`. Frappe v16 puts the mixins
   in front of the standard controller, so several apps can extend one DocType without replacing each other.
4. Never `override_doctype_class`: only one app can win with it and upgrades break more often. It needs a written decision
   record first (`docs/decisions/`), and a test fails while it is in the hooks without one.
5. A bench test proves the standard behaviour still runs and the new rule works.

See `command_marker.py` for the reference.
"""
