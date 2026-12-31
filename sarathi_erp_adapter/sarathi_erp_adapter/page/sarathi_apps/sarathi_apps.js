// SPDX-License-Identifier: GPL-3.0-only
// My Apps (story P9-07): the apps of a client on a server of Sarathi. The account owner also sees the locked ones, and can ask for them.
frappe.pages["sarathi-apps"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("My Apps"),
		single_column: true,
	});
	const $body = $(`<div class="sarathi-apps"></div>`).appendTo(page.main);
	const method = "sarathi_erp_adapter.client_apps.";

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

	const load = () =>
		frappe
			.call({ method: method + "overview", type: "GET" })
			.then((r) => draw(r.message || []));
	wrapper.refresh_apps = load;
};

frappe.pages["sarathi-apps"].on_page_show = function (wrapper) {
	wrapper.refresh_apps && wrapper.refresh_apps();
};
