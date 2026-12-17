// SPDX-License-Identifier: GPL-3.0-only
// Desk "About" dialog for Sarathi ERP (story P1-07, architecture section 8.4). Wraps Frappe's dialog: shows the Sarathi ERP
// name and the trademark and non-affiliation sentence, and hides Frappe's own header block (wordmark and social links) so
// nothing suggests Sarathi ERP is a Frappe product. The version rows stay: they are factual.
(function () {
	const NON_AFFILIATION =
		"ERPNext and Frappe are trademarks of Frappe Technologies Pvt. Ltd.; " +
		"Sarathi AI Labs is not affiliated with or endorsed by Frappe.";

	function install() {
		if (
			!frappe.ui ||
			!frappe.ui.misc ||
			!frappe.ui.misc.about ||
			frappe.ui.misc.about.__sarathi
		) {
			return;
		}
		const original = frappe.ui.misc.about;
		const wrapped = function () {
			original.apply(this, arguments);
			const dialog = frappe.ui.misc.about_dialog;
			if (!dialog) return;
			const $body = $(dialog.body).find(".about-body");
			$body.find(".about-frappe-section").hide();
			if (!$body.find(".sarathi-about").length) {
				$body.prepend(
					`<div class="sarathi-about flex flex-col gap-2 w-full py-3">
						<img src="/assets/sarathi_erp_adapter/images/sarathi-erp-logo.svg" alt="Sarathi ERP" style="height: 40px; align-self: flex-start;">
						<p class="text-p-sm text-ink-gray-5 m-0">Sarathi ERP is built on ERPNext.</p>
					</div>`
				);
				$body.append(`<p class="sarathi-about-notice text-p-sm text-ink-gray-5 m-0"></p>`);
				$body.find(".sarathi-about-notice").text(NON_AFFILIATION);
			}
		};
		wrapped.__sarathi = true;
		frappe.ui.misc.about = wrapped;
	}

	install();
	$(document).on("startup", install);
})();
