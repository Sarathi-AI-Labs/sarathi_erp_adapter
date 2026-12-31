// SPDX-License-Identifier: GPL-3.0-only
// My Modules (story P8-06): the modules of this site, and asking for one to be removed or added. The server's helper does the work.
frappe.pages["my-modules"].on_page_load = function (wrapper) {
	if (frappe.boot.sarathi_hosted) return frappe.set_route("sarathi-apps"); // Sarathi does this there (P9-07)
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("My Modules"),
		single_column: true,
	});
	const $body = $(`<div class="my-modules" style="max-width: 860px; padding: 8px 0">
		<div class="my-modules-status" role="status" aria-live="polite"></div>
		<table class="table"><thead><tr>
			<th scope="col">${__("Module")}</th><th scope="col">${__("State")}</th>
			<th scope="col">${__("Records")}</th><th scope="col"><span class="sr-only">${__(
		"Change"
	)}</span></th>
		</tr></thead><tbody></tbody></table>
		<div class="my-modules-history"></div></div>`).appendTo(page.main);
	const esc = frappe.utils.escape_html;
	const COLOR = { On: "green", Removed: "orange", "Never added": "gray" };
	const method = "sarathi_erp_adapter.my_modules.";
	let timer = null;

	const minutes = (seconds) =>
		seconds
			? __("about {0} minutes, as the last time", [Math.max(1, Math.ceil(seconds / 60))])
			: __("a few minutes, longer if you have many records");

	function ask(m) {
		const removing = m.action === "Remove";
		const first = m.state === "Never added";
		const steps = first
			? [
					__(
						"Your request goes to Sarathi, because adding a module can change your price. Nothing changes until Sarathi adds it."
					),
			  ]
			: [
					removing
						? __(
								"Its menus, pages, reports and scheduled jobs go away for everyone. All {0} records are kept.",
								[format_number(m.records, null, 0)]
						  )
						: __("It comes back as you left it, with all its records."),
					removing && m.key === "whatsapp"
						? __(
								"While it is off, no WhatsApp message is sent, and messages people send you are not received."
						  )
						: "",
					__(
						"During the change nobody can save anything in Sarathi Business Cloud, and for some seconds it cannot be reached: {0}. A backup is made first.",
						[minutes(m.seconds)]
					),
			  ].filter(Boolean);
		const fields = [
			{ fieldtype: "HTML", options: steps.map((s) => `<p>${esc(s)}</p>`).join("") },
		];
		if (!first) {
			fields.push(
				{
					fieldname: "when",
					fieldtype: "Select",
					label: __("When"),
					options: [__("Now"), __("At a time I choose")],
					default: __("Now"),
				},
				{
					fieldname: "run_at",
					fieldtype: "Datetime",
					label: __("Time"),
					depends_on: `eval:doc.when !== ${JSON.stringify(__("Now"))}`,
				}
			);
		}
		const title = removing ? __("Remove {0}?", [__(m.label)]) : __("Add {0}?", [__(m.label)]);
		const dialog = new frappe.ui.Dialog({
			title,
			fields,
			primary_action_label: first
				? __("Send the request")
				: removing
				? __("Remove")
				: __("Add back"),
			primary_action(values) {
				const later = !first && values.when !== __("Now");
				if (later && !values.run_at) {
					frappe.msgprint(__("Choose a time."));
					return;
				}
				frappe
					.call({
						method: method + "request_change",
						type: "POST",
						btn: dialog.get_primary_btn(),
						args: {
							module: m.key,
							action: m.action,
							run_at: later ? values.run_at : null,
						},
					})
					.then(() => {
						dialog.hide();
						load();
					});
			},
		});
		dialog.show();
	}

	function draw(data) {
		const open = data.open;
		const $status = $body.find(".my-modules-status").empty();
		if (open) {
			const label = __(open.label);
			const text = {
				Waiting: __(
					"{0}: {1} starts at {2}. Nobody can save anything for a few minutes then.",
					[
						label,
						open.action === "Remove" ? __("removal") : __("adding it back"),
						frappe.datetime.str_to_user(open.run_at),
					]
				),
				Running: __("{0} is being changed now.", [label]),
				"Asked Sarathi": __("Your request to add {0} is with Sarathi.", [label]),
			}[open.status];
			const $box = $(
				`<div class="alert alert-info d-flex justify-content-between align-items-center"></div>`
			).appendTo($status);
			$("<span>").text(text).appendTo($box);
			if (open.status !== "Running") {
				$(
					`<button type="button" class="btn btn-default btn-sm">${__(
						"Cancel the change"
					)}</button>`
				)
					.on("click", () =>
						frappe
							.call({
								method: method + "cancel",
								type: "POST",
								args: { name: open.name },
							})
							.then(load)
					)
					.appendTo($box);
			}
		}
		const $rows = $body.find("tbody").empty();
		$rows.append(
			`<tr><td>${__("ERPNext and GST")}</td><td><span class="indicator-pill green">${__(
				"Always on"
			)}</span></td><td></td><td></td></tr>`
		);
		data.modules.forEach((m) => {
			if (open && open.status === "Running" && open.module === m.key) {
				// its state changes in the middle; only the end counts
				$rows.append(
					`<tr><td>${esc(__(m.label))}</td><td><span class="indicator-pill blue">${__(
						"Changing now"
					)}</span></td><td></td><td></td></tr>`
				);
				return;
			}
			const records =
				m.state === "Removed"
					? __("{0} kept", [format_number(m.records, null, 0)])
					: m.state === "On"
					? format_number(m.records, null, 0)
					: "";
			const $row = $(`<tr><td>${esc(__(m.label))}</td><td><span class="indicator-pill ${
				COLOR[m.state]
			}">${esc(__(m.state))}</span></td>
				<td>${esc(records)}</td><td class="text-right"></td></tr>`).appendTo($rows);
			if (m.needed_by) {
				$row.find("td")
					.last()
					.addClass("text-muted")
					.text(__("{0} needs it", [__(m.needed_by)]));
				return;
			}
			const label =
				m.action === "Remove"
					? __("Remove")
					: m.state === "Removed"
					? __("Add back")
					: __("Add");
			$(`<button type="button" class="btn btn-default btn-sm"></button>`)
				.text(label)
				.attr("aria-label", `${label} ${__(m.label)}`)
				.prop("disabled", !!open)
				.on("click", () => ask(m))
				.appendTo($row.find("td").last());
		});
		const $history = $body.find(".my-modules-history").empty();
		if (data.history.length) {
			$history.append(`<h5>${__("Earlier changes")}</h5>`);
			data.history.forEach((h) => {
				const line = [
					frappe.datetime.str_to_user(h.run_at),
					__(h.label),
					__(h.action),
					__(h.status),
					h.status === "Failed" ? h.message : "",
				];
				$("<p class='text-muted'>")
					.text(line.filter(Boolean).join(" · "))
					.appendTo($history);
			});
		}
		clearTimeout(timer);
		if (open && open.status !== "Asked Sarathi") timer = setTimeout(load, 10000);
	}

	// fetch, not frappe.call: while the site is closed every call fails, which is expected here and must not open an error dialog
	function load() {
		clearTimeout(timer);
		return fetch(`/api/method/${method}overview`, { headers: { Accept: "application/json" } })
			.then((r) => (r.ok ? r.json() : Promise.reject(r.status)))
			.then((r) => draw(r.message))
			.catch(() => {
				$body
					.find(".my-modules-status")
					.html(
						`<div class="alert alert-info">${__(
							"Sarathi Business Cloud cannot be reached for some seconds during the change. This page comes back by itself."
						)}</div>`
					);
				timer = setTimeout(load, 5000);
			});
	}
	wrapper.refresh_modules = load;
	$(wrapper).on("hide", () => clearTimeout(timer));
};

frappe.pages["my-modules"].on_page_show = function (wrapper) {
	wrapper.refresh_modules && wrapper.refresh_modules();
};
