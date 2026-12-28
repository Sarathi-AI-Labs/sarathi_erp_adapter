# sarathi_erp_adapter
Sarathi ERP adapter for Frappe and ERPNext (GPL-3.0)

**Team members:** the developer rules are in `docs/DEV_RULES.md` in the private `sarathi-erp` repository (you need access to read them). In this public repo, contributions follow `CONTRIBUTING.md`.

## Development

Run the adapter's tests in a bench with the app installed: `bench --site <site> run-tests --app sarathi_erp_adapter`.
The script and workflow tests run anywhere with `python3 -m pytest tests -q`. All changes inside Frappe live in this app;
see the docstring of `sarathi_erp_adapter/hooks.py` for how a change is made.

## Brand colours

Screens: `sarathi_erp_adapter/public/css/sarathi_brand.css` (and `public/js/brand.js` for charts). Emails: `public/css/sarathi_email.css`.
Print formats: `print_formats/sarathi_gst.css`. Use only the colours listed in `tests/test_brand_colours.py`; that test fails on any other.
Text on the brand orange is navy, because white on it is too faint to read.
