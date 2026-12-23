# SPDX-License-Identifier: GPL-3.0-only
"""The checks on a Core command and the shape of its result (story P4-10, architecture section 5.4). Pure: no Frappe.

Unknown command types and versions are rejected, never guessed. A rejection has a short code (lower case, as the contract's
`CommandResult.error.code`) and a message that never repeats the command's payload.
"""

import re
import uuid
from datetime import UTC, datetime

SUPPORTED: dict[str, frozenset[int]] = {
	"workorder.propose": frozenset({1}),
	"purchase_order.propose": frozenset({1}),
}
MODES = ("user_initiated", "autonomous")
_TENANT = re.compile(r"^[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?$")


class Rejected(Exception):
	"""A command that must not run: `code` is the contract error code."""

	def __init__(self, code: str, message: str):
		super().__init__(message)
		self.code, self.message = code, message


def command_id(raw) -> str | None:
	"""The command's idempotency key if it is a UUID, else None (a command without one cannot be logged)."""
	try:
		return str(uuid.UUID(str(raw["command_id"])))
	except (KeyError, TypeError, ValueError):
		return None


def check(raw, site: str) -> None:
	"""Raise Rejected unless `raw` is a command this adapter may consider. Does not look at the payload's content."""
	if not isinstance(raw, dict):
		raise Rejected("bad_envelope", "the command is not an object")
	for key in ("command_id", "command_type", "command_version", "tenant", "mode", "issued_at", "payload"):
		if raw.get(key) in (None, ""):
			raise Rejected("bad_envelope", f"{key} is missing")
	if command_id(raw) is None:
		raise Rejected("bad_envelope", "command_id is not a UUID")
	if not isinstance(raw["tenant"], str) or not _TENANT.match(raw["tenant"]):
		raise Rejected("bad_envelope", "tenant is not a site name")
	if raw["tenant"] != site:
		raise Rejected("wrong_tenant", "the command is for another tenant")
	if raw["mode"] not in MODES:
		raise Rejected("bad_envelope", "mode must be user_initiated or autonomous")
	if raw["mode"] == "user_initiated" and not (
		isinstance(raw.get("user_request_ref"), str) and 0 < len(raw["user_request_ref"]) <= 2000
	):
		raise Rejected("bad_envelope", "a user_initiated command needs user_request_ref")
	if not isinstance(raw["payload"], dict):
		raise Rejected("bad_envelope", "payload is not an object")
	try:
		datetime.fromisoformat(str(raw["issued_at"]).replace("Z", "+00:00"))
	except ValueError:
		raise Rejected("bad_envelope", "issued_at is not a date-time") from None
	version, ctype = raw["command_version"], raw["command_type"]
	if not isinstance(ctype, str) or ctype not in SUPPORTED:
		raise Rejected("unknown_command_type", "this command type is not supported")
	if isinstance(version, bool) or not isinstance(version, int) or version not in SUPPORTED[ctype]:
		raise Rejected("unsupported_version", "this command version is not supported")


def now_iso() -> str:
	return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def result(
	command_id_: str,
	status: str,
	actor: str,
	mode: str,
	document: dict | None = None,
	error: tuple[str, str] | None = None,
	completed_at: str | None = None,
) -> dict:
	"""A contract CommandResult. A created document is always a draft."""
	out = {
		"command_id": command_id_,
		"status": status,
		"actor": actor[:140],
		"mode": mode,
		"completed_at": completed_at or now_iso(),
	}
	if document:
		out["document"] = {
			"document_type": document["document_type"],
			"document_name": document["document_name"],
			"state": "draft",
		}
	if error:
		out["error"] = {"code": error[0], "message": error[1][:1000]}
	if status == "created" and "document" not in out:
		raise ValueError("a created result needs a document")
	if status in ("rejected", "failed") and "error" not in out:
		raise ValueError(f"a {status} result needs an error")
	return out
