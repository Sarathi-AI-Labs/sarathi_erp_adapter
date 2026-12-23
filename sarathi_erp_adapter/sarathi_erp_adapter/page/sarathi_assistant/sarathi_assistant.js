// SPDX-License-Identifier: GPL-3.0-only
// The Sarathi Assistant page (story P5-08): ask about work orders, invoices, stock entries or items. The answer is made from the
// records YOU may see: the server asks Core as you, and Core asks this site for your records, so Frappe's permissions decide.
frappe.pages["sarathi-assistant"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("Sarathi Assistant"),
		single_column: true,
	});
	const $body = $(`
		<div class="sarathi-assistant" style="max-width: 720px; padding: 8px 0">
			<form class="sarathi-assistant-form">
				<div class="form-group">
					<label for="sarathi-assistant-question">${__("Ask about your records")}</label>
					<input id="sarathi-assistant-question" class="form-control" type="text" maxlength="500" autocomplete="off"
						placeholder="${__("For example: How many stock entries can I see?")}">
				</div>
				<button type="submit" class="btn btn-primary btn-sm">${__("Ask")}</button>
			</form>
			<div class="sarathi-assistant-answer text-muted" role="status" aria-live="polite" data-testid="assistant-answer" style="margin-top: 16px"></div>
			<ul class="sarathi-assistant-records list-unstyled" data-testid="assistant-records" style="margin-top: 8px"></ul>
		</div>`).appendTo(page.main);
	const $question = $body.find("#sarathi-assistant-question");
	const $answer = $body.find(".sarathi-assistant-answer");
	const $records = $body.find(".sarathi-assistant-records");
	$body.find("form").on("submit", (event) => {
		event.preventDefault();
		const question = ($question.val() || "").trim();
		if (!question) return;
		$answer.text(__("Thinking…"));
		$records.empty();
		frappe.call({
			method: "sarathi_erp_adapter.assistant.ask",
			type: "POST",
			args: { question },
			callback: (r) => {
				const out = r.message || {};
				$answer.text(out.answer || "");
				(out.records || []).forEach((rec) => {
					const label = [rec.name]
						.concat(
							Object.keys(rec)
								.filter((k) => k !== "name")
								.map((k) => `${k}: ${rec[k]}`)
						)
						.join(" · ");
					$("<li>").text(label).appendTo($records);
				});
			},
			error: () =>
				$answer.text(__("The Sarathi Assistant could not answer. Try again in a moment.")),
		});
	});
	$question.trigger("focus");
};
