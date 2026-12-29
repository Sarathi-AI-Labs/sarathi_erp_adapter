# SPDX-License-Identifier: GPL-3.0-only
"""Style sheets are parsed safely by several threads at once (P8-02).

Frappe turns styles into email and print HTML with cssutils. While it parses, cssutils logs what it does not understand, such as a
colour with an alpha channel, by turning off one switch for the whole process; when a parse ends it puts back the value it found
when its parser was made.
With Gunicorn's four threads per worker, a parse that ends turns raising on again under one that is still running, which then fails
with SyntaxErr (1 emailed invoice in about 900 in the P8-02 runs). With the switch off before a request parses anything, every parser
finds and puts back "off". Background workers run one job at a time and need nothing.
"""


def log_instead_of_raise():
	"""before_request hook."""
	import cssutils

	cssutils.log.raiseExceptions = False
