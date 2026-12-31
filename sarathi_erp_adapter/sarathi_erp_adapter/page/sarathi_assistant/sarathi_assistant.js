// SPDX-License-Identifier: GPL-3.0-only
// The Assistant is the Ask screen of Sarathi AI now (story P8-25). This keeps the old address working.
frappe.pages["sarathi-assistant"].on_page_show = () => frappe.set_route("sarathi-ai", "ask");
