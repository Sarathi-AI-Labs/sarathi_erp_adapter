// SPDX-License-Identifier: GPL-3.0-only
// My Apps (story P9-07): the apps of a client on a server of Sarathi. The account owner also sees the locked ones, and can ask for them.
frappe.pages["sarathi-apps"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("My Apps"),
		single_column: true,
	});
	const $body = $(`<div class="sarathi-apps"></div>`).appendTo(page.main);
	const $people = $(`<div class="sarathi-apps sarathi-people"></div>`).appendTo(page.main);
	const method = "sarathi_erp_adapter.client_apps.";
	const staff = "sarathi_erp_adapter.staff_apps.";
	const is_owner = frappe.user_roles.includes("Sarathi Account Owner");

	function card(app) {
		const words = {
			open: __("Open"),
			locked: __("Not in your subscription"),
			asked: __("Your request is with Sarathi"),
		};
		const $card = $(`<li class="sarathi-app"><div>
			<div class="name"></div><p class="state"></p></div></li>`).toggleClass(
			"locked",
			app.state !== "open"
		);
		$card.find(".name").text(app.label);
		const $state = $card.find(".state").text(words[app.state]);
		if (app.state !== "open") $state.prepend(frappe.utils.icon("lock", "xs"), " ");
		if (app.route) {
			$(`<a class="btn btn-default btn-sm"></a>`)
				.attr({ href: app.route, "aria-label": __("Open {0}", [app.label]) })
				.text(__("Open"))
				.appendTo($card);
		}
		if (app.state === "locked") {
			$(`<button type="button" class="btn btn-primary btn-sm"></button>`)
				.attr("aria-label", __("Request access to {0}", [app.label]))
				.text(__("Request access"))
				.on("click", () => ask(app))
				.appendTo($card);
		}
		return $card;
	}

	function ask(app) {
		frappe.confirm(
			__(
				"Ask Sarathi to add {0}? It can change your price. Nothing changes until Sarathi has agreed it with you.",
				[frappe.utils.escape_html(app.label).bold()]
			),
			() =>
				frappe
					.call({ method: method + "ask", type: "POST", args: { key: app.key } })
					.then(() => {
						frappe.show_alert({
							message: __("Your request is with Sarathi."),
							indicator: "green",
						});
						load();
					})
		);
	}

	function draw(apps) {
		$body.empty();
		const open = apps.filter((a) => a.state === "open");
		const locked = apps.filter((a) => a.state !== "open");
		$("<h2>").text(__("Your apps")).appendTo($body);
		if (open.length) $("<ul>").append(open.map(card)).appendTo($body);
		else
			$(`<p class="text-muted"></p>`)
				.text(__("No app is open to you yet. Ask your account owner."))
				.appendTo($body);
		if (!locked.length) return;
		$("<h2>").text(__("Apps you can add")).appendTo($body);
		$("<ul>").append(locked.map(card)).appendTo($body);
	}

	// Who uses which app (story P9-09). A tick is saved at once.
	const notes = {
		hr_payroll: __("HR work: this person sees the records of all employees."),
		crm: __("The same role opens selling in ERPNext."),
		helpdesk: __("This person can be given customers' tickets."),
	};

	function tick(person, app) {
		const now = person.apps[app.key];
		const $label = $(`<label><input type="checkbox"><span></span></label>`);
		$label.find("span").text(app.label);
		const $box = $label
			.find("input")
			.prop({ checked: now.on, disabled: Boolean(now.because) })
			.attr("aria-label", __("{0} for {1}", [app.label, person.name]))
			.on("change", () => save(person, app, $box));
		if (now.because) {
			$(`<small></small>`)
				.text(__("because of the role {0}", [__(now.because)]))
				.appendTo($label);
		}
		return $label;
	}

	function save(person, app, $box) {
		const on = $box.prop("checked");
		const undo = () => $box.prop({ checked: !on, disabled: false });
		const send = () => {
			$box.prop("disabled", true);
			frappe
				.call({
					method: staff + "set_app",
					type: "POST",
					args: { user: person.user, key: app.key, on: on ? 1 : 0 },
				})
				.then(() => {
					$box.prop("disabled", false);
					frappe.show_alert({
						message: on
							? __(
									"{0} can use {1}.",
									[person.name, app.label].map(frappe.utils.escape_html)
							  )
							: __(
									"{0} can no longer use {1}.",
									[person.name, app.label].map(frappe.utils.escape_html)
							  ),
						indicator: "green",
					});
				}, undo);
		};
		if (on || app.key !== "crm") return send();
		frappe.confirm(
			__(
				"Take Sales CRM away from {0}? The same role opens selling in ERPNext, so that ends too.",
				[frappe.utils.escape_html(person.name)]
			),
			send,
			undo
		);
	}

	function draw_people(people, apps) {
		$people.empty();
		const given = apps.filter((a) => people.some((p) => p.apps[a.key]));
		$("<h2>").text(__("Who uses which app")).appendTo($people);
		$(`<p class="text-muted"></p>`)
			.text(
				given.length
					? __("Tick the apps that each person may use.")
					: __("None of your apps is given person by person.")
			)
			.appendTo($people);
		given.forEach((a) => {
			if (notes[a.key])
				$(`<p class="text-muted note"></p>`)
					.text(`${a.label}: ${notes[a.key]}`)
					.appendTo($people);
		});
		$(`<p class="text-muted note"></p>`)
			.text(
				__(
					"What a person may do in ERPNext itself is set in their user settings: open the name."
				)
			)
			.appendTo($people);
		$("<ul>")
			.append(
				people.map((p) =>
					$(`<li class="sarathi-person"><a></a><div class="ticks"></div></li>`)
						.find("a")
						.attr("href", `/desk/user/${encodeURIComponent(p.user)}`)
						.text(p.name)
						.end()
						.find(".ticks")
						.append(given.map((a) => tick(p, a)))
						.end()
				)
			)
			.appendTo($people);
	}

	const load = () =>
		frappe.call({ method: method + "overview", type: "GET" }).then((r) => {
			const apps = r.message || [];
			draw(apps);
			if (!is_owner) return;
			return frappe
				.call({ method: staff + "people", type: "GET" })
				.then((s) => draw_people(s.message || [], apps));
		});
	wrapper.refresh_apps = load;
};

frappe.pages["sarathi-apps"].on_page_show = function (wrapper) {
	wrapper.refresh_apps && wrapper.refresh_apps();
};
