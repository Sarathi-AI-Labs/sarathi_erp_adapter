# SPDX-License-Identifier: GPL-3.0-only
"""One customer's own changes, from one reviewed file (story P10-06).

The file is data, never program code: extra fields, settings of existing fields, approval steps, print formats, notifications, cards,
charts and pages. Everything that is not on the list below is refused. The applied file is kept in the site, so a backup holds it, and
every migrate applies it again; if it no longer fits, the migrate fails and the update goes back.

`check(data)` lists what is wrong, `changes(data)` what would change, `apply(data)` does it. Nothing is applied unless all of it is
right. Adding a field cannot be rolled back by the database, so after a failure the previous file is applied again.
"""

import json
import re

import frappe
from frappe.utils import now_datetime
from jinja2 import TemplateSyntaxError, nodes

from sarathi_erp_adapter.dashboard_lock import product_change
from sarathi_erp_adapter.team_dashboards import MODULE, _put

DOCTYPE = "Sarathi Customer File"
FIELD_PREFIX = "cust_"
FIELD_TYPES = (
	"Data",
	"Small Text",
	"Text",
	"Int",
	"Float",
	"Currency",
	"Percent",
	"Date",
	"Datetime",
	"Time",
	"Check",
	"Select",
	"Link",
	"Section Break",
	"Column Break",
)
# Only record types of the business itself; people, access, settings, mail and code are in other modules.
BUSINESS_MODULES = (
	"Accounts",
	"Assets",
	"Buying",
	"CRM",
	"FCRM",
	"HR",
	"Maintenance",
	"Manufacturing",
	"Payroll",
	"Projects",
	"Quality Management",
	"Selling",
	"Setup",
	"Stock",
	"Subcontracting",
	"Support",
)
CLOSED = ("Authorization Rule", "Company", "Email Digest", "Party Type", "Transaction Deletion Record")
OPEN_ANYWAY = ("Contact", "Address")
# Figures and references that the law or the books depend on.
KEPT_FIELDS = re.compile(
	r"gst|tax|irn|ewaybill|hsn|^sarathi_|^naming_series$|^docstatus$|^amended_from$|^company$"
)
EVENTS = ("New", "Submit", "Cancel", "Value Change", "Days Before", "Days After")
REQUIRED, OPTIONAL = True, False
TEXT, FLAG, NUMBER, LIST = str, bool, int, list
SECTIONS: dict[str, dict[str, tuple]] = {
	"fields": {
		"doctype": (TEXT, REQUIRED),
		"name": (TEXT, REQUIRED),
		"label": (TEXT, REQUIRED),
		"type": (TEXT, REQUIRED),
		"options": (TEXT, OPTIONAL),
		"after": (TEXT, REQUIRED),
		"required": (FLAG, OPTIONAL),
		"in_list": (FLAG, OPTIONAL),
		"default": (TEXT, OPTIONAL),
		"help": (TEXT, OPTIONAL),
	},
	"settings": {
		"doctype": (TEXT, REQUIRED),
		"field": (TEXT, REQUIRED),
		"label": (TEXT, OPTIONAL),
		"required": (FLAG, OPTIONAL),
		"hidden": (FLAG, OPTIONAL),
	},
	"approvals": {
		"name": (TEXT, REQUIRED),
		"doctype": (TEXT, REQUIRED),
		"states": (LIST, REQUIRED),
		"steps": (LIST, REQUIRED),
	},
	"print_formats": {"name": (TEXT, REQUIRED), "doctype": (TEXT, REQUIRED), "html": (TEXT, REQUIRED)},
	"notifications": {
		"name": (TEXT, REQUIRED),
		"doctype": (TEXT, REQUIRED),
		"event": (TEXT, REQUIRED),
		"field": (TEXT, OPTIONAL),
		"days": (NUMBER, OPTIONAL),
		"roles": (LIST, REQUIRED),
		"subject": (TEXT, REQUIRED),
		"message": (TEXT, REQUIRED),
		"email": (FLAG, OPTIONAL),
	},
	"cards": {
		"name": (TEXT, REQUIRED),
		"doctype": (TEXT, REQUIRED),
		"filters": (LIST, OPTIONAL),
		"sum": (TEXT, OPTIONAL),
	},
	"charts": {
		"name": (TEXT, REQUIRED),
		"doctype": (TEXT, REQUIRED),
		"filters": (LIST, OPTIONAL),
		"sum": (TEXT, OPTIONAL),
		"group": (TEXT, OPTIONAL),
		"date": (TEXT, OPTIONAL),
		"every": (TEXT, OPTIONAL),
	},
	"pages": {
		"name": (TEXT, REQUIRED),
		"roles": (LIST, REQUIRED),
		"cards": (LIST, OPTIONAL),
		"charts": (LIST, OPTIONAL),
	},
}
STATE = {"name": (TEXT, REQUIRED), "role": (TEXT, REQUIRED), "submitted": (FLAG, OPTIONAL)}
STEP = {
	"from": (TEXT, REQUIRED),
	"action": (TEXT, REQUIRED),
	"to": (TEXT, REQUIRED),
	"role": (TEXT, REQUIRED),
	"own": (FLAG, OPTIONAL),  # may the person who made the record do this step? no, unless said
}


# Is the file right?
# ------------------


def _shape(row, keys: dict, where: str) -> list[str]:
	if not isinstance(row, dict):
		return [f"{where}: must be a set of names and values"]
	wrong = [f"{where}: {key!r} is not allowed" for key in row if key not in keys]
	for key, (kind, needed) in keys.items():
		if key not in row:
			if needed:
				wrong.append(f"{where}: {key!r} is missing")
		elif type(row[key]) is not kind or (needed and kind is not FLAG and not row[key]):
			wrong.append(f"{where}: {key!r} must be {kind.__name__} and not empty")
	return wrong


def _doctype_problem(name: str) -> str | None:
	row = frappe.db.get_value("DocType", name, ["module", "istable", "issingle"], as_dict=True)
	if not row:
		return f"there is no record type {name!r} on this site"
	business = (row.module in BUSINESS_MODULES and name not in CLOSED) or name in OPEN_ANYWAY
	if row.issingle or not business:
		return f"{name!r} belongs to the system and cannot be changed or shown"
	return None


def _has_field(doctype: str, name: str, data: dict) -> bool:
	added = {(f["doctype"], f["name"]) for f in data.get("fields", [])}
	return (
		(doctype, name) in added
		or bool(frappe.get_meta(doctype).has_field(name))
		or name in ("creation", "modified", "owner", "name", "docstatus")
	)


# What a print format or a message may be made of. Anything else in Jinja can reach program code.
PARTS = (
	nodes.Output, nodes.TemplateData, nodes.Const, nodes.Name, nodes.Getattr, nodes.Getitem, nodes.Slice, nodes.List, nodes.Tuple,
	nodes.If, nodes.For, nodes.Assign, nodes.CondExpr, nodes.Compare, nodes.Operand, nodes.And, nodes.Or, nodes.Not, nodes.Neg,
	nodes.Add, nodes.Sub, nodes.Mul, nodes.Div, nodes.Concat, nodes.Call, nodes.Keyword, nodes.Filter, nodes.Test,
)  # fmt: skip
FILTERS = ("abs", "capitalize", "default", "e", "escape", "first", "int", "float", "join", "last", "length", "list", "lower", "replace", "reverse", "round", "striptags", "title", "trim", "truncate", "upper")  # fmt: skip
TESTS = (
	"defined",
	"undefined",
	"none",
	"even",
	"odd",
	"divisibleby",
	"in",
	"eq",
	"ne",
	"gt",
	"lt",
	"ge",
	"le",
)
OUR_NAMES = ("doc", "_")


def _template_problem(text: str) -> str | None:
	"""Print formats and messages may fill in values of the record, and nothing else. The parsed text is walked, part by part."""
	if re.search(r"<\s*(script|iframe|object|embed|link|meta)\b|\bon\w+\s*=|javascript:", text, re.I):
		return "scripts are not allowed"
	refused = "{} is not allowed; only values of the record, conditions and loops are"
	try:
		tree = frappe.get_jenv().parse(text)
	except TemplateSyntaxError as exc:
		return f"the text cannot be read: {exc}"
	found = list(tree.find_all(nodes.Node))
	made = {node.name for node in found if isinstance(node, nodes.Name) and node.ctx == "store"}
	if made & set(OUR_NAMES):
		return refused.format("another value for 'doc' or '_'")
	for node in found:
		kind = type(node).__name__
		if not isinstance(node, PARTS):
			return refused.format(kind)
		if isinstance(node, nodes.Name) and node.name not in (*OUR_NAMES, "loop", *made):
			return refused.format(repr(node.name))
		if isinstance(node, nodes.Getattr) and node.attr.startswith("_"):
			return refused.format(repr(node.attr))
		if isinstance(node, nodes.Getitem) and "_" == str(getattr(node.arg, "value", ""))[:1]:
			return refused.format("a name that starts with _")
		if isinstance(node, nodes.Filter) and node.name not in FILTERS:
			return refused.format(repr(node.name))
		if isinstance(node, nodes.Test) and node.name not in TESTS:
			return refused.format(repr(node.name))
		if isinstance(node, nodes.Call):
			words = isinstance(node.node, nodes.Name) and node.node.name == "_"
			shown = isinstance(node.node, nodes.Getattr) and node.node.attr == "get_formatted"
			if not (words or shown) or node.dyn_args or node.dyn_kwargs:
				return refused.format("calling something")
	return None


def _filter_problem(filters, doctype: str, data: dict) -> str | None:
	for row in filters:
		if not (
			isinstance(row, list) and len(row) == 3 and isinstance(row[0], str) and isinstance(row[1], str)
		):
			return "a filter must be [field, comparison, value]"
		if not _has_field(doctype, row[0], data):
			return f"{doctype} has no field {row[0]!r}"
		if row[1] not in ("=", "!=", ">", "<", ">=", "<=", "in", "not in", "like", "Timespan", "is"):
			return f"the comparison {row[1]!r} is not allowed"
	return None


def _roles_problem(roles) -> str | None:
	for role in roles:
		if not isinstance(role, str) or not frappe.db.exists("Role", role):
			return f"there is no role {role!r}"
	return None


def _field(row, data):
	if not re.fullmatch(FIELD_PREFIX + r"[a-z][a-z0-9_]{1,40}", row["name"]):
		yield f"the name must start with {FIELD_PREFIX!r} and use small letters, digits and _"
	if row["type"] not in FIELD_TYPES:
		yield f"the type {row['type']!r} is not allowed"
	if row["type"] == "Link" and _doctype_problem(row.get("options", "")):
		yield _doctype_problem(row.get("options", ""))
	if row["type"] == "Select" and not row.get("options"):
		yield "a Select needs options"
	if not _has_field(row["doctype"], row["after"], data) or row["after"] == row["name"]:
		yield f"{row['doctype']} has no field {row['after']!r} to put it after"
	if row.get("required") and row["type"] in ("Check", "Section Break", "Column Break"):
		yield "this type cannot be required"
	old = frappe.db.get_value(
		"Custom Field",
		{"dt": row["doctype"], "fieldname": row["name"]},
		["fieldtype", "options"],
		as_dict=True,
	)
	if old and old.fieldtype != row["type"]:
		yield f"it exists as {old.fieldtype}; a field that holds data cannot change its type"


def _setting(row, data):
	if KEPT_FIELDS.search(row["field"]):
		yield f"{row['field']!r} belongs to the books, to tax or to Sarathi and cannot be changed"
		return
	if frappe.db.exists("Custom Field", {"dt": row["doctype"], "fieldname": row["field"]}):
		yield f"{row['field']!r} belongs to another app, for example for GST; change your own fields under 'fields'"
		return
	df = frappe.get_meta(row["doctype"]).get_field(row["field"])
	if not df or row["field"].startswith(FIELD_PREFIX):
		yield f"{row['doctype']} has no standard field {row['field']!r}"
		return
	if len(row) < 3:
		yield "says nothing to change"
	needed = frappe.db.get_value("DocField", {"parent": row["doctype"], "fieldname": row["field"]}, "reqd")
	if needed and (row.get("hidden") or row.get("required") is False):
		yield "the product needs this field; it cannot be hidden or left empty"
	if row.get("hidden") and row.get("required"):
		yield "a required field cannot be hidden"


def _approval(row, data):
	names, submitted = [], set()
	for n, state in enumerate(row["states"], 1):
		wrong = _shape(state, STATE, f"state {n}")
		yield from wrong
		if not wrong:
			names.append(state["name"])
			if state.get("submitted"):
				submitted.add(state["name"])
			if problem := _roles_problem([state["role"]]):
				yield problem
	for n, step in enumerate(row["steps"], 1):
		wrong = _shape(step, STEP, f"step {n}")
		yield from wrong
		if wrong:
			continue
		for end in ("from", "to"):
			if step[end] not in names:
				yield f"step {n}: there is no state {step[end]!r}"
		if step["from"] in submitted and step["to"] not in submitted:
			yield f"step {n}: a submitted record cannot go back to a draft"
		if problem := _roles_problem([step["role"]]):
			yield problem
	if len(set(names)) != len(names):
		yield "two states have the same name"
	if (
		any(s.get("submitted") for s in row["states"] if isinstance(s, dict))
		and not frappe.get_meta(row["doctype"]).is_submittable
	):
		yield f"{row['doctype']} cannot be submitted"
	other = frappe.db.get_value("Workflow", {"document_type": row["doctype"], "is_active": 1}, "name")
	if other and other not in _records(_stored())["Workflow"] and other != _named(data, row["name"]):
		yield f"{row['doctype']} already has the approval {other!r}, made on the site"


def _print_format(row, data):
	if problem := _template_problem(row["html"]):
		yield problem


def _notification(row, data):
	for text in (row["subject"], row["message"]):
		if problem := _template_problem(text):
			yield problem
	if row["event"] not in EVENTS:
		yield f"the event {row['event']!r} is not one of {', '.join(EVENTS)}"
	needs_field = row["event"] in ("Value Change", "Days Before", "Days After")
	if needs_field and not (row.get("field") and _has_field(row["doctype"], row["field"], data)):
		yield f"{row['event']} needs a field of {row['doctype']}"
	if row["event"].startswith("Days") and row.get("days", 0) < 1:
		yield "says no number of days"
	if problem := _roles_problem(row["roles"]):
		yield problem


def _figure(row, data):
	if problem := _filter_problem(row.get("filters", []), row["doctype"], data):
		yield problem
	for key in ("sum", "group", "date"):
		if row.get(key) and not _has_field(row["doctype"], row[key], data):
			yield f"{row['doctype']} has no field {row[key]!r}"


def _chart_row(row, data):
	yield from _figure(row, data)
	if bool(row.get("group")) == bool(row.get("date")):
		yield "needs either 'group' or 'date'"
	if row.get("date") and row.get("every") not in ("Daily", "Weekly", "Monthly", "Quarterly", "Yearly"):
		yield "'every' must be Daily, Weekly, Monthly, Quarterly or Yearly"


def _page_row(row, data):
	if problem := _roles_problem(row["roles"]):
		yield problem
	for kind in ("cards", "charts"):
		known = {r["name"] for r in data.get(kind, [])}
		for name in row.get(kind, []):
			if name not in known:
				yield f"there is no {name!r} in {kind}"
	if not (row.get("cards") or row.get("charts")):
		yield "is empty"


RULES = {
	"fields": _field,
	"settings": _setting,
	"approvals": _approval,
	"print_formats": _print_format,
	"notifications": _notification,
	"cards": _figure,
	"charts": _chart_row,
	"pages": _page_row,
}


def check(data) -> list[str]:
	"""Everything that is wrong with the file, in words; an empty list means that it can be applied."""
	if not isinstance(data, dict):
		return ["the file must be a set of names and values"]
	wrong = [f"{key!r} is not allowed" for key in data if key not in ("customer", *SECTIONS)]
	if not isinstance(data.get("customer"), str) or not re.fullmatch(
		r"[A-Za-z0-9][\w .&-]{1,39}", data["customer"]
	):
		wrong.append("'customer' must be a short name of letters and digits")
	elif data["customer"].lower().startswith("sarathi"):
		wrong.append("'customer' must not start with Sarathi: those names are the product's own")
	for section, keys in SECTIONS.items():
		rows = data.get(section, [])
		if not isinstance(rows, list):
			wrong.append(f"{section}: must be a list")
			continue
		for n, row in enumerate(rows, 1):
			wrong += _shape(row, keys, f"{section} {n}")
	if wrong:
		return wrong  # the rules below read the values, so the shape must be right first
	for section, rule in RULES.items():
		seen = set()
		for n, row in enumerate(data.get(section, []), 1):
			where = f"{section} {n} ({row.get('name') or row.get('field')})"
			key = (
				(row.get("doctype"), row.get("name") or row.get("field"))
				if section in ("fields", "settings")
				else row["name"]
			)
			if key in seen:
				wrong.append(f"{where}: is there twice")
			seen.add(key)
			if "doctype" in row and (problem := _doctype_problem(row["doctype"])):
				wrong.append(f"{where}: {problem}")
				continue
			wrong += [f"{where}: {problem}" for problem in rule(row, data)]
	return wrong


# What the file means as records
# ------------------------------


def _named(data: dict, name: str) -> str:
	return f"{data['customer']} {name}"


def _stored() -> dict:
	return json.loads(frappe.db.get_single_value(DOCTYPE, "content") or "{}")


def _custom_field(row) -> dict:
	return {
		"label": row["label"],
		"fieldtype": row["type"],
		"options": row.get("options"),
		"insert_after": row["after"],
		"reqd": int(row.get("required", False)),
		"in_list_view": int(row.get("in_list", False)),
		"default": row.get("default"),
		"description": row.get("help"),
		"hidden": 0,
	}


PROPERTIES = {"label": "Data", "reqd": "Check", "hidden": "Check"}


def _setters(row) -> dict[str, str]:
	"""property -> value"""
	found = {}
	if "label" in row:
		found["label"] = row["label"]
	if "required" in row:
		found["reqd"] = str(int(row["required"]))
	if "hidden" in row:
		found["hidden"] = str(int(row["hidden"]))
	return found


def _records(data: dict) -> dict[str, dict[str, dict]]:
	"""record type -> name -> values"""
	found = {
		d: {}
		for d in ("Workflow", "Print Format", "Notification", "Number Card", "Dashboard Chart", "Workspace")
	}
	for row in data.get("approvals", []):
		found["Workflow"][_named(data, row["name"])] = {
			"document_type": row["doctype"],
			"is_active": 1,
			"override_status": 0,
			"send_email_alert": 0,
			"workflow_state_field": "workflow_state",
			"states": [
				{
					"state": s["name"],
					"doc_status": str(int(s.get("submitted", False))),
					"allow_edit": s["role"],
				}
				for s in row["states"]
			],
			"transitions": [
				{
					"state": s["from"],
					"action": s["action"],
					"next_state": s["to"],
					"allowed": s["role"],
					"allow_self_approval": int(s.get("own", False)),
				}
				for s in row["steps"]
			],
		}
	for row in data.get("print_formats", []):
		found["Print Format"][_named(data, row["name"])] = {
			"doc_type": row["doctype"],
			"module": MODULE,
			"standard": "No",
			"custom_format": 1,
			"print_format_type": "Jinja",
			"html": row["html"],
			"disabled": 0,
		}
	for row in data.get("notifications", []):
		found["Notification"][_named(data, row["name"])] = {
			"document_type": row["doctype"],
			"event": row["event"],
			"channel": "Email" if row.get("email") else "System Notification",
			"value_changed": row.get("field") if row["event"] == "Value Change" else None,
			"date_changed": row.get("field") if row["event"].startswith("Days") else None,
			"days_in_advance": row.get("days", 0),
			"subject": row["subject"],
			"message": row["message"],
			"enabled": 1,
			"recipients": [{"receiver_by_role": role} for role in row["roles"]],
		}
	for row in data.get("cards", []):
		found["Number Card"][_named(data, row["name"])] = {
			"label": row["name"],
			"type": "Document Type",
			"document_type": row["doctype"],
			"function": "Sum" if row.get("sum") else "Count",
			"aggregate_function_based_on": row.get("sum"),
			"filters_json": json.dumps([[row["doctype"], *f] for f in row.get("filters", [])]),
			"is_public": 1,
			"module": MODULE,
		}
	for row in data.get("charts", []):
		values = {
			"document_type": row["doctype"],
			"filters_json": json.dumps([[row["doctype"], *f] for f in row.get("filters", [])]),
			"type": "Bar",
			"is_public": 1,
			"module": MODULE,
		}
		if row.get("group"):
			values |= {
				"chart_type": "Group By",
				"group_by_based_on": row["group"],
				"group_by_type": "Sum" if row.get("sum") else "Count",
				"aggregate_function_based_on": row.get("sum"),
				"number_of_groups": 10,
			}
		else:
			values |= {
				"chart_type": "Sum" if row.get("sum") else "Count",
				"timeseries": 1,
				"based_on": row["date"],
				"value_based_on": row.get("sum"),
				"timespan": "Last Year",
				"time_interval": row["every"],
			}
		found["Dashboard Chart"][_named(data, row["name"])] = values
	for row in data.get("pages", []):
		cards = [_named(data, name) for name in row.get("cards", [])]
		charts = [_named(data, name) for name in row.get("charts", [])]
		blocks = [("number_card", {"number_card_name": c, "col": 4}) for c in cards]
		blocks += [("chart", {"chart_name": c, "col": 6}) for c in charts]
		name = _named(data, row["name"])
		found["Workspace"][name] = {
			"title": name,
			"module": MODULE,
			"type": "Workspace",
			"public": 1,
			"is_hidden": 0,
			"content": json.dumps([{"id": f"c{n}", "type": k, "data": d} for n, (k, d) in enumerate(blocks)]),
			"number_cards": [{"number_card_name": c, "label": c} for c in cards],
			"charts": [{"chart_name": c, "label": c} for c in charts],
			"roles": [{"role": role} for role in row["roles"]],
		}
	return found


# Name field of each record type, and how one that left the file is put away. Nothing with data is ever deleted.
NAME_FIELD = {
	"Workflow": "workflow_name",
	"Print Format": "name",
	"Notification": "name",
	"Number Card": "name",
	"Dashboard Chart": "chart_name",
	"Workspace": "label",
}
PUT_AWAY = {
	"Workflow": ("is_active", 0),
	"Print Format": ("disabled", 1),
	"Notification": ("enabled", 0),
	"Number Card": ("is_public", 0),
	"Dashboard Chart": ("is_public", 0),
	"Workspace": ("is_hidden", 1),
}


def _lines(data: dict) -> dict[str, str]:
	"""Every single thing the file asks for: its name in words -> its values as text."""
	found = {
		f"field {r['doctype']}.{r['name']}": json.dumps(r, sort_keys=True) for r in data.get("fields", [])
	}
	found |= {
		f"setting {r['doctype']}.{r['field']}": json.dumps(r, sort_keys=True)
		for r in data.get("settings", [])
	}
	if data:
		for doctype, records in _records(data).items():
			found |= {f"{doctype} {name}": json.dumps(v, sort_keys=True) for name, v in records.items()}
	return found


def changes(data: dict) -> list[str]:
	"""What `apply` would change, in words, against the file applied last."""
	old, new = _lines(_stored()), _lines(data)
	return [
		*(f"add     {name}" for name in new if name not in old),
		*(f"change  {name}" for name in new if name in old and new[name] != old[name]),
		*(f"hide    {name}" for name in old if name not in new),
	]


# Applying it
# -----------


def _write(old: dict, new: dict) -> None:
	from frappe.custom.doctype.property_setter.property_setter import make_property_setter

	fields = {(r["doctype"], r["name"]): r for r in new.get("fields", [])}
	ever = {tuple(x) for x in json.loads(frappe.db.get_single_value(DOCTYPE, "fields_ever") or "[]")}
	# remembered before the first is made: a field cannot be rolled back, so a stop must not leave one that nobody knows
	frappe.db.set_single_value(DOCTYPE, "fields_ever", json.dumps(sorted(ever | set(fields))))
	for (doctype, name), row in fields.items():
		_custom(doctype, name, _custom_field(row))
	for doctype, name in ever - set(fields):
		if frappe.db.exists("Custom Field", {"dt": doctype, "fieldname": name}):
			_custom(doctype, name, {"hidden": 1, "reqd": 0, "in_list_view": 0})

	wanted = {
		(r["doctype"], r["field"], prop): value
		for r in new.get("settings", [])
		for prop, value in _setters(r).items()
	}
	kept = json.loads(frappe.db.get_single_value(DOCTYPE, "settings_before") or "{}")
	at = lambda key: {"doc_type": key[0], "field_name": key[1], "property": key[2]}  # noqa: E731
	for key in wanted:
		if "|".join(key) not in kept:
			# what was set by hand or by the product comes back when the setting leaves the file
			row = frappe.db.get_value("Property Setter", at(key), ["value", "is_system_generated"])
			kept["|".join(key)] = list(row) if row else None
	frappe.db.set_single_value(DOCTYPE, "settings_before", json.dumps(kept))
	for text in [text for text in kept if tuple(text.split("|")) not in wanted]:
		key, value = tuple(text.split("|")), kept.pop(text)
		for row in frappe.get_all("Property Setter", at(key), pluck="name"):
			frappe.delete_doc("Property Setter", row, ignore_permissions=True)
		if value:
			make_property_setter(*key, value[0], PROPERTIES[key[2]], is_system_generated=bool(value[1]))
	frappe.db.set_single_value(DOCTYPE, "settings_before", json.dumps(kept))
	for key, value in wanted.items():
		if frappe.db.get_value("Property Setter", at(key), "value") != value:
			make_property_setter(*key, value, PROPERTIES[key[2]])

	records = _records(new) if new else {}
	for approval in new.get("approvals", []):
		for doctype, field, names in (
			("Workflow State", "workflow_state_name", [s["name"] for s in approval["states"]]),
			("Workflow Action Master", "workflow_action_name", [s["action"] for s in approval["steps"]]),
		):
			for name in names:
				if not frappe.db.exists(doctype, name):
					frappe.get_doc({"doctype": doctype, field: name}).insert(ignore_permissions=True)
	for doctype, old_records in (_records(old) if old else {}).items():
		field, value = PUT_AWAY[doctype]
		for name in old_records:
			if name not in records.get(doctype, {}) and frappe.db.exists(doctype, name):
				_put(doctype, name, {field: value}, NAME_FIELD[doctype])
	for doctype, new_records in records.items():
		for name, values in new_records.items():
			_put(doctype, name, values, NAME_FIELD[doctype])


def _custom(doctype: str, fieldname: str, values: dict) -> None:
	name = frappe.db.get_value("Custom Field", {"dt": doctype, "fieldname": fieldname}, "name")
	doc = frappe.get_doc("Custom Field", name) if name else frappe.new_doc("Custom Field")
	if not name:
		doc.update({"dt": doctype, "fieldname": fieldname})
	elif all((doc.get(k) or None) == (v or None) for k, v in values.items()):
		return
	doc.update(values)
	doc.flags.ignore_permissions = True
	doc.save()


class HalfDone(Exception):
	"""The site is not as before: only its backup is."""


def apply(data: dict) -> list[str]:
	"""Apply the file; returns what changed. All of it, or the site as it was."""
	if wrong := check(data):
		frappe.throw("<br>".join(frappe.utils.escape_html(line) for line in wrong), title="Customer file")
	old, lines = _stored(), changes(data)
	try:
		with product_change():
			_write(old, data)
			if lines:
				frappe.db.set_single_value(
					DOCTYPE,
					{
						"customer": data["customer"],
						"applied_on": now_datetime(),
						"previous": json.dumps(old),
						"content": json.dumps(data),
					},
				)
	except Exception as exc:
		frappe.db.rollback()
		try:
			with product_change():
				_write(data, old)
			frappe.db.commit()
		except Exception as second:
			frappe.db.rollback()
			raise HalfDone(f"{exc}; and the file before could not be put back: {second}") from exc
		finally:
			frappe.clear_cache()
		raise
	frappe.clear_cache()
	return lines


def undo() -> list[str]:
	"""Apply the file before this one. Undoing twice brings the newer one back."""
	previous = json.loads(frappe.db.get_single_value(DOCTYPE, "previous") or "{}")
	return apply(previous or {"customer": frappe.db.get_single_value(DOCTYPE, "customer") or "Nobody"})


def after_migrate() -> None:
	"""The customer's changes belong to the site like the product's own. A file that no longer fits stops the update."""
	if data := _stored():
		apply(data)


# For the server's command (bench execute; not reachable over the web)
# --------------------------------------------------------------------


def command(what: str, file: str | None = None) -> dict:
	"""`file` is a path inside the site's folder. Answers in one line of JSON, also when something fails: `as_before` then says
	whether the site is as it was."""
	data = None
	if what != "undo":
		with open(file) as handle:
			data = json.load(handle)
		if wrong := check(data):
			return {"wrong": wrong, "changes": []}
	try:
		done = undo() if what == "undo" else changes(data) if what == "check" else apply(data)
	except Exception as exc:
		frappe.db.rollback()
		return {"wrong": [], "changes": [], "failed": str(exc), "as_before": not isinstance(exc, HalfDone)}
	return {"wrong": [], "changes": done}
