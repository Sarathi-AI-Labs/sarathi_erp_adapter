// SPDX-License-Identifier: GPL-3.0-only
// Brand colours that CSS cannot reach: the charts' series colours and the phone browser's bar.
// Charts start with cyan, orange and navy (a light blue-grey in the dark theme) in place of Frappe's two blues; the brand has no
// more hues that can be told apart, so later series keep Frappe's own colours. A colour set on a chart itself still wins.
(function () {
	const LIGHT = ["#0592ab", "#f87103", "#14405a"];
	const DARK = ["#07b6d5", "#f87103", "#b7c8d3"];
	const FRAPPE_BLUES = 2;

	const meta = document.querySelector('meta[name="theme-color"]');
	if (meta) meta.setAttribute("content", "#0b2231");

	function install() {
		const original = window.frappe && frappe.utils && frappe.utils.get_chart_palette;
		if (!original || original.__sarathi) return;
		const wrapped = function () {
			const palette = original.apply(this, arguments);
			const dark = document.documentElement.getAttribute("data-theme") === "dark";
			return [...(dark ? DARK : LIGHT), ...palette.slice(FRAPPE_BLUES)];
		};
		wrapped.__sarathi = true;
		frappe.utils.get_chart_palette = wrapped;
	}

	install();
	$(document).on("startup", install);
})();
