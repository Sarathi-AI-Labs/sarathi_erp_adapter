// SPDX-License-Identifier: GPL-3.0-only
// The desk address of a removed module (story P8-06): say that it is switched off, not "not found" or "not permitted".
// A list the user may not read is opened by the desk as a page, so pages are caught first; the other two catch the rest.
(function () {
	const label_of = (slug) =>
		((frappe.boot && frappe.boot.sarathi_switched_off) || {})[
			String(slug || "").toLowerCase()
		];

	function say(label, page_name) {
		frappe.show_message_page({
			page_name,
			message: __(
				"{0} is switched off. Its records are kept. A Sarathi Account Owner can add it back in My Modules.",
				[__(label)]
			),
			img: "/assets/frappe/images/ui/bubble-tea-sorry.svg",
		});
	}

	const show = frappe.views.pageview.show;
	frappe.views.pageview.show = function (name) {
		const label = label_of(name);
		if (!label) return show.apply(this, arguments);
		say(label, name);
		frappe.container.change_to(name);
	};

	["show_not_found", "show_not_permitted"].forEach((name) => {
		const original = frappe[name];
		frappe[name] = function (page_name) {
			const label = label_of(
				decodeURIComponent(window.location.pathname.split("/")[2] || "")
			);
			return label ? say(label, page_name) : original.apply(this, arguments);
		};
	});
})();
