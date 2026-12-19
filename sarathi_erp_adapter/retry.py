# SPDX-License-Identifier: GPL-3.0-only
"""The retry schedule for outbox delivery (story P4-04, architecture section 6.2 steps 4 and 5). Pure: no Frappe.

After the nth failed attempt the next try is 1, 5, 15 and 60 minutes later, then every 6 hours; the 10th failure makes the row Dead
(it waits for support, story P4-05). Sent rows older than 90 days are deleted; nothing else ever is.
"""

from datetime import datetime, timedelta

DELAYS_MINUTES = (1, 5, 15, 60)
LATER_DELAY = timedelta(hours=6)
MAX_ATTEMPTS = 10
SENT_KEEP_DAYS = 90


def delay_after(failures: int) -> timedelta:
	"""Wait before the next try once `failures` attempts have failed (1 or more)."""
	if failures < 1:
		raise ValueError("failures starts at 1")
	return timedelta(minutes=DELAYS_MINUTES[failures - 1]) if failures <= len(DELAYS_MINUTES) else LATER_DELAY


def after_failure(failures: int, now: datetime) -> tuple[str, datetime | None]:
	"""(status, next_attempt_at) for a row whose `failures`-th attempt just failed."""
	if failures >= MAX_ATTEMPTS:
		return "Dead", None
	return "Failed", now + delay_after(failures)


def cleanup_cutoff(now: datetime) -> datetime:
	return now - timedelta(days=SENT_KEEP_DAYS)
