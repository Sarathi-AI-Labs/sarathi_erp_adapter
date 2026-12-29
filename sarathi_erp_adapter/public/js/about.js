// SPDX-License-Identifier: GPL-3.0-only
// Desk "About" dialog for Sarathi Business Cloud (story P1-07, architecture section 8.4). Wraps Frappe's dialog: shows the Sarathi Business Cloud
// name and the trademark and non-affiliation sentence, and hides Frappe's own header block (wordmark and social links) so
// nothing suggests Sarathi Business Cloud is a Frappe product. The version rows stay: they are factual.
// Story P1-12 (section 8.3) adds the Source code and Open-source notices links with the running release, from
// frappe.boot.sarathi_links (set by sarathi_erp_adapter.notices.boot_session).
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
						<img src="/assets/sarathi_erp_adapter/images/sarathi-business-cloud-logo.svg" alt="Sarathi Business Cloud" style="height: 40px; align-self: flex-start;">
						<p class="text-p-sm text-ink-gray-5 m-0">Sarathi Business Cloud is built on ERPNext.</p>
					</div>`
				);
				$body.append(`<p class="sarathi-about-notice text-p-sm text-ink-gray-5 m-0"></p>`);
				$body.find(".sarathi-about-notice").text(NON_AFFILIATION);
				const links = frappe.boot && frappe.boot.sarathi_links;
				if (links) {
					const $links = $(`<p class="sarathi-about-links text-p-sm m-0"></p>`);
					$links.append(
						$("<a>", {
							href: links.source_url,
							target: "_blank",
							rel: "noopener",
						}).text("Source code"),
						document.createTextNode(" · "),
						$("<a>", {
							href: links.notices_url,
							target: "_blank",
							rel: "noopener",
						}).text("Open-source notices"),
						document.createTextNode(" · "),
						$("<span>").text(`Release ${links.release}`)
					);
					// The customer's privacy notice and grievance contact (story P7-05): shown only when they have set them.
					if (links.privacy_notice_url) {
						$links.append(
							document.createTextNode(" · "),
							$("<a>", {
								href: links.privacy_notice_url,
								target: "_blank",
								rel: "noopener",
							}).text("Privacy notice")
						);
					}
					if (links.grievance_contact) {
						$links.append(document.createTextNode(" · Grievance contact: "));
						$links.append(
							links.grievance_url
								? $("<a>", { href: links.grievance_url }).text(
										links.grievance_contact
								  )
								: $("<span>").text(links.grievance_contact)
						);
					}
					$body.append($links);
				}
			}
		};
		wrapped.__sarathi = true;
		frappe.ui.misc.about = wrapped;
	}

	install();
	$(document).on("startup", install);
})();
