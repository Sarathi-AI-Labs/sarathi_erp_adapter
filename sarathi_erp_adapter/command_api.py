# SPDX-License-Identifier: GPL-3.0-only
"""The command endpoint Core calls (story P4-10, architecture section 5.4): `POST /api/method/sarathi_erp_adapter.command_api.run`.

* Core's token is verified first (signature, audience, tenant, lifetime, replay) and must carry `commands:run`.
* The command is checked by `command_rules` (unknown types and versions are rejected, never guessed) and run through a registered
  handler, which uses Frappe's normal document API so every ERP validation, permission and audit rule applies. Handlers arrive with
  the stories for each mode (P4-11, P4-12) and each command type; a type without a handler is answered `failed: not_implemented`.
* **Idempotent.** `command_id` is the name of the `Sarathi Command Log` row. A repeat gets the first result with status `duplicate`; a
  concurrent repeat waits on the row lock, then reads the first result. Every outcome, rejections included, is logged and returned.
* Money, stock and tax documents are drafts (story P4-13): the result's `state` is always `draft`.
"""

import json

import frappe

from sarathi_erp_adapter import command_rules as rules
from sarathi_erp_adapter import core_auth

MAX_BODY_BYTES = (
	256 * 1024
)  # a command is a small JSON object; the whole body is stored in the log, so it is capped before it is parsed

HANDLERS: dict[tuple[str, int], object] = {}
LOG = "Sarathi Command Log"


def register(command_type: str, version: int, handler) -> None:
	"""handler(raw, claims) -> {"document_type", "document_name"}; raise `rules.Rejected` to refuse."""
	HANDLERS[(command_type, version)] = handler


@frappe.whitelist(allow_guest=True, methods=["POST"])
def run():
	from sarathi_erp_adapter import command_modes

	command_modes.install()
	claims = core_auth.verified_claims(core_auth.bearer())
	if "commands:run" not in claims["capabilities"]:
		raise frappe.PermissionError("not allowed")
	raw, problem = parse_body(frappe.request.get_data())
	if problem:
		frappe.local.response["http_status_code"] = problem[0]
		return {"error": problem[1]}
	if rules.command_id(raw) is None:
		frappe.local.response["http_status_code"] = 400
		return {"error": "command_id is missing or not a UUID"}
	return execute(raw, claims)


def parse_body(data: bytes) -> tuple[object, tuple[int, str] | None]:
	"""The command body as JSON, or (None, (http status, message)) when it is too large or not JSON."""
	if len(data or b"") > MAX_BODY_BYTES:
		return None, (413, "the command is too large")
	try:
		return json.loads(data or b"null"), None
	except ValueError:
		return None, (400, "the body is not JSON")


def _stored(command_id: str) -> dict | None:
	row = frappe.db.get_value(LOG, command_id, "result")
	return json.loads(row) if row else None


def _log_received(command_id: str, raw: dict, mode: str, actor: str) -> None:
	frappe.get_doc(
		{
			"doctype": LOG,
			"command_id": command_id,
			"command_type": str(raw.get("command_type"))[:64],
			"command_version": raw.get("command_version")
			if isinstance(raw.get("command_version"), int)
			else 0,
			"mode": mode,
			"actor": actor[:140],
			"status": "Received",
			"request": json.dumps(raw, sort_keys=True, default=str),
		}
	).insert(ignore_permissions=True)


def _discard_partial_work(command_id: str, raw: dict, mode: str, actor: str) -> None:
	"""A command that is refused or fails leaves no document behind: undo what the handler wrote, then write the log row again."""
	frappe.db.rollback()
	_log_received(command_id, raw, mode, actor)


def execute(raw: dict, claims: dict) -> dict:
	command_id = rules.command_id(raw)
	first = _stored(command_id)
	if first:
		return dict(first, status="duplicate")
	mode = raw.get("mode") if raw.get("mode") in rules.MODES else "autonomous"
	actor = claims["user"]
	try:
		_log_received(command_id, raw, mode, actor)
	except frappe.DuplicateEntryError:
		frappe.db.rollback()
		first = _stored(command_id)  # the concurrent first run has committed by now
		if first:
			return dict(first, status="duplicate")
		raise
	try:
		rules.check(raw, frappe.local.site)
		handler = HANDLERS.get((raw["command_type"], raw["command_version"]))
		if handler is None:
			out = rules.result(
				command_id,
				"failed",
				actor,
				mode,
				error=("not_implemented", "no handler for this command yet"),
			)
		else:
			out = rules.result(command_id, "created", actor, mode, document=handler(raw, claims))
	except rules.Rejected as exc:
		_discard_partial_work(
			command_id, raw, mode, actor
		)  # a draft inserted before the approver was refused must not survive
		out = rules.result(command_id, "rejected", actor, mode, error=(exc.code, exc.message))
	except frappe.PermissionError:
		_discard_partial_work(command_id, raw, mode, actor)
		out = rules.result(
			command_id, "rejected", actor, mode, error=("permission_denied", "the user may not do this")
		)
	except Exception:
		_discard_partial_work(
			command_id, raw, mode, actor
		)  # roll back first: a rollback after log_error would erase the Error Log row
		frappe.log_error(
			title="Sarathi command failed"
		)  # the traceback stays in the Error Log, not in the answer
		out = rules.result(
			command_id, "failed", actor, mode, error=("internal_error", "the command could not be completed")
		)
	_finish(command_id, out)
	return out


def _finish(command_id: str, out: dict) -> None:
	doc = out.get("document") or {}
	frappe.db.set_value(
		LOG,
		command_id,
		{
			"status": out["status"].title(),
			"result": json.dumps(out, sort_keys=True),
			"document_type": doc.get("document_type"),
			"document_name": doc.get("document_name"),
			"error_code": (out.get("error") or {}).get("code"),
			"completed_at": frappe.utils.now_datetime(),
		},
	)
	frappe.db.commit()
