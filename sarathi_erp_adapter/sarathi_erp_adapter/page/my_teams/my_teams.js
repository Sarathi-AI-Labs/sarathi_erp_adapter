// SPDX-License-Identifier: GPL-3.0-only
// My Teams (story P10-04): the account owner gives each person their teams. The server checks every change again.
frappe.pages["my-teams"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("My Teams"),
		single_column: true,
	});
	const esc = frappe.utils.escape_html;
	const method = "sarathi_erp_adapter.my_teams.";
	const $body = $(`<div class="my-teams" style="padding: 8px 16px">
		<p class="text-muted">${__(
			"View: may only read the team's records. Work: may also create and change them. A change counts when the person opens the page again."
		)}</p>
		<div style="overflow-x: auto"><table class="table"><thead></thead><tbody></tbody></table></div>
		<div class="my-teams-notes text-muted"></div></div>`).appendTo(page.main);

	function post(name, args) {
		return frappe
			.call({ method: method + name, type: "POST", args })
			.then(() => frappe.show_alert({ message: __("Saved"), indicator: "green" }))
			.catch(() => {})
			.then(load);
	}

	function choice(person, team) {
		const levels = ["", "View", ...(team.work ? ["Work"] : [])];
		const $select = $(
			`<select class="form-control input-sm" style="min-width: 84px"></select>`
		)
			.attr("aria-label", `${__(team.label)}: ${person.full_name || person.user}`)
			.on("change", function () {
				post("set_team", { user: person.user, team: team.key, level: this.value });
			});
		levels.forEach((level) =>
			$("<option>")
				.val(level)
				.text(level ? __(level) : "-")
				.appendTo($select)
		);
		return $select.val(person.teams[team.key] || "");
	}

	function limit(person, kinds) {
		const dialog = new frappe.ui.Dialog({
			title: __("Limit {0}", [person.full_name || person.user]),
			fields: [
				{
					fieldtype: "HTML",
					options: `<p>${__(
						"The person then sees only records of these. Records that do not name a company, branch or warehouse are not limited."
					)}</p>`,
				},
				...kinds.map((kind) => ({
					fieldname: frappe.scrub(kind),
					fieldtype: "MultiSelectPills",
					label: __(kind),
					default: person.limits[kind] || [],
					get_data: (txt) => frappe.db.get_link_options(kind, txt),
				})),
			],
			primary_action_label: __("Save"),
			primary_action(values) {
				dialog.hide();
				const changed = kinds.filter((kind) => {
					const now = values[frappe.scrub(kind)] || [];
					const before = person.limits[kind] || [];
					return now.length !== before.length || now.some((n) => !before.includes(n));
				});
				changed.reduce(
					(done, kind) =>
						done.then(() =>
							post("set_limit", {
								user: person.user,
								doctype: kind,
								names: JSON.stringify(values[frappe.scrub(kind)] || []),
							})
						),
					Promise.resolve()
				);
			},
		});
		dialog.show();
	}

	function draw(data) {
		const heads = [__("Person"), ...data.teams.map((t) => __(t.label))];
		if (data.payroll) heads.push(__("Payroll"));
		heads.push(__("Limited to"), __("Other access"));
		$body
			.find("thead")
			.html(`<tr>${heads.map((h) => `<th scope="col">${esc(h)}</th>`).join("")}</tr>`);
		const $rows = $body.find("tbody").empty();
		data.people.forEach((person) => {
			const $row = $("<tr>").appendTo($rows);
			$(`<th scope="row"></th>`)
				.text(person.full_name || person.user)
				.append($(`<div class="text-muted small"></div>`).text(person.user))
				.appendTo($row);
			data.teams.forEach((team) => $("<td>").append(choice(person, team)).appendTo($row));
			if (data.payroll) {
				$(`<input type="checkbox">`)
					.attr("aria-label", `${__("Payroll")}: ${person.full_name || person.user}`)
					.prop("checked", person.payroll)
					.on("change", function () {
						post("set_payroll", { user: person.user, on: this.checked ? 1 : 0 });
					})
					.appendTo($("<td>").appendTo($row));
			}
			const names = Object.values(person.limits).flat();
			$(`<button type="button" class="btn btn-default btn-sm"></button>`)
				.text(names.length ? names.join(", ") : __("Not limited"))
				.on("click", () => limit(person, data.limits))
				.appendTo($("<td>").appendTo($row));
			$(`<td class="text-muted small"></td>`)
				.text(person.other_roles.map((r) => __(r)).join(", "))
				.appendTo($row);
		});
		const notes = [
			__(
				"Owner sees the numbers of every team, but not salaries. Payroll adds the salaries."
			),
			data.payroll && __("People who work in HR can open salary slips."),
			__("People who work in Stock can also read sales orders with their value."),
			__("People in Production and Stock can read product recipes, which can show costs."),
			__(
				"Other access was given outside this page. It stays, and can show more than the teams."
			),
		].filter(Boolean);
		$body
			.find(".my-teams-notes")
			.html(`<ul>${notes.map((note) => `<li>${esc(note)}</li>`).join("")}</ul>`);
	}

	function load() {
		return frappe
			.call({ method: method + "people", type: "GET" })
			.then((r) => draw(r.message));
	}
	wrapper.refresh_teams = load;
};

frappe.pages["my-teams"].on_page_show = function (wrapper) {
	wrapper.refresh_teams && wrapper.refresh_teams();
};
