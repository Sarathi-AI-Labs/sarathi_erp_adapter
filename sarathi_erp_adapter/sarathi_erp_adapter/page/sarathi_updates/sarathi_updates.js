// SPDX-License-Identifier: GPL-3.0-only
// Updates (story P8-07): what is new, and when it is installed. The server's helper does the work.
frappe.pages["sarathi-updates"].on_page_load = function (wrapper) {
	if (frappe.boot.sarathi_hosted) return frappe.set_route("sarathi-apps"); // Sarathi does this there (P9-07)
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("Updates"),
		single_column: true,
	});
	const $body = $(`<div class="sarathi-updates" style="max-width: 760px; padding: 16px">
		<div class="updates-offer" role="status" aria-live="polite"></div>
		<div class="updates-days"></div><div class="updates-history"></div></div>`).appendTo(page.main);
	const method = "sarathi_erp_adapter.updates.";
	let timer = null;

	const when = (value) => frappe.datetime.str_to_user(value);
	const send = (name, args, btn) =>
		frappe.call({ method: method + name, type: "POST", args, btn }).then(load);
	const button = (label, primary, click) =>
		$(
			`<button type="button" class="btn btn-sm ${
				primary ? "btn-primary" : "btn-default"
			} mr-2"></button>`
		)
			.text(label)
			.on("click", click);

	function drawOffer(data) {
		const $offer = $body.find(".updates-offer").empty();
		const o = data.offer;
		if (!o) {
			$("<p>")
				.text(
					data.installed
						? __(
								"Sarathi Business Cloud {0} is installed. There is no newer version.",
								[data.installed]
						  )
						: __("There is no newer version.")
				)
				.appendTo($offer);
			return;
		}
		$("<h4>")
			.text(__("Sarathi Business Cloud {0} is ready", [o.version]))
			.appendTo($offer);
		if (o.status === "Running") {
			$('<div class="alert alert-info">')
				.text(
					__("It is being installed now. Nobody can save anything until it is finished.")
				)
				.appendTo($offer);
			return;
		}
		if (o.urgent) {
			$("<p>")
				.append($('<span class="indicator-pill orange">').text(__("Security or tax fix")))
				.appendTo($offer);
		}
		const $list = $("<ul>").appendTo($offer);
		o.notes.forEach((n) => $("<li>").text(n).appendTo($list));
		$("<p>")
			.text(
				__(
					"Nobody can use Sarathi Business Cloud for about {0} minutes. A backup is made first.",
					[o.offline_minutes]
				)
			)
			.appendTo($offer);
		$('<p class="font-weight-bold">')
			.text(
				o.status === "Scheduled"
					? __("It starts at {0}.", [when(o.run_at)])
					: __("If you choose no time, it starts at {0}.", [when(o.run_at)])
			)
			.appendTo($offer);
		const $buttons = $("<p>").appendTo($offer);
		button(__("Update now"), true, () =>
			frappe.confirm(
				__("Update now? Nobody can use Sarathi Business Cloud for about {0} minutes.", [
					o.offline_minutes,
				]),
				() => send("choose", { version: o.version })
			)
		).appendTo($buttons);
		button(__("Choose a time"), false, () =>
			frappe.prompt(
				{
					fieldname: "run_at",
					fieldtype: "Datetime",
					label: __("Time"),
					reqd: 1,
					description: __("At the latest {0}", [when(o.latest)]),
				},
				(values) => send("choose", { version: o.version, run_at: values.run_at }),
				__("Choose a time"),
				__("Save")
			)
		).appendTo($buttons);
		if (o.status === "Scheduled") {
			button(__("Later"), false, function () {
				send("later", { version: o.version }, $(this));
			}).appendTo($buttons);
		}
	}

	function drawDays(data) {
		const $days = $body.find(".updates-days").empty();
		$('<h5 class="mt-5">').text(__("Days without updates")).appendTo($days);
		$('<p class="text-muted">')
			.text(
				__(
					"No update starts on these days, for example when you file GST. A security or tax fix waits 7 more days at most."
				)
			)
			.appendTo($days);
		data.blocked.forEach((b) => {
			const $row = $('<p class="d-flex align-items-center">').appendTo($days);
			const days =
				b.first_day === b.last_day
					? when(b.first_day)
					: __("{0} to {1}", [when(b.first_day), when(b.last_day)]);
			const text = [days, b.reason].filter(Boolean).join(" · ");
			$('<span class="mr-3">').text(text).appendTo($row);
			button(__("Remove"), false, function () {
				send("unblock_days", { name: b.name }, $(this));
			})
				.attr("aria-label", __("Remove {0}", [text]))
				.appendTo($row);
		});
		button(__("Add days"), false, () =>
			frappe.prompt(
				[
					{ fieldname: "first_day", fieldtype: "Date", label: __("First day"), reqd: 1 },
					{ fieldname: "last_day", fieldtype: "Date", label: __("Last day"), reqd: 1 },
					{ fieldname: "reason", fieldtype: "Data", label: __("Reason") },
				],
				(values) => send("block_days", values),
				__("Days without updates"),
				__("Save")
			)
		).appendTo($days);
		const $hour = $(`<label class="d-block mt-4"></label>`)
			.text(__("Updates you do not choose a time for start at") + " ")
			.appendTo($days);
		const $select = $(
			'<select class="form-control input-sm d-inline-block" style="width: auto">'
		).appendTo($hour);
		for (let h = 0; h < 24; h++)
			$("<option>")
				.val(h)
				.text(`${String(h).padStart(2, "0")}:00`)
				.appendTo($select);
		$select
			.val(data.quiet_hour)
			.on("change", () => send("set_quiet_hour", { hour: $select.val() }));
	}

	function draw(data) {
		drawOffer(data);
		drawDays(data);
		const $history = $body.find(".updates-history").empty();
		if (data.history.length) {
			$('<h5 class="mt-5">').text(__("Earlier updates")).appendTo($history);
			data.history.forEach((h) =>
				$('<p class="text-muted">')
					.text([h.version, __(h.status), when(h.modified)].join(" · "))
					.appendTo($history)
			);
		}
		const o = data.offer;
		// a page that waits is drawn again seldom: it would close the list of hours under somebody's hand
		if (o && o.status !== "Offered")
			timer = setTimeout(load, o.status === "Running" ? 10000 : 60000);
	}

	// fetch, not frappe.call: during an update every call fails, which is expected here and must not open an error dialog
	function load() {
		clearTimeout(timer);
		return fetch(`/api/method/${method}overview`, { headers: { Accept: "application/json" } })
			.then((r) => (r.ok ? r.json() : Promise.reject(r.status)))
			.then((r) => draw(r.message))
			.catch(() => {
				$body
					.find(".updates-offer")
					.html(
						$('<div class="alert alert-info">').text(
							__(
								"Sarathi Business Cloud cannot be reached during the update. This page comes back by itself."
							)
						)
					);
				timer = setTimeout(load, 10000);
			});
	}
	wrapper.refresh_updates = load;
	$(wrapper).on("hide", () => clearTimeout(timer));
};

frappe.pages["sarathi-updates"].on_page_show = function (wrapper) {
	wrapper.refresh_updates && wrapper.refresh_updates();
};
