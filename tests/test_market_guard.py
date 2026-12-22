import unittest
from datetime import datetime, timedelta, timezone

import main


def candle(open_, high, low, close):
    return {"open": open_, "high": high, "low": low, "close": close}


class EntryTimingTests(unittest.TestCase):
    def test_m5_requires_closed_break_of_previous_three_bars(self):
        bars = [candle(100.0, 101.0, 99.0, 100.2) for _ in range(12)]
        bars[-1] = candle(100.5, 102.2, 100.4, 102.0)
        self.assertTrue(main.m5_micro_confirmation(bars, "BUY", setup_level=101.5))
        self.assertFalse(main.m5_micro_confirmation(bars, "BUY", setup_level=102.1))

        bars[-1] = candle(100.5, 101.1, 100.2, 100.9)
        self.assertFalse(main.m5_micro_confirmation(bars, "BUY"))

    def test_m15_breakout_retest_requires_reclaim_close(self):
        bars = [candle(100.0, 101.0, 99.0, 100.4) for _ in range(40)]
        bars[-2] = candle(100.5, 103.0, 100.3, 102.5)  # breakout above 101
        bars[-1] = candle(101.2, 102.0, 100.9, 101.8)  # retest and reclaim
        result = main.m15_entry_setup(bars, "BUY", 1.0)
        self.assertTrue(result["confirmed"])
        self.assertEqual(result["kind"], "BREAKOUT_RETEST")
        self.assertAlmostEqual(result["level"], 101.0)

    def test_m15_retest_that_closes_back_under_level_is_rejected(self):
        bars = [candle(100.0, 101.0, 99.0, 100.4) for _ in range(40)]
        bars[-2] = candle(100.5, 103.0, 100.3, 102.5)
        bars[-1] = candle(101.2, 102.0, 100.7, 100.9)
        result = main.m15_entry_setup(bars, "BUY", 1.0)
        self.assertFalse(result["confirmed"])


class ProfitSpaceTests(unittest.TestCase):
    def _h1_with_pivot(self, pivot_high):
        bars = [candle(100.0, 101.0, 99.0, 100.2) for _ in range(100)]
        bars[80] = candle(101.0, pivot_high, 100.0, 101.5)
        return bars

    def _m15_bars(self):
        return [candle(101.0, 101.5, 100.5, 101.2) for _ in range(40)]

    def test_trade_levels_require_room_to_next_h1_resistance(self):
        good = main.evaluate_trade_levels(
            self._m15_bars(), self._h1_with_pivot(110.0),
            "BUY", entry=102.0, spread=0.05, volatility=1.0
        )
        self.assertTrue(good["ok"])
        self.assertGreater(good["room_r"], 1.8)
        self.assertGreater(good["tp2"], good["tp1"])
        self.assertLess(good["tp2"], good["opposing_level"])

        poor = main.evaluate_trade_levels(
            self._m15_bars(), self._h1_with_pivot(104.4),
            "BUY", entry=102.0, spread=0.05, volatility=1.0
        )
        self.assertFalse(poor["ok"])
        self.assertIn("พื้นที่ถึงแนวต้าน", poor["reason"])

    def test_excessive_spread_blocks_new_entry(self):
        result = main.evaluate_trade_levels(
            self._m15_bars(), self._h1_with_pivot(110.0),
            "BUY", entry=102.0, spread=0.20, volatility=1.0
        )
        self.assertFalse(result["ok"])
        self.assertIn("Spread สูง", result["reason"])


class NewsGuardTests(unittest.TestCase):
    def test_existing_news_quiet_window_boundaries_are_unchanged(self):
        now = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
        self.assertTrue(main.is_in_news_quiet_window(now, now - timedelta(minutes=15)))
        self.assertTrue(main.is_in_news_quiet_window(now, now + timedelta(minutes=30)))
        self.assertFalse(main.is_in_news_quiet_window(now, now - timedelta(minutes=16)))
        self.assertFalse(main.is_in_news_quiet_window(now, now + timedelta(minutes=31)))

    def test_pending_plan_does_not_activate_during_news_blackout(self):
        now = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
        plan = {
            "symbol": "XAUUSD", "side": "BUY", "status": "PENDING",
            "entry": 100.0, "sl": 98.0, "tp1": 103.0, "tp2": 104.0,
            "expires_at": (now + timedelta(hours=1)).isoformat(),
            "tp1_hit": False,
        }
        quote = {"_bid": 99.9, "_ask": 100.0}
        alerts = main.monitor_plan(plan, quote, now, [], allow_new_entries=False)
        self.assertEqual(plan["status"], "PENDING")
        self.assertEqual(alerts, [])


if __name__ == "__main__":
    unittest.main()
