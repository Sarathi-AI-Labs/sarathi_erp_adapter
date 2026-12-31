# SPDX-License-Identifier: GPL-3.0-only
"""Updates (story P8-07): the account owner reads what is new and chooses when it is installed.

As with My Modules, this site only keeps the choice. The helper on the server (sarathi-erp: scripts/helper.py) tells it which approved
version is offered, asks `due()` every minute, installs, and reports with `started()` and `finished()`. The site cannot install anything.

When it is installed at the latest: a feature version 6 months after it was offered, a security or tax fix after 7 days, in the quiet hour
the customer chose. Days the customer has blocked (GST filing, month end) move that on, by 7 days for a fix and 31 for a feature at most.
"""

import datetime as dt
import json

import frappe
from frappe import _
from frappe.utils import add_months, cint, format_date, format_datetime, get_datetime, getdate, now_datetime

from sarathi_erp_adapter import clients_admin, my_modules

ROLE, DOCTYPE, BLOCKED = my_modules.ROLE, "Sarathi Update", "Sarathi Blocked Day"
OFFERED, SCHEDULED, RUNNING, INSTALLED, FAILED, REPLACED = (
	"Offered",
	"Scheduled",
	"Running",
	"Installed",
	"Failed",
	"Replaced",
)
OPEN = (OFFERED, SCHEDULED)
SOON = "Soon"  # an answer for the helper only
FIX_DAYS, FEATURE_MONTHS = 7, 6
STRETCH = {True: 7, False: 31}  # days that blocked days can move the last day on: urgent, feature
LATE_HOURS = 3  # a server that was off longer than this waits for the next quiet hour
HOUR, VERSION = "sarathi_quiet_hour", "sarathi_installed_version"
DAY = dt.timedelta(days=1)


# The days
# --------


def _is_blocked(day: dt.date, blocked: list) -> bool:
	return any(first <= day <= last for first, last in blocked)


def _free_from(day: dt.date, blocked: list, most: int) -> dt.date:
	return next(
		(day + n * DAY for n in range(most + 1) if not _is_blocked(day + n * DAY, blocked)), day + most * DAY
	)


def _last_day(offered_on: dt.date, urgent: bool) -> dt.date:
	return offered_on + FIX_DAYS * DAY if urgent else getdate(add_months(offered_on, FEATURE_MONTHS))


def last_start(offered_on: dt.date, urgent: bool, hour: int, blocked: list) -> dt.datetime:
	day = _free_from(_last_day(offered_on, urgent), blocked, STRETCH[bool(urgent)])
	return dt.datetime.combine(day, dt.time(hour))


def remind_today(offered_on: dt.date, last_day: dt.date, urgent: bool, today: dt.date) -> bool:
	"""A fix: after 1, 4 and 6 days. A feature: monthly, and weekly in the last month."""
	if urgent:
		return (today - offered_on).days in (1, 4, 6)
	left = (last_day - today).days
	if left < 31:
		return left > 0 and left % 7 == 0
	return any(today == getdate(add_months(offered_on, n)) for n in range(1, FEATURE_MONTHS))


def _hour() -> int:
	saved = frappe.db.get_default(HOUR)
	return cint(saved) if saved not in (None, "") else 1


def _blocked() -> list:
	return [
		(r.first_day, r.last_day)
		for r in frappe.get_all(
			BLOCKED, {"last_day": (">=", now_datetime().date())}, ["first_day", "last_day"]
		)
	]


def _latest(doc) -> dt.datetime:
	"""The last start of an offer; its last day may be an earlier offer's."""
	day = _free_from(getdate(doc.last_day), _blocked(), STRETCH[bool(doc.urgent)])
	return dt.datetime.combine(day, dt.time(_hour()))


def _next_quiet(after: dt.datetime) -> dt.datetime:
	day = after.date() if after.hour < _hour() else after.date() + DAY
	return dt.datetime.combine(_free_from(day, _blocked(), 31), dt.time(_hour()))


# For the account owner
# ---------------------


def _allowed() -> None:
	my_modules.not_on_a_shared_server()
	if ROLE not in frappe.get_roles():
		frappe.throw(_("Only a Sarathi Account Owner may decide about updates."), frappe.PermissionError)


def _open(version: str | None = None):
	name = frappe.db.get_value(
		DOCTYPE, {"status": ("in", OPEN), **({"name": version} if version else {})}, "name", for_update=True
	)
	if name:
		return frappe.get_doc(DOCTYPE, name)
	if version:
		frappe.throw(_("This version can no longer be chosen. Open Updates again."))


@frappe.whitelist(methods=["GET"])
def overview() -> dict:
	_allowed()
	fields = ["version", "status", "urgent", "run_at", "last_day", "notes", "offline_minutes", "modified"]
	rows = frappe.get_all(DOCTYPE, {"status": ("!=", REPLACED)}, fields, order_by="creation desc", limit=6)
	for row in rows:
		row["notes"] = json.loads(row["notes"] or "[]")
	offer = next((r for r in rows if r["status"] in (*OPEN, RUNNING)), None)
	if offer and offer["status"] in OPEN:
		offer["latest"] = _latest(offer)
	return {
		"installed": frappe.db.get_default(VERSION),
		"offer": offer,
		"history": [r for r in rows if r["status"] in (INSTALLED, FAILED)],
		"quiet_hour": _hour(),
		"blocked": frappe.get_all(
			BLOCKED,
			{"last_day": (">=", now_datetime().date())},
			["name", "first_day", "last_day", "reason"],
			order_by="first_day",
		),
	}


@frappe.whitelist(methods=["POST"])
def choose(version: str, run_at: str | None = None) -> dict:
	"""Now, or at a time."""
	_allowed()
	doc, now = _open(str(version)), now_datetime()
	when = get_datetime(run_at) if run_at else now
	if when < now - dt.timedelta(minutes=1):
		frappe.throw(_("Choose a time in the future."))
	if _is_blocked(when.date(), _blocked()):
		frappe.throw(_("{0} is a day you have blocked for updates.").format(format_date(when.date())))
	if when > (latest := _latest(doc)):
		frappe.throw(_("The latest possible time is {0}.").format(format_datetime(latest)))
	doc.db_set({"status": SCHEDULED, "run_at": when, "chosen_by": frappe.session.user, "warned": 0})
	return {"run_at": str(when)}


@frappe.whitelist(methods=["POST"])
def later(version: str) -> dict:
	_allowed()
	doc = _open(str(version))
	doc.db_set({"status": OFFERED, "run_at": _latest(doc), "chosen_by": None, "warned": 0})
	return {"run_at": str(doc.run_at)}


@frappe.whitelist(methods=["POST"])
def block_days(first_day: str, last_day: str, reason: str = "") -> None:
	_allowed()
	first, last = getdate(first_day), getdate(last_day)
	if last < first:
		frappe.throw(_("The last day is before the first day."))
	frappe.get_doc(
		{"doctype": BLOCKED, "first_day": first, "last_day": last, "reason": str(reason)[:140]}
	).insert(ignore_permissions=True)
	_plan_again()


@frappe.whitelist(methods=["POST"])
def unblock_days(name: str) -> None:
	_allowed()
	frappe.delete_doc(BLOCKED, str(name), ignore_permissions=True, ignore_missing=True)
	_plan_again()


@frappe.whitelist(methods=["POST"])
def set_quiet_hour(hour: int) -> None:
	_allowed()
	if not 0 <= cint(hour) <= 23:
		frappe.throw(_("Choose an hour from 0 to 23."))
	frappe.db.set_default(HOUR, cint(hour))
	_plan_again()


def _plan_again() -> None:
	"""After the days or the hour changed: an offer nobody decided about, or a chosen time on a day that is blocked now."""
	doc = _open()
	if doc and doc.status == OFFERED:
		doc.db_set("run_at", _latest(doc))
	elif doc and _is_blocked(doc.run_at.date(), _blocked()):
		doc.db_set({"run_at": min(_next_quiet(doc.run_at), _latest(doc)), "warned": 0})


# For the server's helper (bench execute; not reachable over the web)
# --------------------------------------------------------------------


def offered(version: str, notes: list, urgent: bool, offline_minutes: int, installed: str) -> None:
	"""The newest approved version; called again and again. `notes` and `urgent` cover everything since the installed version."""
	if frappe.db.get_default(VERSION) != installed:
		frappe.db.set_default(VERSION, installed)
	known = frappe.db.get_value(DOCTYPE, version, ["status", "last_day"], as_dict=True)
	if known and known.status != REPLACED:
		return
	today = now_datetime().date()
	last = _last_day(today, urgent)
	if before := _open():
		last = min(last, getdate(before.last_day))  # a newer version does not give more time
		before.db_set("status", REPLACED)
	if known:  # it was withdrawn, or a newer one was, and it is approved again
		last = min(last, getdate(known.last_day))
		frappe.delete_doc(DOCTYPE, version, force=True, ignore_permissions=True)
	doc = frappe.get_doc(
		{
			"doctype": DOCTYPE,
			"version": version,
			"status": OFFERED,
			"urgent": int(bool(urgent)),
			"offered_on": today,
			"last_day": last,
			"notes": json.dumps(list(notes)),
			"offline_minutes": cint(offline_minutes),
		}
	)
	doc.run_at = _latest(doc)
	doc.insert(ignore_permissions=True)
	_tell(doc, _("Sarathi Business Cloud {0} is ready").format(version), _offer_text(doc))


def nothing_offered(installed: str) -> None:
	"""This version is the newest approved one, or the offered one was withdrawn."""
	if frappe.db.get_default(VERSION) != installed:
		frappe.db.set_default(VERSION, installed)
	if doc := _open():
		doc.db_set("status", REPLACED)


def due() -> dict | None:
	"""The update to run now; an interrupted one first. Also reminds the owners and warns the users."""
	if running := frappe.db.get_value(DOCTYPE, {"status": RUNNING}, "name"):
		return {"name": running, "status": RUNNING}
	doc, now = _open(), now_datetime()
	if not doc:
		return None
	today = now.date()
	if (
		doc.status == OFFERED
		and doc.reminded_on != today
		and remind_today(doc.offered_on, getdate(doc.last_day), bool(doc.urgent), today)
	):
		doc.db_set("reminded_on", today)
		_tell(doc, _("Reminder: Sarathi Business Cloud {0} is ready").format(doc.version), _offer_text(doc))
	if now < doc.run_at:
		if not doc.warned and now >= doc.run_at - dt.timedelta(minutes=my_modules.WARN_MINUTES):
			return _warn(doc, doc.run_at)
		return None
	if now > doc.run_at + dt.timedelta(hours=LATE_HOURS) or (
		doc.status == SCHEDULED and _is_blocked(today, _blocked())
	):
		doc.db_set({"run_at": _next_quiet(now), "warned": 0})
		return None
	if clients_admin.is_admin_site() and not doc.warned:  # "Now", with other people's clients on the server
		doc.db_set("run_at", now + dt.timedelta(minutes=my_modules.WARN_MINUTES))
		return _warn(doc, doc.run_at)
	return {"name": doc.name, "status": SCHEDULED}


def _warn(doc, run_at: dt.datetime) -> dict | None:
	"""The people of this site. On the admin site also an answer for the helper, which tells the people of every client."""
	my_modules.warn_people(run_at)
	doc.db_set("warned", 1)
	if clients_admin.is_admin_site():
		seconds = (run_at - now_datetime()).total_seconds()
		return {"name": doc.name, "status": SOON, "minutes": max(1, round(seconds / 60))}


def starts_soon(minutes: int) -> None:
	"""On a client's site: the server is about to be updated. In minutes, because the sites' time zones may differ."""
	my_modules.warn_people(now_datetime() + dt.timedelta(minutes=cint(minutes)))


def started(name: str) -> None:
	frappe.db.set_value(DOCTYPE, name, "status", RUNNING)


def finished(name: str, ok: bool, message: str = "", seconds: int = 0) -> None:
	"""Also right after a restore: the backup holds the update as Running."""
	doc = frappe.get_doc(DOCTYPE, name)
	doc.db_set(
		{"status": INSTALLED if ok else FAILED, "message": str(message)[-1000:], "seconds": cint(seconds)}
	)
	if ok:
		frappe.db.set_default(VERSION, name)
		_tell(doc, _("Sarathi Business Cloud {0} is installed").format(name), _("You can work again."))
	else:
		_tell(
			doc,
			_("Sarathi Business Cloud {0} could not be installed").format(name),
			_(
				"The version you had is open again and everything is as it was before. This version is not tried again by itself."
			),
		)


def _offer_text(doc) -> str:
	notes = "".join(f"<li>{frappe.utils.escape_html(n)}</li>" for n in json.loads(doc.notes))
	parts = [
		f"<ul>{notes}</ul>",
		_("About {0} minutes without Sarathi Business Cloud; a backup is made first.").format(
			doc.offline_minutes
		),
		_("It is a security or tax fix.") if doc.urgent else "",
		_("If you choose no time, it is installed on {0} at {1}.").format(
			format_date(doc.run_at.date(), "dd-mm-yyyy"), doc.run_at.strftime("%H:%M")
		),
		_("Choose the time under Updates in your user menu."),
	]
	return "<br>".join(p for p in parts if p)


def _owners() -> list[str]:
	having = frappe.get_all("Has Role", {"role": ROLE, "parenttype": "User"}, pluck="parent")
	return frappe.get_all("User", {"name": ("in", having or [""]), "enabled": 1}, pluck="name")


def _tell(doc, subject: str, text: str) -> None:
	owners = _owners()
	for owner in owners:
		frappe.get_doc(
			{
				"doctype": "Notification Log",
				"type": "Alert",
				"for_user": owner,
				"subject": subject,
				"document_type": DOCTYPE,
				"document_name": doc.name,
			}
		).insert(ignore_permissions=True)
	if owners:
		_mail(owners, subject, text)


def _mail(owners: list[str], subject: str, text: str) -> None:
	if frappe.db.exists("Email Account", {"enable_outgoing": 1, "default_outgoing": 1}):
		frappe.sendmail(recipients=owners, subject=subject, message=text)
