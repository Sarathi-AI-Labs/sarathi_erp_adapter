# SPDX-License-Identifier: GPL-3.0-only
"""Suspending a client (story P9-08).

Nobody at a suspended client gets in, by browser or from another program, and everybody sees a short notice. Scheduled jobs stop and Core
gets no new work. Data stays, and backups and updates go on. Resuming brings back what was there before.

The mark is one site setting, apart from Frappe's maintenance mode, so opening the site after an update or a restore does not resume it.
Sarathi's helper on the server calls suspend() and resume(); neither can be reached over the web.
"""

import json

import frappe
from frappe import _

MARK = "sarathi_suspended"
RUNNING, WAS_OFF = "scheduler-was-on", "scheduler-was-off"
OUR_LOGIN = "/login?sarathi"  # where Sarathi's team signs in as Administrator while the client is suspended


def _mark():
	"""Read from the file each time: the settings that a web request has can be a minute old."""
	return frappe.get_file_json(frappe.get_site_path("site_config.json")).get(MARK)


def active() -> bool:
	return bool(_mark())


def _put(key: str, value) -> None:
	from frappe.installer import update_site_config

	update_site_config(key, "None" if value is None else value)
	if value is None:
		frappe.local.conf.pop(key, None)


def suspend() -> dict:
	"""Safe to run again after it was cut off: the mark, which remembers how the scheduler was, is written first and only once."""
	changed = not active()
	if changed:
		_put(MARK, WAS_OFF if frappe.conf.get("disable_scheduler") else RUNNING)
	_put("disable_scheduler", 1)
	return {"changed": changed}


def resume() -> dict:
	mark = _mark()
	if not mark:
		return {"changed": False}
	if mark != WAS_OFF:
		_put("disable_scheduler", None)
	_put(MARK, None)
	return {"changed": True}


def refuse() -> None:
	"""before_request hook. The session, and a login, are settled before this runs; an API key is not, so it counts as nobody."""
	if not active() or frappe.session.user == "Administrator":
		return
	request = frappe.local.request
	if request.path == "/api/method/ping":  # the server's own check that the site is up
		return
	if request.method in ("GET", "HEAD") and not frappe.form_dict.cmd and request.full_path == OUR_LOGIN:
		return
	raise _notice(request.path.startswith("/api/") or bool(frappe.form_dict.cmd) or frappe.local.is_ajax)


def _notice(for_a_program: bool):
	from werkzeug.exceptions import HTTPException
	from werkzeug.wrappers import Response

	title = _("This account is paused")
	text = _("Nobody can sign in at the moment. Your data is safe. Please contact Sarathi.")
	if for_a_program:
		message = json.dumps({"title": title, "message": f"{title}. {text}", "indicator": "orange"})
		body = json.dumps({"exc_type": "AccountPaused", "_server_messages": json.dumps([message])})
		response = Response(body, status=403, content_type="application/json")
	else:
		body = PAGE.format(title=frappe.utils.escape_html(title), text=frappe.utils.escape_html(text))
		response = Response(body, status=403, content_type="text/html; charset=utf-8")
	response.headers["Cache-Control"] = "no-store"
	return HTTPException(response=response)


PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>{title}</title>
<style>
body {{ margin: 0; min-height: 100vh; display: grid; place-items: center; background: #fff; color: #0B2231; font: 16px/1.5 system-ui, sans-serif }}
main {{ max-width: 26rem; margin: 1.5rem; padding: 2rem; border: 1px solid #d9e0e4; border-top: 4px solid #F87103; border-radius: 8px }}
h1 {{ margin: 0 0 .5rem; font-size: 1.375rem }}
p {{ margin: 0 }}
</style></head><body><main><h1>{title}</h1><p>{text}</p></main></body></html>
"""
