# SPDX-License-Identifier: GPL-3.0-only
"""The Frappe side of the adapter-Core trust (story P4-14, architecture sections 5.3 and 5.4).

* `issue_token`: permissions first. The token is for the session user, with only the capabilities their roles and User
  Permissions allow (`capabilities.derive`). There is no user argument: nobody can ask for a token for someone else.
* `system_token`: for server code that posts events (`events:write` only, user `sarathi-adapter`); never reachable from a request.
* `fetch_records`: record-level data for Core, as the user. Core sends a Core-to-adapter token; it is verified (signature, audience,
  tenant, lifetime, replay) and the verified `user` claim becomes the session user for this one request, so `frappe.get_list` applies
  roles, User Permissions, company and territory rules. A user name that Core merely supplied in a body is never used.
* Keys live in the single DocType `Sarathi Core Settings`: the private key is a Password field (encrypted by Frappe). Install them
  with `bench --site S execute sarathi_erp_adapter.core_auth.set_keys --kwargs '{"adapter_key_id": ..., ...}'`.
* Replay: each `jti` is inserted into `Sarathi Token Seen` (unique) and committed at once; a duplicate is a replay. If the table cannot
  be written the call is refused (fail closed).
"""

import json
import time
from datetime import datetime

import frappe
from frappe import _
from frappe.utils import add_to_date, now_datetime

from sarathi_erp_adapter import ai_filter, capabilities, core_tokens

FETCHABLE = ("Sales Invoice", "Purchase Invoice", "Stock Entry", "Work Order", "Item")
MAX_PAGE = 100
SETTINGS = "Sarathi Core Settings"


def _settings():
	return frappe.get_single(SETTINGS)


def connect_from_env():
	"""Install a tenant's Core connection from environment variables, so no key passes through a command line (used by the hub's
	new-tenant and move-tenant). Required: SARATHI_CORE_KEY_ID, SARATHI_CORE_PUBLIC_KEY. Optional: SARATHI_CORE_URL, and
	SARATHI_ADAPTER_KEY_ID with SARATHI_ADAPTER_PRIVATE_KEY (a moved site keeps its own adapter key). Prints nothing about values."""
	import os

	env = os.environ
	core_key_id, core_public_key = env.get("SARATHI_CORE_KEY_ID"), env.get("SARATHI_CORE_PUBLIC_KEY")
	if not core_key_id or not core_public_key:
		frappe.throw("SARATHI_CORE_KEY_ID and SARATHI_CORE_PUBLIC_KEY are required")
	core_tokens._raw(core_public_key, "public")
	doc = _settings()
	doc.core_key_id, doc.core_public_key = core_key_id, core_public_key
	if env.get("SARATHI_CORE_URL"):
		doc.core_url = env["SARATHI_CORE_URL"]
	if env.get("SARATHI_ADAPTER_PRIVATE_KEY"):
		core_tokens._raw(env["SARATHI_ADAPTER_PRIVATE_KEY"], "private")
		doc.adapter_private_key = env["SARATHI_ADAPTER_PRIVATE_KEY"]
		doc.adapter_key_id = env.get("SARATHI_ADAPTER_KEY_ID") or doc.adapter_key_id
	elif env.get("SARATHI_ADAPTER_KEY_ID"):
		doc.adapter_key_id = env["SARATHI_ADAPTER_KEY_ID"]
	doc.save(ignore_permissions=True)
	frappe.db.commit()


def set_keys(
	adapter_key_id: str,
	adapter_private_key: str,
	core_key_id: str,
	core_public_key: str,
	core_url: str | None = None,
):
	"""Install a tenant's keys (from its vault entry). Prints nothing about the key values."""
	core_tokens._raw(adapter_private_key, "private")
	core_tokens._raw(core_public_key, "public")
	doc = _settings()
	doc.adapter_key_id, doc.adapter_private_key = adapter_key_id, adapter_private_key
	doc.core_key_id, doc.core_public_key = core_key_id, core_public_key
	if core_url:
		doc.core_url = core_url
	doc.save(ignore_permissions=True)
	frappe.db.commit()


def _sign(user: str, caps) -> str:
	doc = _settings()
	private = doc.get_password("adapter_private_key", raise_exception=False)
	if not doc.adapter_key_id or not private:
		frappe.throw(_("Sarathi Core is not connected on this site (no keys)."), frappe.ValidationError)
	return core_tokens.sign(private, doc.adapter_key_id, frappe.local.site, user, caps)


def _restricted(user: str) -> bool:
	return bool(
		frappe.db.exists(
			"User Permission", {"user": user, "allow": ["in", list(capabilities.RESTRICTING_DOCTYPES)]}
		)
	)


@frappe.whitelist()
def issue_token() -> dict:
	user = frappe.session.user
	if user == "Guest":
		frappe.throw(_("Log in first."), frappe.PermissionError)
	caps = capabilities.derive(frappe.get_roles(user), _restricted(user))
	return {"token": _sign(user, caps), "expires_in": core_tokens.MAX_TOKEN_SECONDS, "capabilities": caps}


def system_token(capabilities_wanted=("events:write",)) -> str:
	"""A token for the fixed adapter user with only the named system capabilities (default: posting events)."""
	if not set(capabilities_wanted) <= set(capabilities.SYSTEM_CAPABILITIES):
		raise ValueError("not a system capability")
	return _sign(capabilities.SYSTEM_USER, list(capabilities_wanted))


def _seen(jti: str, exp: int) -> bool:
	"""True when this token id was used before. Records it (and commits) otherwise."""
	# the expiry is stored in the site's own clock (now_datetime), never the machine's: a time-zone mismatch made the clean-up
	# below delete a fresh row and let a replayed token through
	frappe.db.delete("Sarathi Token Seen", {"expires_at": ["<", add_to_date(now_datetime(), hours=-1)]})
	try:
		frappe.get_doc(
			{
				"doctype": "Sarathi Token Seen",
				"jti": jti,
				"expires_at": add_to_date(now_datetime(), seconds=max(int(exp - time.time()), 0)),
			}
		).insert(ignore_permissions=True)
	except frappe.DuplicateEntryError:
		return True
	frappe.db.commit()
	return False


def verified_claims(token: str) -> dict:
	"""The claims of a valid Core-to-adapter token; raises PermissionError otherwise (the reason code, never the token)."""
	doc = _settings()
	if not doc.core_key_id or not doc.core_public_key:
		raise frappe.PermissionError("no Core key on this site")
	try:
		claims = core_tokens.verify(token, {doc.core_key_id: doc.core_public_key}, _seen, frappe.local.site)
	except core_tokens.TokenError as exc:
		raise frappe.PermissionError(f"token rejected: {exc.code}") from None
	return claims


def verified_user(token: str, capability: str | None = None) -> str:
	"""The enabled user named by a valid Core-to-adapter token; with `capability`, the token must also carry it (least privilege: a
	token Core made for one purpose does not open another)."""
	claims = verified_claims(token)
	if capability and capability not in claims["capabilities"]:
		raise frappe.PermissionError("not allowed")
	user = claims["user"]
	if not frappe.db.exists("User", {"name": user, "enabled": 1}):
		raise frappe.PermissionError("unknown or disabled user")
	return user


def require_service(token: str, capability: str) -> None:
	"""For tenant-wide reads (snapshot, replay, totals): the token must carry `capability` and name Core's own service user
	`sarathi-core@<site>` (section 5.4). A person's token never opens these."""
	claims = verified_claims(token)
	if capability not in claims["capabilities"] or claims["user"] != f"sarathi-core@{frappe.local.site}":
		raise frappe.PermissionError("not allowed")


CORE_TOKEN_HEADER = "X-Sarathi-Core-Token"


def bearer() -> str:
	"""Core's token for this request. Core sends it in `X-Sarathi-Core-Token`: Frappe v16 itself answers 401 to any `Authorization:
	Bearer ...` it cannot match to an OAuth token or API key, before the method is reached, so a real Core can never use that header.
	`Authorization: Bearer` is still read here (in-process callers and tests), but it never arrives from the network."""
	token = (frappe.get_request_header(CORE_TOKEN_HEADER) or "").strip()
	if token:
		return token
	header = frappe.get_request_header("Authorization") or ""
	return header[7:].strip() if header[:7].lower() == "bearer " else ""


@frappe.whitelist(allow_guest=True, methods=["POST"])
def fetch_records(doctype: str, fields=None, filters=None, limit: int = 20):
	"""Records the verified user may see. Core's token in `X-Sarathi-Core-Token`; everything else is validated here."""
	user = verified_user(bearer(), "records:read")
	previous = frappe.session.user
	frappe.set_user(user)  # the identity the adapter verified, not a name from the request
	try:
		rows = list_records(doctype, fields, filters, limit)
	finally:
		frappe.set_user(previous)
	clean, _report = ai_filter.for_ai(
		json.loads(json.dumps(rows, default=str))
	)  # Core's answers are AI-bound: salary, bank, PAN... never leave
	return clean


def list_records(doctype, fields=None, filters=None, limit=20) -> list[dict]:
	"""`frappe.get_list` for the session user, with the request shape checked. Permissions are Frappe's own."""
	if doctype not in FETCHABLE:
		frappe.throw(_("{0} cannot be fetched.").format(doctype), frappe.PermissionError)
	fields = json.loads(fields) if isinstance(fields, str) else (fields or ["name"])
	filters = json.loads(filters) if isinstance(filters, str) else (filters or {})
	if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_PAGE:
		frappe.throw(_("limit must be 1 to {0}.").format(MAX_PAGE), frappe.ValidationError)
	meta = frappe.get_meta(doctype)
	allowed = {f.fieldname for f in meta.fields} | {"name", "creation", "modified", "docstatus"}
	bad = [f for f in list(fields) + list(filters if isinstance(filters, dict) else []) if f not in allowed]
	if not isinstance(fields, list) or not isinstance(filters, dict) or bad:
		frappe.throw(
			_("Unknown or malformed fields: {0}").format(", ".join(map(str, bad)) or "shape"),
			frappe.ValidationError,
		)
	return frappe.get_list(
		doctype, fields=fields, filters=filters, limit_page_length=limit, order_by="modified desc"
	)
