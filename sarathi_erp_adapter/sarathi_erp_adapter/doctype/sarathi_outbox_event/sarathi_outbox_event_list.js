// SPDX-License-Identifier: GPL-3.0-only
// The outbox support screen (story P4-05): the list view with status colours, a summary line and the replay actions.
frappe.listview_settings["Sarathi Outbox Event"] = {
	add_fields: ["status", "attempt_count", "last_error"],
	get_indicator(doc) {
		const colour =
			{ Pending: "orange", Failed: "red", Dead: "red", Sent: "green" }[doc.status] || "gray";
		return [__(doc.status), colour, "status,=," + doc.status];
	},
	onload(listview) {
		const call = (method, args, done) =>
			frappe
				.call({
					method: "sarathi_erp_adapter.support." + method,
					args,
					type: method === "summary" ? "GET" : "POST",
				})
				.then((r) => done(r.message));
		call("summary", {}, (s) => {
			const c = s.counts;
			listview.page.set_indicator(
				__("{0} pending, {1} failed, {2} dead", [c.Pending, c.Failed, c.Dead]),
				c.Dead ? "red" : "green"
			);
		});
		listview.page.add_inner_button(__("Replay all Dead"), () =>
			frappe.confirm(__("Send every Dead event again?"), () =>
				call("replay_dead", {}, (r) => {
					frappe.show_alert(__("{0} queued", [r.replayed]));
					listview.refresh();
				})
			)
		);
		listview.page.add_inner_button(__("Replay since…"), () => {
			frappe.prompt(
				{ fieldname: "since", fieldtype: "Datetime", label: __("Since"), reqd: 1 },
				(v) =>
					call("replay_since", { since: v.since }, (r) => {
						frappe.show_alert(
							r.more
								? __("{0} queued; run it again for the rest", [r.replayed])
								: __("{0} queued", [r.replayed])
						);
						listview.refresh();
					}),
				__("Replay everything created since")
			);
		});
		listview.page.add_action_item(__("Replay selected"), () => {
			const names = listview.get_checked_items(true);
			Promise.all(
				names.map((n) =>
					frappe.call({
						method: "sarathi_erp_adapter.support.replay_event",
						args: { event_id: n },
					})
				)
			).then(() => {
				frappe.show_alert(__("{0} queued", [names.length]));
				listview.refresh();
			});
		});
	},
};
