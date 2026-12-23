# SPDX-License-Identifier: GPL-3.0-only
"""The one place sensitive data is removed before anything goes to an AI provider (story P5-03, architecture section 7.3). Pure.

Every AI-bound payload goes through `for_ai`. Two rule sets, both applied:

* **field names**: a key that names salary, pay, bank or card details, PAN, Aadhaar, GSTIN, passport and similar identity numbers, or a
  secret has its whole value replaced, whatever the value looks like;
* **patterns in text**: PAN, GSTIN, IFSC, an Aadhaar number (12 digits with a valid Verhoeff check), a payment card number (valid Luhn),
  and an account number written after "account" or "a/c" are replaced wherever they appear in free text.

Names, items, quantities, amounts and ordinary words are kept. The result never contains the removed value, and the report says
only how many were removed per rule. A value that is not JSON data (not a dict, list, string, number, bool or None) is refused:
nothing unexpected is sent by accident.
"""

import re

REMOVED = "[REMOVED]"

# normalised key (lower case, letters and digits only) -> removed when the key CONTAINS any of these
FIELD_PARTS = (
	"salary",
	"grosspay",
	"netpay",
	"basicpay",
	"ctc",
	"payslip",
	"wages",
	"bankaccount",
	"accountno",
	"accountnumber",
	"ifsc",
	"iban",
	"swift",
	"routingnumber",
	"cardnumber",
	"cardno",
	"cvv",
	"pan",
	"aadhaar",
	"aadhar",
	"uidai",
	"gstin",
	"taxid",
	"passport",
	"drivinglicen",
	"voterid",
	"ssn",
	"nationalid",
	"identitynumber",
	"idnumber",
	"upi",
	"password",
	"secret",
	"apikey",
	"token",
	"privatekey",
)
# keys that contain a rule above by accident ("company" contains "pan"; "expand", "panel", "span" ...) and are harmless
FIELD_ALLOW = (
	"company",
	"panel",
	"expand",
	"pantry",
	"japan",
	"span",
	"companyname",
	"tokenize",
	"tokenization",
)

_PAN = re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b")
_GSTIN = re.compile(r"\b[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]\b")
_IFSC = re.compile(r"\b[A-Z]{4}0[A-Z0-9]{6}\b")
_AADHAAR = re.compile(r"(?<![0-9])[2-9][0-9]{3}[ -]?[0-9]{4}[ -]?[0-9]{4}(?![0-9])")
_CARD = re.compile(r"(?<![0-9])(?:[0-9][ -]?){13,19}(?![0-9])")
_ACCOUNT = re.compile(
	r"(?i)\b(?:a/c|acct?\.?|account)(?:\s*(?:no|number|num|#))?\.?\s*[:\-]?\s*[0-9][0-9 -]{7,22}[0-9]"
)

_VERHOEFF_D = (
	(0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
	(1, 2, 3, 4, 0, 6, 7, 8, 9, 5),
	(2, 3, 4, 0, 1, 7, 8, 9, 5, 6),
	(3, 4, 0, 1, 2, 8, 9, 5, 6, 7),
	(4, 0, 1, 2, 3, 9, 5, 6, 7, 8),
	(5, 9, 8, 7, 6, 0, 4, 3, 2, 1),
	(6, 5, 9, 8, 7, 1, 0, 4, 3, 2),
	(7, 6, 5, 9, 8, 2, 1, 0, 4, 3),
	(8, 7, 6, 5, 9, 3, 2, 1, 0, 4),
	(9, 8, 7, 6, 5, 4, 3, 2, 1, 0),
)
_VERHOEFF_P = (
	(0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
	(1, 5, 7, 6, 2, 8, 3, 0, 9, 4),
	(5, 8, 0, 3, 7, 9, 6, 1, 4, 2),
	(8, 9, 1, 6, 0, 4, 3, 5, 2, 7),
	(9, 4, 5, 3, 1, 2, 6, 8, 7, 0),
	(4, 2, 8, 6, 5, 7, 3, 9, 0, 1),
	(2, 7, 9, 3, 8, 0, 6, 4, 1, 5),
	(7, 0, 4, 6, 9, 1, 3, 2, 5, 8),
)


def verhoeff_valid(number: str) -> bool:
	c = 0
	for i, ch in enumerate(reversed(number)):
		c = _VERHOEFF_D[c][_VERHOEFF_P[i % 8][int(ch)]]
	return c == 0


def luhn_valid(number: str) -> bool:
	total, flip = 0, False
	for ch in reversed(number):
		d = int(ch)
		if flip:
			d = d * 2 - 9 if d * 2 > 9 else d * 2
		total += d
		flip = not flip
	return total % 10 == 0


def _sensitive_key(key: str) -> bool:
	norm = re.sub(r"[^a-z0-9]", "", str(key).lower())
	if norm in FIELD_ALLOW:
		return False
	return any(part in norm for part in FIELD_PARTS)


def _clean_text(text: str, report: dict) -> str:
	def sub(pattern, rule, check=None):
		nonlocal text

		def repl(m):
			digits = re.sub(r"[^0-9]", "", m.group(0))
			if check and not check(digits):
				return m.group(0)
			report[rule] = report.get(rule, 0) + 1
			return REMOVED

		text = pattern.sub(repl, text)

	sub(_GSTIN, "gstin")  # before PAN: a GSTIN contains one
	sub(_PAN, "pan")
	sub(_IFSC, "ifsc")
	sub(_ACCOUNT, "bank_account")
	sub(_AADHAAR, "aadhaar", lambda d: len(d) == 12 and verhoeff_valid(d))
	sub(_CARD, "card", lambda d: 13 <= len(d) <= 19 and luhn_valid(d))
	return text


def _walk(value, report: dict):
	if isinstance(value, dict):
		out = {}
		for k, v in value.items():
			if _sensitive_key(k):
				report["field:" + str(k)] = report.get("field:" + str(k), 0) + 1
				out[k] = REMOVED
			else:
				out[k] = _walk(v, report)
		return out
	if isinstance(value, (list, tuple)):
		return [_walk(v, report) for v in value]
	if isinstance(value, str):
		return _clean_text(value, report)
	if value is None or isinstance(value, (bool, int, float)):
		return value
	raise TypeError(f"{type(value).__name__} cannot be sent to an AI provider")


def for_ai(payload):
	"""(clean copy, report). The report maps a rule or field name to how many values were removed; it never holds a value."""
	report: dict = {}
	return _walk(payload, report), report
