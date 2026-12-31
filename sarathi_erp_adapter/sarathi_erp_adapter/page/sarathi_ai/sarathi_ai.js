// SPDX-License-Identifier: GPL-3.0-only
// Sarathi AI (story P8-25): Ask (questions about the records YOU may see) and Reorder (what to buy now, and a draft order for it).
// The server decides who sees which screen; everything from the server is written as text, never as HTML.
frappe.pages["sarathi-ai"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("Sarathi AI"),
		single_column: true,
	});
	const $body = $(`<div class="sarathi-ai" style="padding: 8px 16px">
		<div class="btn-group" role="group" aria-label="${__(
			"Screens"
		)}" style="margin-bottom: 16px"></div>
		<div class="sarathi-ai-note text-muted" role="status"></div>
		<div class="sarathi-ai-screen" data-screen="ask" hidden></div>
		<div class="sarathi-ai-screen" data-screen="reorder" hidden></div>
	</div>`).appendTo(page.main);
	const parts = {
		ask: { label: __("Ask"), draw: draw_ask },
		reorder: { label: __("Reorder"), draw: draw_reorder },
	};
	const drawn = {};
	let allowed = null;

	function show() {
		if (!allowed) return;
		if (!allowed.length) return;
		const wanted = frappe.get_route()[1];
		const name = allowed.includes(wanted) ? wanted : allowed[0];
		$body.find("[data-screen]").each((_, el) => (el.hidden = el.dataset.screen !== name));
		$body.find("[data-open]").each((_, el) => {
			const on = el.dataset.open === name;
			$(el).toggleClass("btn-primary", on).toggleClass("btn-default", !on);
			el.setAttribute("aria-pressed", on);
		});
		if (!drawn[name]) {
			drawn[name] = true;
			parts[name].draw($body.find(`[data-screen="${name}"]`));
		}
	}
	wrapper.sarathi_show = show;

	frappe.call("sarathi_erp_adapter.sarathi_ai.screens").then((r) => {
		const may = r.message || {};
		allowed = Object.keys(parts).filter((name) => may[name]);
		if (!allowed.length) {
			$body
				.find(".sarathi-ai-note")
				.text(
					may.connected
						? __("You may not use Sarathi AI. Ask your administrator.")
						: __("Sarathi AI is not switched on for this site.")
				);
			return;
		}
		for (const name of allowed) {
			$(`<button type="button" class="btn btn-sm"></button>`)
				.attr("data-open", name)
				.text(parts[name].label)
				.on("click", () => frappe.set_route("sarathi-ai", name))
				.appendTo($body.find(".btn-group"));
		}
		show();
	});
};
frappe.pages["sarathi-ai"].on_page_show = (wrapper) =>
	wrapper.sarathi_show && wrapper.sarathi_show();

function draw_ask($screen) {
	$screen.html(`<div style="max-width: 720px">
		<form>
			<div class="form-group">
				<label for="sarathi-ai-question">${__("Ask about your records")}</label>
				<input id="sarathi-ai-question" class="form-control" type="text" maxlength="500" autocomplete="off">
				<p class="help-box small text-muted">${__(
					"Sarathi AI can count and list work orders, invoices, stock entries and items."
				)}</p>
			</div>
			<button type="submit" class="btn btn-primary btn-sm">${__("Ask")}</button>
		</form>
		<div class="sarathi-ai-examples" style="margin-top: 12px"></div>
		<div class="sarathi-ai-answer" role="status" aria-live="polite" data-testid="assistant-answer" style="margin-top: 16px"></div>
		<ul class="sarathi-ai-records list-unstyled" data-testid="assistant-records" style="margin-top: 8px"></ul>
	</div>`);
	const $question = $screen.find("#sarathi-ai-question");
	const $answer = $screen.find(".sarathi-ai-answer");
	const $records = $screen.find(".sarathi-ai-records");
	let latest = 0;
	const ask = () => {
		const question = ($question.val() || "").trim();
		if (!question) return;
		const mine = ++latest; // a slow answer to an earlier question must not replace a newer one
		$answer.text(__("Looking…"));
		$records.empty();
		frappe.call({
			method: "sarathi_erp_adapter.assistant.ask",
			type: "POST",
			args: { question },
			callback: (r) => {
				if (mine !== latest) return;
				const out = r.message || {};
				$answer.text(out.answer || "");
				(out.records || []).forEach((rec) => {
					const rest = Object.keys(rec)
						.filter((key) => key !== "name" && rec[key] !== null && rec[key] !== "")
						.map((key) => `${__(frappe.unscrub(key))}: ${rec[key]}`);
					const $line = $("<li>").appendTo($records);
					$("<a>")
						.attr("href", frappe.utils.get_form_link(out.doctype, rec.name))
						.text(rec.name)
						.appendTo($line);
					$("<span>")
						.text(rest.length ? ` · ${rest.join(" · ")}` : "")
						.appendTo($line);
				});
			},
			error: () =>
				mine === latest &&
				$answer.text(__("Sarathi AI could not answer. Try again in a moment.")),
		});
	};
	$screen.find("form").on("submit", (event) => {
		event.preventDefault();
		ask();
	});
	for (const example of [
		__("How many sales invoices can I see?"),
		__("Show my purchase invoices"),
		__("List the work orders"),
	]) {
		$(
			`<button type="button" class="btn btn-default btn-xs" style="margin: 0 6px 6px 0"></button>`
		)
			.text(example)
			.on("click", () => {
				$question.val(example);
				ask();
			})
			.appendTo($screen.find(".sarathi-ai-examples"));
	}
	$question.trigger("focus");
}

function draw_reorder($screen) {
	$screen.html(`<p>${__(
		"What to buy for the next weeks, worked out from past deliveries, stock and open orders. Nothing is ordered until you approve a draft."
	)}</p>
	<button type="button" class="btn btn-default btn-sm sarathi-ai-again">${__(
		"Calculate again"
	)}</button>
	<p class="sarathi-ai-status text-muted" role="status" aria-live="polite" style="margin-top: 12px"></p>
	<div class="table-responsive"></div>`);
	const $status = $screen.find(".sarathi-ai-status");
	const $table = $screen.find(".table-responsive");
	const $again = $screen.find(".sarathi-ai-again");
	const number = (value) => format_number(flt(value), null, flt(value) % 1 ? 2 : 0);

	function load() {
		$again.prop("disabled", true);
		$status.text(__("Calculating…"));
		$table.empty();
		frappe.call({
			method: "sarathi_erp_adapter.sarathi_ai.reorder_suggestions",
			type: "GET",
			callback: (r) => r.message && draw(r.message),
			error: () => $status.text(__("The suggestions could not be calculated.")),
			always: () => $again.prop("disabled", false),
		});
	}

	function draw(out) {
		const rows = out.suggestions;
		const said = [
			rows.length
				? rows.length === 1
					? __("1 item to order for the next {0} weeks.", [out.horizon_weeks])
					: __("{0} items to order for the next {1} weeks.", [
							rows.length,
							out.horizon_weeks,
					  ])
				: out.items
				? __("Nothing needs ordering now.")
				: __("There are no deliveries to customers to learn from yet."),
		];
		if (out.enough_stock) said.push(__("{0} have enough stock.", [out.enough_stock]));
		if (out.too_little_history)
			said.push(
				__("{0} have less than 8 weeks of deliveries, so no suggestion.", [
					out.too_little_history,
				])
			);
		if (out.not_shown) said.push(__("{0} more are not shown.", [out.not_shown]));
		$status.text(said.join(" "));
		if (!rows.length) return;
		const $t = $(
			`<table class="table table-bordered"><thead><tr></tr></thead><tbody></tbody></table>`
		);
		const heads = [
			__("Item"),
			__("Expected need"),
			__("In stock"),
			__("On order"),
			__("Buy"),
			__("Supplier"),
			__("Order"),
		];
		heads.forEach((h) => $(`<th scope="col">`).text(h).appendTo($t.find("thead tr")));
		for (const row of rows) {
			const $tr = $("<tr>").appendTo($t.find("tbody"));
			const cell = (text) => $("<td>").text(text).appendTo($tr);
			cell(
				row.item_name && row.item_name !== row.item_code
					? `${row.item_code}: ${row.item_name}`
					: row.item_code
			);
			cell(number(row.expected_demand));
			cell(number(row.on_hand));
			cell(number(row.on_order));
			cell(`${number(row.quantity)} ${row.unit || ""}`).css("font-weight", 600);
			cell(row.supplier || __("Not set"));
			order_cell(cell(""), row, out.can_order);
		}
		$t.appendTo($table);
	}

	function order_cell($cell, row, can_order) {
		$cell.empty();
		if (row.draft) {
			$("<a>")
				.attr("href", frappe.utils.get_form_link("Purchase Order", row.draft))
				.text(__("Draft {0}", [row.draft]))
				.appendTo($cell);
		} else if (can_order) {
			$(`<button type="button" class="btn btn-primary btn-xs"></button>`)
				.text(__("Make draft order"))
				.attr("aria-label", __("Make draft order for {0}", [row.item_code]))
				.on("click", () => make_draft($cell, row))
				.appendTo($cell);
		}
	}

	function make_draft($cell, row) {
		const dialog = new frappe.ui.Dialog({
			title: __("Draft order for {0}", [frappe.utils.escape_html(row.item_code)]),
			fields: [
				{
					fieldname: "quantity",
					fieldtype: "Float",
					label: row.unit ? __("Quantity ({0})", [row.unit]) : __("Quantity"),
					reqd: 1,
					default: flt(row.quantity),
				},
				{
					fieldname: "supplier",
					fieldtype: "Link",
					options: "Supplier",
					label: __("Supplier"),
					reqd: 1,
					default: row.supplier,
				},
				{
					fieldname: "required_by",
					fieldtype: "Date",
					label: __("Needed by"),
					reqd: 1,
					default: row.required_by,
				},
			],
			primary_action_label: __("Make draft"),
			primary_action: (values) => {
				frappe.call({
					method: "sarathi_erp_adapter.sarathi_ai.make_draft_order",
					type: "POST",
					args: { item_code: row.item_code, ...values },
					btn: dialog.get_primary_btn(),
					callback: (r) => {
						if (!r.message) return;
						dialog.hide();
						row.draft = r.message.name;
						order_cell($cell, row, true);
						frappe.show_alert({
							message: r.message.existing
								? __("A draft for this item was already waiting.")
								: __("Draft made. Open it to check the price and approve it."),
							indicator: "green",
						});
					},
				});
			},
		});
		dialog.show();
	}

	$again.on("click", load);
	load();
}
