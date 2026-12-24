import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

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


class MonitoringWindowTests(unittest.TestCase):
    def test_final_1700_status_slot_allows_delayed_summary_but_not_new_entries(self):
        self.assertTrue(main.is_final_status_slot(datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc)))  # 17:00 ICT
        self.assertTrue(main.is_final_status_slot(datetime(2026, 12, 22, 10, 10, tzinfo=timezone.utc)))  # delayed 17:10 ICT
        self.assertFalse(main.is_final_status_slot(datetime(2026, 12, 22, 10, 15, tzinfo=timezone.utc)))  # 17:15 ICT
        self.assertFalse(main.is_final_status_slot(datetime(2026, 12, 22, 9, 55, tzinfo=timezone.utc)))  # 16:55 ICT
        self.assertFalse(main.is_final_status_slot(datetime(2026, 12, 26, 10, 0, tzinfo=timezone.utc)))  # Saturday

    def test_weekday_entry_window_is_0900_to_before_1700_bangkok(self):
        self.assertTrue(main.is_entry_window(datetime(2026, 12, 22, 2, 0, tzinfo=timezone.utc)))  # 09:00 ICT
        self.assertTrue(main.is_entry_window(datetime(2026, 12, 22, 9, 55, tzinfo=timezone.utc)))  # 16:55 ICT
        self.assertFalse(main.is_entry_window(datetime(2026, 12, 22, 1, 59, tzinfo=timezone.utc)))  # 08:59 ICT
        self.assertFalse(main.is_entry_window(datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc)))  # 17:00 ICT

    def test_weekends_are_not_entry_days(self):
        self.assertFalse(main.is_entry_window(datetime(2026, 12, 26, 3, 0, tzinfo=timezone.utc)))  # Saturday ICT

    def test_full_analysis_uses_15_minute_boundaries(self):
        self.assertTrue(main.is_analysis_cycle(datetime(2026, 12, 22, 2, 15, tzinfo=timezone.utc)))
        self.assertTrue(main.is_analysis_cycle(datetime(2026, 12, 22, 2, 30, tzinfo=timezone.utc)))
        self.assertFalse(main.is_analysis_cycle(datetime(2026, 12, 22, 2, 10, tzinfo=timezone.utc)))

    def test_late_workflow_run_still_analyzes_current_unprocessed_slot(self):
        late_in_slot = datetime(2026, 12, 22, 2, 20, tzinfo=timezone.utc)
        self.assertTrue(main.should_run_analysis(late_in_slot, None))
        self.assertTrue(main.should_run_analysis(late_in_slot, "2026-12-22 09:00"))
        self.assertFalse(main.should_run_analysis(late_in_slot, "2026-12-22 09:15"))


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


class NotificationHistoryTests(unittest.TestCase):
    def _signal_event(self):
        result = {
            "symbol": "XAUUSD", "side": "BUY",
            "entry": 3600.0, "sl": 3590.0, "tp1": 3615.0, "tp2": 3622.0,
            "price": 3600.2, "spread": 0.1, "spread_atr": 0.05,
            "chase_atr": 0.12, "m15_setup_type": "BREAKOUT_RETEST",
            "m15_setup_level": 3599.0, "m5_confirmed": True,
            "opposing_level": 3630.0, "room_r": 3.0, "stop_atr": 1.2,
            "quote_time": "2026-12-22T10:00:00+00:00",
            "entry_bar_time": "2026-12-22T09:45:00+00:00",
            "m5_bar_time": "2026-12-22T09:55:00+00:00",
            "source": "test-feed",
        }
        return {
            "type": "ENTRY_SIGNAL", "alert_key": "stable-test-key",
            "symbol": "XAUUSD", "side": "BUY", "result": result,
        }

    def test_no_events_means_no_discord_message_or_history_write(self):
        state = {"notification_history": [], "signal_log": []}
        now = datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc)
        with patch("main.send_discord") as sender, patch("main.save_state") as saver:
            outcome = main.dispatch_notifications([], [], state, now)
        self.assertIsNone(outcome)
        sender.assert_not_called()
        saver.assert_not_called()
        self.assertEqual(state["notification_history"], [])

    def test_history_is_written_only_after_discord_accepts_message(self):
        state = {"notification_history": [], "signal_log": []}
        now = datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc)
        delivery = {"http_statuses": [204], "chunks_sent": 1}
        with patch("main.send_discord", return_value=delivery), patch("main.save_state") as saver:
            outcome = main.dispatch_notifications(
                ["🆕 XAUUSD สร้างแผน BUY ใหม่: Entry 3600, SL 3590, TP1 3615, TP2 3622 — รอราคาแตะ"],
                [self._signal_event()], state, now
            )
        self.assertIsNotNone(outcome)
        saver.assert_called_once_with(state)
        self.assertEqual(len(state["notification_history"]), 1)
        record = state["notification_history"][0]
        self.assertEqual(record["type"], "ENTRY_SIGNAL")
        self.assertEqual(record["alert_key"], "stable-test-key")
        self.assertEqual(record["delivery"], delivery)
        self.assertEqual(record["details"]["entry"], 3600.0)
        self.assertEqual(state["signal_log"][0]["status"], "CONFIRMED_SENT")

    def test_failed_discord_delivery_does_not_write_sent_history(self):
        state = {"notification_history": [], "signal_log": []}
        now = datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc)
        with patch("main.send_discord", side_effect=main.DataError("Discord unavailable")), patch("main.save_state") as saver:
            with self.assertRaises(main.DataError):
                main.dispatch_notifications(["new confirmed setup"], [self._signal_event()], state, now)
        saver.assert_not_called()
        self.assertEqual(state["notification_history"], [])
        self.assertEqual(state["signal_log"], [])

    def test_limit_idea_notification_is_labeled_high_risk_and_persisted_after_delivery(self):
        state = {"notification_history": [], "signal_log": []}
        now = datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc)
        event = {
            "type": "LIMIT_IDEA", "alert_key": "limit-key-1",
            "symbol": "XAUUSD", "side": "BUY",
            "result": {
                "symbol": "XAUUSD", "side": "BUY", "entry": 3600.0,
                "sl": 3590.0, "tp1": 3615.0, "tp2": 3622.0,
                "price": 3605.0, "distance_atr": 0.5,
                "reason": "EMA20 pullback", "opposing_level": 3630.0,
                "room_r": 3.0, "m15_bar_time": "2026-12-22T09:45:00+00:00",
                "source": "test-feed",
            },
        }
        delivery = {"http_statuses": [204], "chunks_sent": 1}
        with patch("main.send_discord", return_value=delivery) as sender, patch("main.save_state") as saver:
            outcome = main.dispatch_notifications([], [], state, now, [event])
        self.assertIsNotNone(outcome)
        sender.assert_called_once()
        self.assertIn("LIMIT IDEA", sender.call_args.args[0])
        self.assertIn("ความเสี่ยงสูงกว่า Real-time", sender.call_args.args[0])
        self.assertIn("ไม่ได้ส่ง Pending Order", sender.call_args.args[0])
        saver.assert_called_once_with(state)
        self.assertEqual(state["notification_history"][0]["type"], "LIMIT_IDEA")
        self.assertEqual(state["signal_log"][0]["status"], "LIMIT_IDEA_SENT")

    def test_failed_limit_idea_delivery_does_not_record_sent_history(self):
        state = {"notification_history": [], "signal_log": []}
        now = datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc)
        event = {
            "type": "LIMIT_IDEA", "alert_key": "limit-key-fail",
            "symbol": "BTCUSD", "side": "SELL",
            "result": {"symbol": "BTCUSD", "side": "SELL", "entry": 100.0,
                       "sl": 102.0, "tp1": 97.0, "tp2": 95.0,
                       "distance_atr": 0.4, "room_r": 2.0},
        }
        with patch("main.send_discord", side_effect=main.DataError("Discord unavailable")), patch("main.save_state") as saver:
            with self.assertRaises(main.DataError):
                main.dispatch_notifications([], [], state, now, [event])
        saver.assert_not_called()
        self.assertEqual(state["notification_history"], [])
        self.assertEqual(state["signal_log"], [])

    def test_limit_idea_key_is_stable_for_same_level_and_changes_when_level_changes(self):
        idea = {"symbol": "XAUUSD", "side": "BUY", "entry": 3600.0,
                "m15_bar_time": "2026-12-22T09:45:00+00:00"}
        first = main.limit_idea_alert_key(idea)
        self.assertEqual(first, main.limit_idea_alert_key(dict(idea)))
        changed = dict(idea, entry=3601.0)
        self.assertNotEqual(first, main.limit_idea_alert_key(changed))

    def test_signal_key_changes_when_new_m5_confirmation_bar_appears(self):
        event = self._signal_event()
        first = main.signal_alert_key(event["result"])
        changed = dict(event["result"])
        changed["m5_bar_time"] = "2026-12-22T10:00:00+00:00"
        self.assertNotEqual(first, main.signal_alert_key(changed))
        self.assertEqual(first, main.signal_alert_key(event["result"]))


class ScanCheckpointTests(unittest.TestCase):
    def test_checkpoint_persists_once_per_half_hour_and_keeps_wait_reasons(self):
        state = {}
        first = datetime(2026, 12, 23, 2, 5, tzinfo=timezone.utc)  # 09:05 ICT
        result = {
            "symbol": "XAUUSD", "side": None, "price": 3600.5,
            "trend": "BUY", "setup": "SIDEWAYS", "rsi": 51.0,
            "no_entry_reasons": ["H4/H1 ยังไม่สอดคล้อง"],
        }
        with patch("main.save_state") as saver:
            self.assertTrue(main.record_scan_checkpoint(state, [result], [], first))
            self.assertFalse(main.record_scan_checkpoint(
                state, [dict(result, price=3601.0)], [], first + timedelta(minutes=10)
            ))
            self.assertTrue(main.record_scan_checkpoint(
                state, [dict(result, price=3602.0)], [], first + timedelta(minutes=30)
            ))

        self.assertEqual(saver.call_count, 2)
        self.assertEqual(state["last_scan_checkpoint"], "2026-12-23 09:30")
        self.assertEqual(state["last_scan_summary"][0]["status"], "WAIT")
        self.assertIn("H4/H1", state["last_scan_summary"][0]["reasons"][0])

    def test_checkpoint_records_data_errors_without_faking_a_signal(self):
        state = {}
        now = datetime(2026, 12, 23, 3, 0, tzinfo=timezone.utc)
        result = {"symbol": "BTCUSD", "data_error": "quote stale"}
        with patch("main.save_state") as saver:
            saved = main.record_scan_checkpoint(state, [result], ["BTCUSD: quote stale"], now)
        self.assertTrue(saved)
        saver.assert_called_once_with(state)
        self.assertEqual(state["last_scan_summary"][0]["status"], "DATA_ERROR")
        self.assertEqual(state["last_scan_summary"][0]["reason"], "quote stale")
        self.assertEqual(state["last_scan_errors"], ["BTCUSD: quote stale"])


class DiscordSmokeTestTests(unittest.TestCase):
    def test_discord_smoke_test_uses_transport_without_creating_trade_state(self):
        with patch("main.now_utc", return_value=datetime(2026, 12, 23, 11, 0, tzinfo=timezone.utc)):
            with patch("main.send_discord", return_value={"http_statuses": [204], "chunks_sent": 1}) as sender:
                main.discord_smoke_test()
        sender.assert_called_once()
        message = sender.call_args.args[0]
        self.assertIn("ทดสอบระบบส่ง Discord", message)
        self.assertIn("ไม่ใช่สัญญาณเข้าเทรด", message)
        self.assertNotIn("Entry:", message)


class CycleOrchestrationTests(unittest.TestCase):
    def test_active_plan_is_monitored_after_1700_without_new_analysis(self):
        now = datetime(2026, 12, 22, 10, 5, tzinfo=timezone.utc)  # 17:05 Bangkok
        plan = {
            "symbol": "XAUUSD", "side": "BUY", "status": "ACTIVE",
            "entry": 100.0, "sl": 98.0, "tp1": 103.0, "tp2": 105.0,
            "tp1_hit": False,
        }
        state = {
            "plans": {"XAUUSD": plan}, "daily_counts": {},
            "trade_history": [], "signal_log": [], "notification_history": [],
        }
        quote = {"_bid": 97.5, "_ask": 97.6}
        with patch("main.now_utc", return_value=now), \
             patch("main.load_state", return_value=state), \
             patch("main.quote", return_value=quote) as quote_fn, \
             patch("main.dispatch_notifications") as dispatch, \
             patch("main.analyze") as analyze_fn:
            main.main()
        quote_fn.assert_called_once_with("XAUUSD")
        analyze_fn.assert_not_called()
        dispatch.assert_called_once()
        self.assertEqual(plan["status"], "SL_HIT")
        self.assertEqual(state["cooldown_until"], (now + timedelta(minutes=15)).isoformat())

    def test_cooldown_blocks_analysis_even_when_15_minute_boundary_arrives(self):
        now = datetime(2026, 12, 22, 2, 15, tzinfo=timezone.utc)  # 09:15 Bangkok
        state = {
            "plans": {}, "daily_counts": {}, "trade_history": [],
            "signal_log": [], "notification_history": [],
            "cooldown_until": (now + timedelta(minutes=5)).isoformat(),
        }
        with patch("main.now_utc", return_value=now), \
             patch("main.load_state", return_value=state), \
             patch("main.save_state"), \
             patch("main.analyze") as analyze_fn:
            main.main()
        analyze_fn.assert_not_called()


    def test_pending_plan_can_activate_after_1700_as_existing_plan(self):
        now = datetime(2026, 12, 22, 10, 10, tzinfo=timezone.utc)  # 17:10 Bangkok
        plan = {
            "symbol": "XAUUSD", "side": "BUY", "status": "PENDING",
            "entry": 100.0, "sl": 98.0, "tp1": 103.0, "tp2": 105.0,
            "expires_at": (now + timedelta(hours=2)).isoformat(),
            "tp1_hit": False,
        }
        state = {
            "plans": {"XAUUSD": plan}, "daily_counts": {},
            "trade_history": [], "signal_log": [], "notification_history": [],
        }
        with patch("main.now_utc", return_value=now), \
             patch("main.load_state", return_value=state), \
             patch("main.quote", return_value={"_bid": 99.9, "_ask": 100.0}), \
             patch("main.upcoming_us_events", return_value=([], None)), \
             patch("main.dispatch_notifications") as dispatch, \
             patch("main.analyze") as analyze_fn:
            main.main()
        self.assertEqual(plan["status"], "ACTIVE")
        dispatch.assert_called_once()
        analyze_fn.assert_not_called()

    def test_five_minute_heartbeat_checks_quote_and_m5_without_full_analysis(self):
        now = datetime(2026, 12, 22, 2, 10, tzinfo=timezone.utc)  # 09:10 Bangkok
        state = {
            "plans": {}, "daily_counts": {}, "trade_history": [],
            "signal_log": [], "notification_history": [],
            "last_analysis_slot": "2026-12-22 09:00",
        }
        m5_bars = [candle(100+i, 102+i, 99+i, 101+i) for i in range(60)]
        with patch("main.now_utc", return_value=now), \
             patch("main.load_state", return_value=state), \
             patch("main.quote", return_value={"_bid": 159.0, "_ask": 159.2, "timestamp": now.isoformat()}) as quote_fn, \
             patch("main.candles", return_value=m5_bars) as candles_fn, \
             patch("main.analyze") as analyze_fn, \
             patch("main.save_state") as saver:
            main.main()
        self.assertEqual(quote_fn.call_count, 2)
        self.assertEqual(candles_fn.call_count, 2)
        analyze_fn.assert_not_called()
        saver.assert_not_called()



    def test_first_five_minute_tick_after_cooldown_can_restart_analysis(self):
        now = datetime(2026, 12, 22, 2, 25, tzinfo=timezone.utc)  # 09:25 Bangkok
        state = {
            "plans": {}, "daily_counts": {}, "trade_history": [],
            "signal_log": [], "notification_history": [],
            "cooldown_until": (now - timedelta(minutes=1)).isoformat(),
            "last_analysis_slot": "2026-12-22 09:00",
        }
        quote = {"_bid": 100.0, "_ask": 100.1, "timestamp": now.isoformat()}
        wait_result = {
            "symbol": "XAUUSD", "side": None, "price": 100.05,
            "trend": "SIDEWAYS", "setup": "SIDEWAYS", "rsi": 50.0,
            "no_entry_reasons": ["test wait"], "preview_reason": None,
        }
        with patch("main.now_utc", return_value=now), \
             patch("main.load_state", return_value=state), \
             patch("main.binance_btc_reference", return_value=None), \
             patch("main.upcoming_us_events", return_value=([], None)), \
             patch("main.quote", return_value=quote), \
             patch("main.analyze", return_value=wait_result) as analyze_fn, \
             patch("main.dispatch_notifications"), \
             patch("main.record_scan_checkpoint", return_value=False), \
             patch("main.save_state"):
            main.main()
        self.assertEqual(analyze_fn.call_count, 2)
        self.assertIsNone(state["cooldown_until"])


if __name__ == "__main__":
    unittest.main()
