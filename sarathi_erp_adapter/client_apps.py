# SPDX-License-Identifier: GPL-3.0-only
"""The apps page of a client on a server that hosts several (story P9-07; the server sets `sarathi_hosted` in the site's config).

There, Sarathi changes the apps and installs the updates, for everybody at once or with the other clients in mind. So My Modules and
Updates are closed, and this page takes their place: the Sarathi Account Owner sees the apps they have and, locked, the ones they could
ask for. Everybody else sees the apps they may use, and never hears of the others.

A request is only a record. The helper on the server collects it with `asked()` and brings Sarathi's answer with `answered()`.
"""

import time
from datetime import UTC, datetime
from pathlib import Path

import frappe
from frappe import _
from frappe.apps import get_apps
from frappe.utils import add_to_date, cint, convert_utc_to_system_timezone, now_datetime

from sarathi_erp_adapter import hr_only, modules_state, my_modules
from sarathi_erp_adapter.my_modules import ASKED, DECLINED, DOCTYPE, DONE, ROLE

PAGE = "/desk/sarathi-apps"


def _is_owner() -> bool:
	return ROLE in frappe.get_roles()


def _only_here() -> None:
	if not modules_state.hosted():
		frappe.throw(
			_("This page is only for clients on a server of Sarathi. Use My Modules."), frappe.PermissionError
		)


def _tiles() -> dict[str, str]:
	"""App -> its address, for the apps that this person may use: what Frappe's own home screen offers."""
	tiles = {tile["name"]: tile["route"] for tile in get_apps()}
	if "Raven User" not in frappe.get_roles():
		tiles.pop("raven", None)  # Team Chat goes on offering itself to somebody it no longer lets in
	return tiles


def _requests() -> list:
	return frappe.get_all(
		DOCTYPE, {"status": ASKED}, ["name", "module", "requested_by", "creation"], order_by="creation"
	)


@frappe.whitelist(methods=["GET"])
def overview() -> list[dict]:
	_only_here()
	owner, tiles, states = _is_owner(), _tiles(), modules_state.states()
	apps = []
	if "erpnext" in tiles and not hr_only.active():
		apps.append(
			{"key": "erpnext", "label": _("ERPNext with GST"), "state": "open", "route": tiles["erpnext"]}
		)
	asked = {r.module for r in _requests()} if owner else set()
	for key, module in modules_state.MODULES.items():
		if states[key] == modules_state.ON:
			if owner or module.app in tiles:
				apps.append(
					{
						"key": key,
						"label": _(module.label),
						"state": "open",
						"route": tiles.get(module.app, ""),
					}
				)
		elif owner:
			state = "asked" if key in asked else "locked"
			apps.append({"key": key, "label": _(module.label), "state": state, "route": ""})
	return sorted(apps, key=lambda a: a["state"] != "open")


@frappe.whitelist(methods=["POST"])
def ask(key: str) -> dict:
	_only_here()
	if not _is_owner():
		frappe.throw(_("Only a Sarathi Account Owner may ask for an app."), frappe.PermissionError)
	if key not in modules_state.MODULES:
		frappe.throw(_("There is no such app."))
	if modules_state.states()[key] == modules_state.ON:
		frappe.throw(_("{0} is open already.").format(_(modules_state.MODULES[key].label)))
	frappe.db.get_value("DocType", DOCTYPE, "name", for_update=True)  # two clicks at once: one request
	name = frappe.db.get_value(DOCTYPE, {"module": key, "status": ASKED})
	if not name:
		doc = {
			"doctype": DOCTYPE,
			"module": key,
			"action": "Add",
			"status": ASKED,
			"run_at": now_datetime(),
			"requested_by": frappe.session.user,
		}
		name = frappe.get_doc(doc).insert(ignore_permissions=True).name
	return {"name": name, "state": "asked"}


# For the server's helper (bench execute; not reachable over the web)
# --------------------------------------------------------------------


def asked() -> list[dict]:
	"""The requests that wait for Sarathi. One whose app is there by now closes itself."""
	my_modules.close_added()
	return [
		{
			"name": r.name,
			"key": r.module,
			"label": modules_state.MODULES[r.module].label,
			"by": r.requested_by,
			"at": str(r.creation),
		}
		for r in _requests()
	]


def facts() -> dict:
	"""All that the admin screen shows of this client, in one call, because starting one takes the server seconds."""
	folder = Path(frappe.get_site_path())
	dumps = [f.stat().st_mtime for f in folder.glob("private/backups/*-database.sql.gz")]
	newest = convert_utc_to_system_timezone(datetime.fromtimestamp(max(dumps), UTC)) if dumps else None
	database = frappe.db.sql(
		"select sum(data_length + index_length) from information_schema.tables where table_schema = database()"
	)
	files = sum(f.stat().st_size for f in folder.rglob("*") if f.is_file() and not f.is_symlink())
	states = modules_state.states()
	return {
		"requests": asked(),
		"apps": [key for key, state in states.items() if state == modules_state.ON],
		"last_backup": newest and newest.strftime("%Y-%m-%d %H:%M:%S"),
		"backup_hours": int((time.time() - max(dumps)) // 3600) if dumps else None,
		"disk_used": files + int(database[0][0] or 0),
	}


def owner_link(email: str = "") -> dict:
	"""A link for the account owner to set a password: it works once and for 24 hours. `email`: who it must be; empty: the first owner.
	The key itself is stored nowhere, only its hash."""
	having = frappe.get_all("Has Role", {"role": ROLE, "parenttype": "User"}, pluck="parent")
	who = {"name": ("in", [u for u in having if u != "Administrator"] or [""]), "enabled": 1}
	owners = frappe.get_all("User", who, ["name", "email", "full_name"], order_by="creation")
	owner = next((o for o in owners if not email or o.email.lower() == email.lower()), None)
	if not owner:
		return {}
	user = frappe.get_doc("User", owner.name)
	link = user._reset_password()
	field, day = "reset_password_link_expiry_duration", 24 * 3600
	lasts = cint(frappe.db.get_single_value("System Settings", field))
	if not lasts:  # on this site no such link ever ends
		frappe.db.set_single_value("System Settings", field, day)
		frappe.clear_document_cache("System Settings", "System Settings")
	else:  # this one link ends after a day; the ones people ask for themselves keep the site's time
		user.db_set("last_reset_password_key_generated_on", add_to_date(now_datetime(), seconds=day - lasts))
	return {"link": link, "email": owner.email, "name": owner.full_name}


def answered(name: str, ok: bool, message: str = "") -> None:
	"""Sarathi's answer. The app itself is added by the server, before this is called."""
	doc = frappe.get_doc(DOCTYPE, name, for_update=True)
	if doc.status != ASKED:
		return
	message = str(message or "")[:500]
	doc.db_set({"status": DONE if ok else DECLINED, "message": message})
	label = _(modules_state.MODULES[doc.module].label)
	my_modules.tell(
		doc, _("{0} is on").format(label) if ok else _("Sarathi has not added {0}").format(label), message
	)


# The desk
# --------


def boot_session(bootinfo) -> None:
	"""After modules_state.hide_from_boot, which names the apps that were switched off: that is for the owner only."""
	hosted = modules_state.hosted()
	if hosted:
		bootinfo["sarathi_hosted"] = 1
		if not _is_owner():
			bootinfo["sarathi_switched_off"] = {}
	_leave_out(bootinfo, SELF_SERVICE if hosted else {"sarathi-apps"})


# My Modules and Updates, and the records behind them
SELF_SERVICE = {
	"my-modules",
	"sarathi-updates",
	"Sarathi Update",
	"Sarathi Blocked Day",
	"Sarathi Module Request",
}


def _leave_out(bootinfo, names: set[str]) -> None:
	"""Pages and lists that do nothing on this kind of server, out of the desk's search and side menus."""
	if pages := bootinfo.get("page_info"):
		bootinfo["page_info"] = {k: v for k, v in pages.items() if k not in names}
	if pages := bootinfo.get("allowed_pages"):
		bootinfo["allowed_pages"] = [p for p in pages if p not in names]
	if (shells := bootinfo.get("canonical_shell")) and shells.get("Page"):
		shells["Page"] = {k: v for k, v in shells["Page"].items() if k not in names}
	for sidebar in (bootinfo.get("module_sidebars") or {}).values():
		sidebar["items"] = [i for i in sidebar.get("items") or [] if i.get("link_to") not in names]
