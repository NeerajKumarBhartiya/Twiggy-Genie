"""Exercise the simulation without sleeping or changing the system clock."""

import unittest
from datetime import UTC, datetime, timedelta, timezone

from backend.commerce.lifecycle import Progress, progress

START = datetime(2026, 12, 23, 23, 59, 55, tzinfo=UTC)


def after(seconds):
    return START + timedelta(seconds=seconds)


class LifecycleTests(unittest.TestCase):
    def test_initial(self):
        self.assertEqual(progress(START, START), Progress("PLACED", True, after(15)))

    def test_transitions(self):
        for second, previous, expected in (
            (15, "PLACED", "ACCEPTED"),
            (60, "ACCEPTED", "PREPARING"),
            (120, "PREPARING", "OUT_FOR_DELIVERY"),
            (180, "OUT_FOR_DELIVERY", "DELIVERED"),
        ):
            with self.subTest(second=second):
                before = progress(START, after(second) - timedelta(microseconds=1))
                self.assertEqual(before.status, previous)
                self.assertEqual(before.next_change_at, after(second))
                self.assertEqual(progress(START, after(second)).status, expected)

    def test_restart_without_polling(self):
        self.assertEqual(
            progress(START, after(150)), Progress("OUT_FOR_DELIVERY", False, after(180))
        )
        self.assertEqual(
            progress(START, after(86400)), Progress("DELIVERED", False, None)
        )

    def test_cancellation_window(self):
        for second in (0, 15, 59.999999):
            self.assertTrue(progress(START, after(second)).cancellable)
            self.assertEqual(
                progress(START, after(300), cancelled_at=after(second)),
                Progress("CANCELLED", False, None),
            )

    def test_late_cancellation(self):
        for second in (60, 120, 180, 301):
            self.assertFalse(progress(START, after(second)).cancellable)
            with self.assertRaises(ValueError):
                progress(START, after(400), cancelled_at=after(second))

    def test_invalid_times(self):
        with self.assertRaises(ValueError):
            progress(START, after(-1))
        for second in (-1, 12):
            with self.assertRaises(ValueError):
                progress(START, after(10), cancelled_at=after(second))

    def test_timezone_required(self):
        naive = START.replace(tzinfo=None)
        for start, now, stopped in (
            (naive, START, None),
            (START, naive, None),
            (START, START, naive),
        ):
            with self.assertRaises(ValueError):
                progress(start, now, cancelled_at=stopped)

    def test_equivalent_instants(self):
        india = timezone(timedelta(hours=5, minutes=30))
        self.assertEqual(
            progress(START.astimezone(india), after(60)),
            progress(START, after(60).astimezone(india)),
        )
