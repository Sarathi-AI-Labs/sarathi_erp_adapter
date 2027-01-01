// SPDX-License-Identifier: GPL-3.0-only
// Clients (story P9-11), on the admin site only: every client of this server, their requests and the history. The page records what
// Sarathi's team asks (clients_admin.py); the server's helper does it. Everything from the server is written as text, never as HTML.
frappe.pages["sarathi-clients"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("Clients"),
		single_column: true,
	});
	const heads = (...names) => names.map((n) => `<th scope="col">${n}</th>`).join("");
	const hidden = (text) => `<span class="sr-only">${text}</span>`;
	const $body = $(`<div style="padding: 8px 16px">
		<div data-part="note" role="status" aria-live="polite"></div>
		<div data-part="warnings" role="alert"></div>
		<section data-part="requests" aria-label="${__("Requests")}"></section>
		<div class="table-responsive"><table class="table" aria-label="${__("Clients")}"><thead><tr>
			${heads(__("Client"), __("Apps"), __("State"), __("Server"), hidden(__("Actions")))}
		</tr></thead><tbody data-part="clients"></tbody></table></div>
		<h4>${__("History")}</h4>
		<div class="table-responsive"><table class="table" aria-label="${__("History")}"><thead><tr>
			${heads(__("When"), __("Client"), __("What"), __("Asked by"), __("Result"))}
		</tr></thead><tbody data-part="history"></tbody></table></div>
	</div>`).appendTo(page.main);
	const part = (name) => $body.find(`[data-part="${name}"]`);
	const COLOR = {
		Active: "green",
		Waiting: "gray",
		Creating: "blue",
		Suspended: "orange",
		Failed: "red",
	};
	let data = null;
	let timer = null;

	const app_label = (key) => __(data.apps[key] || key);
	const client_name = (address) =>
		(data.clients.find((c) => c.name === address) || {}).customer || address;
	const what = (row) =>
		({
			create: __("Create the account"),
			"app-on": __("Switch {0} on", [app_label(row.app)]),
			"app-off": __("Switch {0} off", [app_label(row.app)]),
			suspend: __("Suspend"),
			resume: __("Resume"),
			welcome: __("Send the welcome email"),
		}[row.action]);

	const call = (method, args, btn) =>
		frappe.call({
			method: `sarathi_erp_adapter.clients_admin.${method}`,
			type: "POST",
			args,
			btn,
		});

	function button($to, text, label, action, kind = "btn-default") {
		return $(
			`<button type="button" class="btn btn-xs ${kind}" style="margin: 0 6px 6px 0"></button>`
		)
			.text(text)
			.attr("aria-label", label)
			.on("click", action)
			.appendTo($to);
	}
	const line = ($to, text, cls = "") => $("<div>").addClass(cls).text(text).appendTo($to);

	// New client, and trying a failed one again
	function new_client(old = null) {
		const plans = Object.entries(data.plans).map(([value, label]) => ({
			value,
			label: __(label),
		}));
		const field = (fieldname, label, fieldtype = "Data", more = {}) => ({
			fieldname,
			label,
			fieldtype,
			reqd: 1,
			default: old ? old[fieldname] : undefined,
			...more,
		});
		const dialog = new frappe.ui.Dialog({
			title: old ? __("Try {0} again", [old.customer]) : __("New client"),
			fields: [
				field("customer", __("Company name")),
				field("address", __("Address"), "Data", {
					default: old ? old.name : undefined,
					read_only: old ? 1 : 0,
					description: __(
						"For example name.example.com. It must already point to this server."
					),
				}),
				field("abbr", __("Short name of the company"), "Data", {
					reqd: 0,
					description: __(
						"Up to 5 letters, shown behind account names. Empty: made from the name."
					),
				}),
				{ fieldtype: "Column Break" },
				field("owner_name", __("Name of the account owner")),
				field("owner_email", __("Email of the account owner")),
				field("plan", __("Main product"), "Select", {
					options: plans,
					default: old ? old.plan : plans[0].value,
				}),
				{ fieldtype: "Section Break" },
				{
					fieldname: "apps",
					label: __("Other apps"),
					fieldtype: "MultiCheck",
					columns: 2,
					options: Object.keys(data.apps).map((value) => ({
						value,
						label: app_label(value),
						checked: Boolean(old && old.apps.includes(value)),
					})),
				},
				{
					fieldtype: "HTML",
					options: `<p class="text-muted">${__(
						"Making the account takes about 10 minutes. Other clients keep working."
					)}</p>`,
				},
			],
			primary_action_label: old ? __("Try again") : __("Create"),
			primary_action(values) {
				const args = {
					...values,
					address: values.address.trim(),
					apps: values.apps || [],
				};
				call("create", args, dialog.get_primary_btn()).then(() => {
					dialog.hide();
					load();
				});
			},
		});
		dialog.show();
	}
	page.set_primary_action(__("New client"), () => data && new_client());

	// Every change that interrupts people says who, and asks first
	function confirm(title, texts, label, run, with_time) {
		const fields = [
			{
				fieldtype: "HTML",
				options: texts.map((t) => `<p>${frappe.utils.escape_html(t)}</p>`).join(""),
			},
		];
		if (with_time) {
			const now = __("Now");
			fields.push(
				{
					fieldname: "when",
					fieldtype: "Select",
					label: __("When"),
					options: [now, __("At a time I choose")],
					default: now,
				},
				{
					fieldname: "run_at",
					fieldtype: "Datetime",
					label: __("Time"),
					depends_on: `eval:doc.when !== ${JSON.stringify(now)}`,
					mandatory_depends_on: `eval:doc.when !== ${JSON.stringify(now)}`,
				}
			);
		}
		const dialog = new frappe.ui.Dialog({
			title,
			fields,
			primary_action_label: label,
			primary_action(values) {
				const later = with_time && values.when !== __("Now");
				run(later ? values.run_at : null, dialog.get_primary_btn()).then(() => {
					dialog.hide();
					load();
				});
			},
		});
		dialog.show();
	}

	const interrupted = (name) =>
		__(
			"Everybody at {0} is interrupted for some minutes, and nobody there can save anything. A backup is made first. At the end nobody on this server can reach their site for some seconds, the other clients too.",
			[name]
		);

	function change_app(client, app, on) {
		const calling = on && app === "helpdesk" && !client.apps.includes("telephony");
		confirm(
			on
				? __("Switch {0} on for {1}?", [app_label(app), client.customer])
				: __("Switch {0} off for {1}?", [app_label(app), client.customer]),
			[
				interrupted(client.customer),
				on ? "" : __("Its records are kept."),
				calling ? __("{0} comes with it.", [app_label("telephony")]) : "",
			].filter(Boolean),
			on ? __("Switch on") : __("Switch off"),
			(run_at, btn) =>
				call(
					"ask",
					{ client: client.name, action: on ? "app-on" : "app-off", app, run_at },
					btn
				),
			true
		);
	}

	function apps_dialog(client) {
		const dialog = new frappe.ui.Dialog({
			title: __("Apps of {0}", [client.customer]),
			fields: [{ fieldname: "list", fieldtype: "HTML" }],
		});
		const $list = $(`<table class="table"><tbody></tbody></table>`)
			.appendTo(dialog.fields_dict.list.$wrapper)
			.find("tbody");
		for (const key of Object.keys(data.apps)) {
			const on = client.apps.includes(key);
			const $row = $("<tr>").appendTo($list);
			$(`<th scope="row" style="font-weight: normal"></th>`)
				.text(app_label(key))
				.appendTo($row);
			$(`<td><span class="indicator-pill ${on ? "green" : "gray"}"></span></td>`)
				.appendTo($row)
				.find("span")
				.text(on ? __("On") : __("Off"));
			if ((data.plan_apps[client.plan] || []).includes(key)) {
				$(`<td class="text-muted"></td>`).appendTo($row).text(__("Part of the plan"));
				continue;
			}
			button(
				$("<td>").appendTo($row),
				on ? __("Switch off") : __("Switch on"),
				on
					? __("Switch {0} off", [app_label(key)])
					: __("Switch {0} on", [app_label(key)]),
				() => {
					dialog.hide();
					change_app(client, key, !on);
				}
			);
		}
		dialog.show();
	}

	function suspend(client) {
		confirm(
			__("Suspend {0}?", [client.customer]),
			[
				__(
					"Everybody at {0} is signed out at once and sees a notice. Other programs that connect to it are refused, and its scheduled jobs stop.",
					[client.customer]
				),
				__("All data and the backups are kept. Resume brings everything back."),
			],
			__("Suspend"),
			(_, btn) => call("ask", { client: client.name, action: "suspend" }, btn)
		);
	}

	function draw_requests() {
		const $to = part("requests").empty();
		for (const r of data.requests) {
			const name = client_name(r.client);
			const label = app_label(r.app);
			const $box = $(
				`<div class="alert alert-info d-flex justify-content-between align-items-center"></div>`
			).appendTo($to);
			$("<span>")
				.text(
					r.asked_by
						? __("{0} asks for {1} ({2})", [name, label, r.asked_by])
						: __("{0} asks for {1}", [name, label])
				)
				.appendTo($box);
			const $buttons = $("<span>").appendTo($box);
			button(
				$buttons,
				__("Approve"),
				__("Approve {0} for {1}", [label, name]),
				() =>
					confirm(
						__("Switch {0} on for {1}?", [label, name]),
						[interrupted(name)],
						__("Approve"),
						(run_at, btn) => call("approve", { name: r.name, run_at }, btn),
						true
					),
				"btn-primary"
			);
			button($buttons, __("Decline"), __("Decline {0} for {1}", [label, name]), (e) =>
				call("decline", { name: r.name }, $(e.currentTarget)).then(load)
			);
		}
	}

	function draw_client(c) {
		const $row = $("<tr>").appendTo(part("clients"));
		const $name = $(`<th scope="row" style="font-weight: normal"></th>`).appendTo($row);
		$("<strong>").text(c.customer).appendTo($name);
		$(`<a target="_blank" rel="noopener" class="d-block"></a>`)
			.attr("href", `https://${c.name}`)
			.text(c.name)
			.appendTo($name);
		$("<td>")
			.text(
				[__(data.plans[c.plan] || c.plan), ...c.apps.map(app_label)]
					.filter(Boolean)
					.join(", ")
			)
			.appendTo($row);
		const $state = $(`<td><span class="indicator-pill"></span></td>`).appendTo($row);
		$state.find("span").addClass(COLOR[c.status]).text(__(c.status));
		if (c.open) {
			line(
				$state,
				c.open.status === "Running"
					? __("Now: {0}", [what(c.open)])
					: c.open.later
					? __("{0}, at {1}", [what(c.open), frappe.datetime.str_to_user(c.open.run_at)])
					: __("{0}, waiting for the server", [what(c.open)]),
				"small text-muted"
			);
		} else if (c.status === "Failed") {
			const last = data.history.find((h) => h.client === c.name && h.action === "create");
			if (last && last.message) line($state, last.message, "small");
		}
		const $server = $(`<td class="small text-muted"></td>`).appendTo($row);
		line(
			$server,
			c.last_backup
				? __("Backup {0}", [
						frappe.datetime.comment_when(c.last_backup, true).replace(/<[^>]*>/g, ""),
				  ])
				: __("No backup seen yet")
		);
		if (c.disk_used_mb) line($server, __("{0} GB used", [(c.disk_used_mb / 1024).toFixed(1)]));

		const $do = $("<td>").appendTo($row);
		const simple = (action, text, label) =>
			button($do, text, label, (e) =>
				call("ask", { client: c.name, action }, $(e.currentTarget)).then(load)
			);
		if (c.open) {
			if (c.open.status === "Waiting") {
				button(
					$do,
					__("Cancel"),
					__("Cancel: {0}, {1}", [what(c.open), c.customer]),
					(e) => call("cancel", { name: c.open.name }, $(e.currentTarget)).then(load)
				);
			}
		} else if (c.status === "Active") {
			button($do, __("Apps"), __("Apps of {0}", [c.customer]), () => apps_dialog(c));
			button($do, __("Suspend"), __("Suspend {0}", [c.customer]), () => suspend(c));
			simple(
				"welcome",
				__("Send welcome"),
				__("Send the welcome email to {0}", [c.customer])
			);
		} else if (c.status === "Suspended") {
			simple("resume", __("Resume"), __("Resume {0}", [c.customer]));
		} else if (c.status === "Failed") {
			button($do, __("Try again"), __("Try {0} again", [c.customer]), () => new_client(c));
		}
	}

	function draw() {
		part("note").empty();
		const warnings = data.warnings || [];
		if (part("warnings").text() !== warnings.join("")) {
			// drawn again only when it changed: a screen reader reads it out each time
			part("warnings").empty();
			warnings.forEach((text) => line(part("warnings"), text, "alert alert-warning"));
		}
		draw_requests();
		part("clients").empty();
		data.clients.forEach(draw_client);
		if (!data.clients.length) {
			$(`<tr><td colspan="5" class="text-muted"></td></tr>`)
				.appendTo(part("clients"))
				.find("td")
				.text(__("No clients yet."));
		}
		const $history = part("history").empty();
		for (const h of data.history) {
			const $row = $("<tr>").appendTo($history);
			const who =
				h.decided_by && h.decided_by !== h.asked_by
					? `${h.asked_by || client_name(h.client)}; ${h.decided_by}`
					: h.asked_by;
			const cells = [
				frappe.datetime.str_to_user(h.creation),
				client_name(h.client),
				what(h),
				who,
				[__(h.status), h.message].filter(Boolean).join(": "),
			];
			cells.forEach((text) =>
				$("<td>")
					.text(text || "")
					.appendTo($row)
			);
		}
	}

	function load() {
		clearTimeout(timer);
		return frappe
			.xcall("sarathi_erp_adapter.clients_admin.overview", {}, "GET")
			.then((r) => {
				data = r;
				draw();
				const busy = data.clients.some((c) => c.open);
				timer = setTimeout(load, busy ? 5000 : 30000);
			})
			.catch(() => {
				// the reason (not the admin site, two-step login is off) is in Frappe's own message
				if (!data) part("note").text(__("The clients cannot be shown."));
				else timer = setTimeout(load, 30000);
			});
	}
	wrapper.refresh_clients = load;
	$(wrapper).on("hide", () => clearTimeout(timer));
};

frappe.pages["sarathi-clients"].on_page_show = (wrapper) =>
	wrapper.refresh_clients && wrapper.refresh_clients();
