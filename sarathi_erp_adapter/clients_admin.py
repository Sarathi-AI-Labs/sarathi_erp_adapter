# SPDX-License-Identifier: GPL-3.0-only
"""The admin site of a server with several clients (story P9-10): what Sarathi's team asks for, with who and when.

It exists only on the site whose config has `sarathi_admin_site`; everywhere else every call here is refused. As in My Modules, this site
only records what is asked. A helper on the server asks `due()`, runs one action of a fixed list and reports with `started()` and
`finished()`; with `collect()` it brings what a client's own site asks for, as plain text. Nothing here can run a command on the server or
read a client's data.

Two-step login is required. Its first code is sent by email, so switching it on before email works would lock everybody out. It is therefore
switched on, and everybody signed out, as soon as the site can send email, and until then nobody can ask for anything here.
"""

import re
from contextlib import contextmanager

import frappe
from frappe import _
from frappe.model.rename_doc import rename_doc
from frappe.utils import add_to_date, cint, get_datetime, now_datetime, validate_email_address

from sarathi_erp_adapter import modules_state, plans

ROLE = "Sarathi Operator"
CLIENT, ACTION = "Sarathi Client", "Sarathi Client Action"
ACTIONS = ("create", "app-on", "app-off", "suspend", "resume", "welcome")

# of an action
REQUESTED, WAITING, RUNNING, DONE, FAILED = "Requested", "Waiting", "Running", "Done", "Failed"
CANCELLED, DECLINED, WITHDRAWN = "Cancelled", "Declined", "Withdrawn"
OPEN = (WAITING, RUNNING)
# of a client; besides Waiting, Failed and Cancelled
CREATING, ACTIVE, SUSPENDED = "Creating", "Active", "Suspended"
AFTER = {"create": ACTIVE, "suspend": SUSPENDED, "resume": ACTIVE}

MOST_REQUESTS = 20  # of one client at a time
LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
ADDRESS = re.compile(rf"(?:{LABEL}\.)+[a-z]{{2,63}}")
TRADEMARKS = ("frappe", "erpnext")


# Who may do this
# ---------------


def is_admin_site() -> bool:
	return bool(cint(frappe.conf.get("sarathi_admin_site")))


def _admin_site_only() -> None:
	if not is_admin_site():
		frappe.throw(_("This site does not manage clients."), frappe.PermissionError)


def _operator_only() -> None:
	_admin_site_only()
	# by name, not frappe.get_roles(): that gives Administrator every role, and the history must say which person asked
	if not frappe.db.exists("Has Role", {"parenttype": "User", "parent": frappe.session.user, "role": ROLE}):
		frappe.throw(_("Only a Sarathi Operator may manage clients."), frappe.PermissionError)
	if not two_step_is_on():
		missing = (
			_("It switches itself on when the email address of the user Administrator is a real person's.")
			if mail_is_ready()
			else _("It switches itself on when this site has an email account for sending.")
		)
		frappe.throw(_("Two-step login is not on yet.") + " " + missing, frappe.PermissionError)


@contextmanager
def _writing():
	before, frappe.flags.sarathi_clients = frappe.flags.sarathi_clients, True
	try:
		yield
	finally:
		frappe.flags.sarathi_clients = before


def refuse_by_hand() -> None:
	"""For both record types: nobody adds, changes, renames or deletes one by hand, Administrator neither."""
	if not frappe.flags.sarathi_clients:
		frappe.throw(
			_("These records are the history of this server. Nobody can change them by hand."),
			frappe.PermissionError,
		)


# What the screen calls
# ---------------------


@frappe.whitelist(methods=["GET"])
def overview() -> dict:
	_operator_only()
	clients = frappe.get_all(
		CLIENT,
		{"status": ("!=", CANCELLED)},
		[
			"name",
			"customer",
			"owner_name",
			"owner_email",
			"abbr",
			"plan",
			"apps",
			"status",
			"last_backup",
			"disk_used_mb",
			"seen_at",
		],
		order_by="customer, name",
	)
	fields = [
		"name",
		"client",
		"action",
		"app",
		"status",
		"run_at",
		"asked_by",
		"decided_by",
		"message",
		"seconds",
		"creation",
	]
	still_open = {r.client: r for r in frappe.get_all(ACTION, {"status": ("in", OPEN)}, fields)}
	for r in still_open.values():
		r.later = (
			r.status == "Waiting" and get_datetime(r.run_at) > now_datetime()
		)  # the browser's clock may differ
	for c in clients:
		c.apps = _split(c.apps)
		c.open = still_open.get(c.name)
	from sarathi_erp_adapter import clients_mail

	return {
		"warnings": clients_mail.warnings(),
		"clients": clients,
		"requests": frappe.get_all(ACTION, {"status": REQUESTED}, fields, order_by="creation"),
		"history": frappe.get_all(
			ACTION, {"status": ("not in", (*OPEN, REQUESTED))}, fields, order_by="creation desc", limit=50
		),
		"plans": {key: plan.label for key, plan in plans.PLANS.items()},
		"plan_apps": {key: list(plan.addons) for key, plan in plans.PLANS.items()},
		"apps": {key: m.label for key, m in modules_state.MODULES.items()},
	}


@frappe.whitelist(methods=["POST"])
def create(
	address: str,
	customer: str,
	owner_name: str,
	owner_email: str,
	plan: str,
	apps: list | str | None = None,
	abbr: str = "",
) -> dict:
	"""A new client, or one whose creation failed, with the same or better words. The server's own checks (the address points here, is not
	used, there is room) come when the helper begins, and their reason is then the action's message."""
	_operator_only()
	apps = _apps(apps)
	words = {
		"customer": customer,
		"abbr": abbr,
		"owner_name": owner_name,
		"owner_email": owner_email,
		"plan": plan,
	}
	for problem in _problems(address, words):
		frappe.throw(problem)
	apps = _with_needed([*apps, *plans.PLANS[plan].addons])
	_lock()
	now = frappe.db.get_value(CLIENT, address, "status")
	if address == frappe.local.site or (now and now not in (FAILED, CANCELLED)):
		frappe.throw(_("The address {0} is used already.").format(address))
	with _writing():
		doc = frappe.get_doc(CLIENT, address) if now else frappe.new_doc(CLIENT, address=address)
		doc.update({**words, "apps": ",".join(apps), "status": WAITING})
		doc.save(ignore_permissions=True)
	return _record(address, "create")


@frappe.whitelist(methods=["POST"])
def ask(client: str, action: str, app: str | None = None, run_at: str | None = None) -> dict:
	_operator_only()
	_lock()
	_check(client, action, app)
	return _record(client, action, app, _when(run_at))


@frappe.whitelist(methods=["POST"])
def approve(name: str, run_at: str | None = None) -> dict:
	"""A client's request becomes an action for the helper."""
	_operator_only()
	_lock()
	row = _requested(name)
	_check(row.client, row.action, row.app)
	return _decide(name, WAITING, run_at=_when(run_at))


@frappe.whitelist(methods=["POST"])
def decline(name: str) -> dict:
	_operator_only()
	_lock()
	_requested(name)
	return _decide(name, DECLINED)


@frappe.whitelist(methods=["POST"])
def cancel(name: str) -> dict:
	_operator_only()
	_lock()
	row = frappe.db.get_value(ACTION, str(name), ["status", "action", "client"], as_dict=True)
	if not row or row.status != WAITING:
		frappe.throw(_("Only an action that has not started can be cancelled."))
	if row.action == "create":
		begun = frappe.db.exists(ACTION, {"client": row.client, "action": "create", "status": FAILED})
		frappe.db.set_value(CLIENT, row.client, "status", FAILED if begun else CANCELLED)
	return _decide(name, CANCELLED)


# Checks and small parts
# ----------------------


def _lock() -> None:
	"""Two people at once: the second waits, then sees what the first has asked."""
	frappe.db.get_value("DocType", ACTION, "name", for_update=True)


def _split(apps: str | None) -> list[str]:
	return [a for a in (apps or "").split(",") if a]


def _with_needed(apps) -> list[str]:
	return [k for k, m in modules_state.MODULES.items() if k in apps or set(m.needed_by) & set(apps)]


def _apps(apps) -> list[str]:
	apps = frappe.parse_json(apps) if isinstance(apps, str) and apps.startswith("[") else apps or []
	if not isinstance(apps, list) or any(
		not isinstance(a, str) or a not in modules_state.MODULES for a in apps
	):
		frappe.throw(_("Choose apps from the list."))
	return _with_needed(apps)


def _plain(text, longest: int) -> bool:
	"""As on the server: ordinary characters, with the invisible joiners of Indian scripts, and never < or >."""
	if not isinstance(text, str) or not text.strip() or len(text) > longest or set(text) & set("<>"):
		return False
	return text.replace("\u200c", "").replace("\u200d", "").isprintable()


def _problems(address, words: dict) -> list[str]:
	out = []
	if not isinstance(address, str) or len(address) > 140 or not ADDRESS.fullmatch(address):
		out.append(_("The address must look like name.example.com, in lower case."))
	elif any(mark in address for mark in TRADEMARKS):
		out.append(_("The address uses a trademark (frappe, erpnext), which needs written permission."))
	if not _plain(words["customer"], 140):
		out.append(_("The client's name must be 1 to 140 ordinary characters, without < or >."))
	if words["abbr"] and (not _plain(words["abbr"], 5) or " " in words["abbr"]):
		out.append(_("The short name must be 1 to 5 characters without spaces, for example ABT."))
	if not _plain(words["owner_name"], 140):
		out.append(_("The name of the client's account owner is needed."))
	email = words["owner_email"]
	if not _plain(email, 140) or "," in email or validate_email_address(email) != email:
		out.append(_("The account owner's email address is not valid."))
	if words["plan"] not in plans.PLANS:
		out.append(_("Choose a plan from the list."))
	return out


def _check(client: str, action: str, app: str | None) -> None:
	doc = frappe.db.get_value(CLIENT, str(client), ["status", "apps", "plan"], as_dict=True)
	if not doc:
		frappe.throw(_("There is no such client."))
	if action not in ACTIONS or action == "create":
		frappe.throw(_("There is no such action."))
	if frappe.db.exists(ACTION, {"client": client, "status": ("in", OPEN)}):
		frappe.throw(_("Another action for this client is not finished yet. Wait for it or cancel it."))
	if doc.status != (SUSPENDED if action == "resume" else ACTIVE):
		frappe.throw(_("This cannot be done while the client is {0}.").format(_(doc.status)))
	if action not in ("app-on", "app-off"):
		if app:
			frappe.throw(_("This action is not about an app."))
		return
	if app not in modules_state.MODULES:
		frappe.throw(_("Choose an app from the list."))
	has, module = _split(doc.apps), modules_state.MODULES[app]
	if (app in has) == (action == "app-on"):
		frappe.throw((_("{0} is on already.") if app in has else _("{0} is not on.")).format(module.label))
	plan = plans.PLANS.get(doc.plan)
	if action == "app-off" and plan and app in plan.addons:
		frappe.throw(_("{0} is part of the plan {1}.").format(module.label, plan.label))
	if action == "app-off" and (
		needing := [modules_state.MODULES[k].label for k in module.needed_by if k in has]
	):
		frappe.throw(_("{0} needs {1}. Switch {0} off first.").format(", ".join(needing), module.label))


def _when(run_at: str | None):
	when = get_datetime(run_at) if run_at else now_datetime()
	if when < add_to_date(now_datetime(), minutes=-1):
		frappe.throw(_("Choose a time in the future."))
	return when


def _record(client: str, action: str, app: str | None = None, when=None, **values) -> dict:
	row = {"client": client, "action": action, "app": app or "", "run_at": when or now_datetime()}
	with _writing():
		doc = frappe.get_doc(
			{"doctype": ACTION, "status": WAITING, "asked_by": frappe.session.user, **row, **values}
		).insert(ignore_permissions=True)
	return {"name": doc.name, "status": doc.status}


def _requested(name: str):
	row = frappe.db.get_value(ACTION, str(name), ["status", "client", "action", "app"], as_dict=True)
	if not row or row.status != REQUESTED:
		frappe.throw(_("This request is answered already."))
	return row


def _decide(name: str, status: str, **values) -> dict:
	frappe.db.set_value(ACTION, name, {"status": status, "decided_by": frappe.session.user, **values})
	return {"name": name, "status": status}


# For the server's helper (bench execute; not reachable over the web)
# -------------------------------------------------------------------


def due() -> dict | None:
	"""The one action to run now: a cut-off one first, then the oldest whose time has come."""
	_admin_site_only()
	fields = ["name", "client", "action", "app", "status"]
	row = frappe.get_all(ACTION, {"status": RUNNING}, fields, order_by="creation", limit=1) or frappe.get_all(
		ACTION,
		{"status": WAITING, "run_at": ("<=", now_datetime())},
		fields,
		order_by="run_at, creation",
		limit=1,
	)
	if not row:
		return None
	out = dict(row[0])
	if out["action"] == "create":
		c = frappe.get_doc(CLIENT, out["client"])
		company = {
			"name": c.customer,
			"abbr": c.abbr or "",
			"owner_name": c.owner_name,
			"owner_email": c.owner_email,
		}
		out |= {"customer": c.customer, "plan": c.plan, "addons": _split(c.apps), "company": company}
	if out["action"] == "welcome":
		out["owner_email"] = frappe.db.get_value(CLIENT, out["client"], "owner_email") or ""
	return out


def started(name: str) -> None:
	_admin_site_only()
	frappe.db.set_value(ACTION, name, "status", RUNNING)
	client, action = frappe.db.get_value(ACTION, name, ["client", "action"])
	if action == "create":
		frappe.db.set_value(CLIENT, client, "status", CREATING)


def finished(name: str, ok: bool, message: str = "", seconds: int = 0) -> None:
	_admin_site_only()
	row = frappe.db.get_value(ACTION, name, ["client", "action", "app"], as_dict=True)
	if not row:
		frappe.throw(_("There is no such action."))
	values = {"status": DONE if ok else FAILED, "message": str(message or "")[:500], "seconds": cint(seconds)}
	frappe.db.set_value(ACTION, name, values)
	if row.action in ("app-on", "app-off") and ok:
		apps = _split(frappe.db.get_value(CLIENT, row.client, "apps"))
		apps = _with_needed([*apps, row.app]) if row.action == "app-on" else [a for a in apps if a != row.app]
		frappe.db.set_value(CLIENT, row.client, "apps", ",".join(apps))
	elif row.action in AFTER and (ok or row.action == "create"):
		frappe.db.set_value(CLIENT, row.client, "status", AFTER[row.action] if ok else FAILED)


def collect(site: str, requests: list, facts: dict, before: list | None = None) -> dict:
	"""What one client's site asks for, and what the server knows of it. `requests`: [{name, app, asked_by}], every one that is open there.
	`facts`: status, apps, last_backup, disk_used (bytes), and customer and plan for a client that was not made from this screen.
	`before`: other names that the client has or had; its record follows it to a new address.
	Returns the requests that were declined here, so that the client's site can say so."""
	_admin_site_only()
	_lock()
	if not frappe.db.exists(CLIENT, site):
		if old := next((n for n in before or [] if frappe.db.exists(CLIENT, n)), None):
			with _writing():
				rename_doc(CLIENT, old, site, force=True, ignore_permissions=True, show_alert=False)
	if not frappe.db.exists(CLIENT, site):
		if not facts.get("customer") or not ADDRESS.fullmatch(site):
			frappe.throw(_("There is no such client."))
		with _writing():
			new = {
				"address": site,
				"customer": facts["customer"],
				"plan": facts.get("plan"),
				"status": ACTIVE,
			}
			frappe.get_doc({"doctype": CLIENT, **new}).insert(ignore_permissions=True)
	values = {"seen_at": now_datetime()}
	if facts.get("last_backup"):
		values["last_backup"] = get_datetime(facts["last_backup"])
	if facts.get("disk_used") is not None:
		values["disk_used_mb"] = int(facts["disk_used"]) // 1024**2
	if not frappe.db.exists(
		ACTION, {"client": site, "status": ("in", OPEN)}
	):  # else the action's own end decides
		if facts.get("status") in (ACTIVE, SUSPENDED):
			values["status"] = facts["status"]
		if isinstance(facts.get("apps"), list):
			values["apps"] = ",".join(k for k in modules_state.MODULES if k in facts["apps"])
	frappe.db.set_value(CLIENT, site, values)
	return {"declined": _take_requests(site, requests)}


def _take_requests(site: str, requests: list) -> list[str]:
	"""They come from a client's site, so they are taken as short text about a known app and nothing else."""
	has = _split(frappe.db.get_value(CLIENT, site, "apps"))
	known = {
		r.client_request: r
		for r in frappe.get_all(
			ACTION, {"client": site, "client_request": ("is", "set")}, ["name", "client_request", "status"]
		)
	}
	there = {}
	for r in requests[:MOST_REQUESTS] if isinstance(requests, list) else []:
		if isinstance(r, dict) and isinstance(r.get("name"), str) and 0 < len(r["name"]) <= 140:
			there[r["name"]] = r
	for ref, r in there.items():
		if (
			ref in known
			or not isinstance(r.get("app"), str)
			or r["app"] not in modules_state.MODULES
			or r["app"] in has
		):
			continue
		who = "".join(ch for ch in str(r.get("asked_by") or "") if ch.isprintable() and ch not in "<>")[:140]
		_record(site, "app-on", r["app"], status=REQUESTED, asked_by=who, client_request=ref)
	for ref, row in known.items():
		if row.status == REQUESTED and ref not in there:
			frappe.db.set_value(ACTION, row.name, "status", WITHDRAWN)
	return [ref for ref in there if ref in known and known[ref].status == DECLINED]


# Two-step login
# --------------

MUST_BE = {
	"enable_two_factor_auth": 1,
	"two_factor_method": "OTP App",
	"bypass_2fa_for_retricted_ip_users": 0,  # Frappe's own spelling
	"bypass_restrict_ip_check_if_2fa_enabled": 0,
	"login_with_email_link": 0,  # it signs a person in without the second step
}


def two_step_is_on() -> bool:
	"""Read from the database, not the cache: a change made a moment ago counts."""
	return bool(
		cint(frappe.db.get_single_value("System Settings", "enable_two_factor_auth", cache=False))
		and frappe.db.get_value("Role", "All", "two_factor_auth")
	)


def mail_is_ready() -> bool:
	return bool(
		frappe.db.exists("Email Account", {"enable_outgoing": 1, "default_outgoing": 1})
		or frappe.conf.get("mail_server")
	)


def administrator_gets_mail() -> bool:
	"""The first code goes to this address. A new site has Frappe's made-up one, and then nobody could sign in to add the team."""
	return frappe.db.get_value("User", "Administrator", "email") not in (None, "", "admin@example.com")


def apply(doc=None, method=None) -> None:
	"""On every migrate, and when an email account or the user Administrator is saved. Once on, it stays on."""
	if not is_admin_site():
		return
	was_on = two_step_is_on()
	if not was_on and not (mail_is_ready() and administrator_gets_mail()):
		return
	for field, value in MUST_BE.items():
		if frappe.db.get_single_value("System Settings", field, cache=False) != value:
			frappe.db.set_single_value("System Settings", field, value)
	if not frappe.db.get_value("Role", "All", "two_factor_auth"):
		frappe.db.set_value("Role", "All", "two_factor_auth", 1)
	frappe.clear_document_cache("System Settings", "System Settings")
	frappe.local.system_settings = None
	if not was_on:  # a session that began with a password alone must not go on
		frappe.db.after_commit.add(_end_all_sessions)


def _end_all_sessions() -> None:
	from frappe.sessions import delete_session

	sessions = frappe.qb.DocType("Sessions")  # a table without a DocType: frappe.get_all does not know it
	for sid_hash in (
		frappe.qb.from_(sessions).select(sessions.sid).where(sessions.user != "Guest").run(pluck=True)
	):
		delete_session(sid_hash=sid_hash, reason="Two-step login was switched on")


def keep_settings(doc, method=None) -> None:
	"""`validate` of System Settings: on the admin site nobody can switch it off."""
	if is_admin_site() and (two_step_is_on() or doc.enable_two_factor_auth):
		doc.update(MUST_BE)


def keep_role(doc, method=None) -> None:
	"""`validate` of Role: the role that everybody has carries the second step."""
	if doc.name == "All" and is_admin_site() and two_step_is_on():
		doc.two_factor_auth = 1
