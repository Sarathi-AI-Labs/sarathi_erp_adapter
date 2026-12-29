# SPDX-License-Identifier: GPL-3.0-only
"""The Sarathi brand colours are the only colours our own files use, and text in them stays readable.

The palette is the owner's (2026-12-28). These tests need no bench.
"""

import re
from pathlib import Path

import pytest

PKG = Path(__file__).resolve().parents[1] / "sarathi_erp_adapter"
CSS = PKG / "public" / "css"
IMAGES = PKG / "public" / "images"
DESK = CSS / "sarathi_brand.css"
EMAIL = CSS / "sarathi_email.css"
PRINT = PKG / "print_formats" / "sarathi_gst.css"
SCRIPT = PKG / "public" / "js" / "brand.js"

ORANGE, CYAN, NAVY = "#f87103", "#07b6d5", "#0b2231"
PALETTE = set(
	"""
	#f87103 #07b6d5 #0b2231
	#0a1c29 #14405a #1a4a63 #1f4a60 #0ba7c6 #0e8fa9 #0592ab #0e6f86 #1b7c93 #1a5a74 #f8861f
	#ffffff #f7fafc #f5f9fb #ffefe2 #e0f6fb #e3ebf0 #fad3b3 #b8e6f0
	#233a4a #4b6070 #7b8d9a #7a3a00 #046b7e #dce6ec #d0dce4 #c5d3dc #b7c8d3 #9db3c0 #bfe9f3
	""".split()
)
OURS = [DESK, EMAIL, PRINT, SCRIPT, *sorted(IMAGES.glob("*.svg"))]


def colours(text):
	return {c.lower() for c in re.findall(r"#[0-9a-fA-F]{3,8}\b", text)}


def rule(path, selector):
	"""The declarations of the rule whose selector list holds `selector`, as {property: value}."""
	text = re.sub(r"/\*.*?\*/", "", path.read_text(), flags=re.S)
	found = {}
	for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", text):
		if selector in [s.strip() for s in selectors.split(",")]:
			for line in filter(str.strip, body.split(";")):
				name, value = line.split(":", 1)
				found[name.strip()] = value.replace("!important", "").strip().lower()
	assert found, f"{path.name} has no rule for {selector}"
	return found


def contrast(a, b):
	def luminance(colour):
		channels = [int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
		r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels)
		return 0.2126 * r + 0.7152 * g + 0.0722 * b

	light, dark = sorted((luminance(a), luminance(b)), reverse=True)
	return (light + 0.05) / (dark + 0.05)


@pytest.mark.parametrize("path", OURS, ids=lambda p: p.name)
def test_only_brand_colours_are_used(path):
	used = colours(path.read_text())
	assert used, f"{path.name} sets no colour"
	assert used <= PALETTE, f"{path.name}: not in the brand palette: {sorted(used - PALETTE)}"


@pytest.mark.parametrize("name", ["sarathi-business-cloud-logo.svg", "sarathi-business-cloud-splash.svg"])
def test_the_last_word_of_the_logo_is_orange_and_the_rest_is_navy(name):
	svg = (IMAGES / name).read_text().lower()
	assert f'<tspan fill="{ORANGE}">cloud</tspan>' in svg
	assert re.search(rf'<text[^>]*fill="{NAVY}"', svg)


LIGHT = '[data-theme="light"]'


def test_primary_buttons_are_orange_with_readable_text_on_screen_and_in_email():
	tokens = rule(DESK, ":root")
	assert tokens["--btn-primary"] == ORANGE
	assert contrast(rule(DESK, ".btn.btn-primary")["color"], ORANGE) >= 4.5
	solid = rule(DESK, '.es-button:not([data-theme="red"])')
	for state in ("--bt-solid-bg", "--bt-solid-bg-hover", "--bt-solid-bg-active"):
		assert contrast(solid["--bt-solid-fg"], solid[state]) >= 4.5, state
	for selector in (".btn.btn-primary", ".email-btn.email-btn-primary"):
		button = rule(EMAIL, selector)
		assert button["background-color"] == ORANGE
		assert contrast(button["color"], ORANGE) >= 4.5


def test_text_on_the_light_theme_is_readable():
	tokens = rule(DESK, LIGHT)
	assert tokens["--gray-900"] == NAVY
	for ink in ("--ink-gray-8", "--gray-900", "--gray-700", "--gray-600", "--ink-blue-link"):
		for surface in ("#ffffff", tokens["--gray-50"], tokens["--gray-100"]):
			assert contrast(tokens[ink], surface) >= 4.5, (ink, surface)


def test_the_dark_theme_keeps_its_own_greys():
	"""The grey scale runs the other way in the dark theme: ours there would print dark text on a dark page."""
	assert not [name for name in rule(DESK, ":root") if name.startswith(("--gray-", "--ink-", "--surface-"))]


def test_print_text_is_readable_on_white_paper():
	for selector in (".sarathi-gst", ".sarathi-gst .sg-title", ".sarathi-gst .sg-label"):
		assert contrast(rule(PRINT, selector)["color"], "#ffffff") >= 4.5, selector


def test_the_navy_logo_stands_on_a_light_plate_in_the_dark_theme():
	plate = rule(DESK, '[data-theme="dark"] img[src*="/sarathi-erp-"]')
	assert contrast(NAVY, plate["background-color"]) >= 4.5
