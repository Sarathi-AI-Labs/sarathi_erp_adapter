# SPDX-License-Identifier: GPL-3.0-only
"""The reconciliation arithmetic (stories P4-06 and P4-08), pure. The same definition as Core's `bootstrap.differences`.

Totals are `{aggregate_type: {"count": int, "total": "decimal string"}}`: how many documents of the type there are and the exact sum
of their `grand_total`. Which DocTypes make up a type is `SOURCES`: only DocTypes whose events the outbox actually sends.
"""

from decimal import Decimal, InvalidOperation

SOURCES: dict[str, str] = {"invoice": "Sales Invoice"}
INVOICE_DOCTYPES: tuple[str, ...] = ("Sales Invoice", "Purchase Invoice")
EMPTY = {"count": 0, "total": "0"}


def doctypes_for(aggregate_type: str) -> tuple[str, ...]:
	if aggregate_type == "invoice":
		return INVOICE_DOCTYPES
	return (SOURCES[aggregate_type],) if aggregate_type in SOURCES else ()


def money(value) -> Decimal:
	try:
		return Decimal(str(value if value not in (None, "") else 0))
	except InvalidOperation:
		raise ValueError("a total is not a number") from None


def differences(erp: dict, core: dict) -> list[str]:
	"""Readable differences between the ERP's totals and Core's, by type: counts first, then totals. Empty means clean."""
	out = []
	for kind in sorted(set(erp) | set(core)):
		e, c = erp.get(kind, EMPTY), core.get(kind, EMPTY)
		if int(e["count"]) != int(c["count"]):
			out.append(f"{kind}: count ERP {int(e['count'])}, Core {int(c['count'])}")
		if money(e["total"]) != money(c["total"]):
			out.append(f"{kind}: total ERP {money(e['total'])}, Core {money(c['total'])}")
	return out


def clamp_limit(limit, default: int = 200, maximum: int = 500) -> int:
	if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
		return default
	return min(limit, maximum)
