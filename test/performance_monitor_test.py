import asyncio
import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from discord import app_commands

from bot.bot import (
    NudgeBot,
    PerformanceMonitor,
    build_performance_text,
    client,
    on_app_command_error,
    performance,
    send_alert_email,
)


class TestSendErrorAnnouncement(unittest.TestCase):
    def setUp(self):
        self.email = MagicMock()
        self.monitor = PerformanceMonitor(
            "host@example.com", self.email, alert_cooldown=600
        )

    def test_correct_email_has_details(self):
        sent = self.monitor.send_error_announcement(
            RuntimeError("Canvas timed out"), "/courses", now=0
        )

        self.assertTrue(sent)
        self.email.assert_called_once()
        to, body = self.email.call_args[0]
        self.assertEqual(to, "host@example.com")
        self.assertIn("RuntimeError", body)
        self.assertIn("/courses", body)
        self.assertIn("1970-01-01T00:00:00", body)
        self.assertIn("Canvas timed out", body)

    def test_incorrect_no_duplicate_within_cooldown(self):
        self.monitor.send_error_announcement(RuntimeError(), "/courses", now=0)
        sent = self.monitor.send_error_announcement(RuntimeError(), "/courses", now=60)

        self.assertFalse(sent)
        self.assertEqual(self.email.call_count, 1)

    def test_boundary_one_second_before_cooldown_ends(self):
        self.monitor.send_error_announcement(RuntimeError(), "/courses", now=0)
        self.monitor.send_error_announcement(RuntimeError(), "/courses", now=599)

        self.assertEqual(self.email.call_count, 1)

    def test_boundary_exactly_when_cooldown_ends(self):
        self.monitor.send_error_announcement(RuntimeError(), "/courses", now=0)
        self.monitor.send_error_announcement(RuntimeError(), "/courses", now=600)

        self.assertEqual(self.email.call_count, 2)

    def test_edge_server_down_is_logged(self):
        self.email.side_effect = ConnectionError("SMTP unreachable")

        sent = self.monitor.send_error_announcement(RuntimeError(), "/courses", now=0)

        self.assertFalse(sent)
        self.assertEqual(len(self.monitor.log), 1)
        self.assertIn("EMAIL FAILED", self.monitor.log[0])
        self.assertIn("/courses", self.monitor.log[0])

    def test_suppressed_errors_are_still_logged(self):
        self.monitor.send_error_announcement(RuntimeError(), "/courses", now=0)
        self.monitor.send_error_announcement(RuntimeError(), "/courses", now=60)

        self.assertEqual(self.monitor.error_count, 2)
        self.assertEqual(len(self.monitor.log), 2)
        self.assertIn("SUPPRESSED", self.monitor.log[1])

    def test_different_sources_alert_independently(self):
        self.monitor.send_error_announcement(RuntimeError(), "/courses", now=0)
        self.monitor.send_error_announcement(RuntimeError(), "/assignments", now=60)

        self.assertEqual(self.email.call_count, 2)

    def test_failed_email_does_not_start_cooldown(self):
        self.email.side_effect = [ConnectionError(), None]

        self.monitor.send_error_announcement(RuntimeError(), "/courses", now=0)
        sent = self.monitor.send_error_announcement(RuntimeError(), "/courses", now=60)

        self.assertTrue(sent)
        self.assertEqual(self.email.call_count, 2)


class TestPerformanceText(unittest.TestCase):
    def setUp(self):
        self.bot = NudgeBot(intents=discord.Intents.none())
        self.bot.monitor = PerformanceMonitor("", send_alert_email)
        self.bot.started_at = datetime(2026, 12, 11, 10, 0, tzinfo=timezone.utc)
        self.now = datetime(2026, 12, 11, 12, 15, tzinfo=timezone.utc)

    def test_shows_uptime_and_counts(self):
        self.bot.commands_run = 12
        text = build_performance_text(self.bot, now=self.now)

        self.assertIn("Uptime: 2h 15m", text)
        self.assertIn("Commands run: 12", text)
        self.assertIn("Errors: 0", text)
        self.assertIn("No errors logged.", text)

    def test_shows_newest_log_entries_first(self):
        self.bot.monitor.send_error_announcement(ValueError("old"), "/courses", now=0)
        self.bot.monitor.send_error_announcement(ValueError("new"), "/assignments", now=10)
        text = build_performance_text(self.bot, now=self.now)

        self.assertIn("Errors: 2", text)
        self.assertLess(text.index("new"), text.index("old"))

    def test_alerts_off_without_email(self):
        text = build_performance_text(self.bot, now=self.now)
        self.assertIn("Email alerts: off", text)


class TestErrorHandler(unittest.TestCase):
    def setUp(self):
        self.sent = MagicMock()
        self.monitor = PerformanceMonitor("host@example.com", self.sent)

        self.interaction = MagicMock()
        self.interaction.command.name = "courses"
        self.interaction.response.is_done.return_value = True
        self.interaction.followup.send = AsyncMock()

    def run_handler(self, error):
        with patch.object(client, "monitor", self.monitor):
            asyncio.run(on_app_command_error(self.interaction, error))

    def test_crash_is_reported_and_user_told(self):
        command = MagicMock()
        command.name = "courses"
        error = app_commands.CommandInvokeError(command, ValueError("boom"))

        self.run_handler(error)

        self.assertEqual(self.monitor.error_count, 1)
        self.sent.assert_called_once()
        self.assertIn("ValueError in /courses", self.sent.call_args[0][1])
        message = self.interaction.followup.send.call_args[0][0]
        self.assertIn("host has been notified", message)

    def test_permission_problem_is_not_reported(self):
        self.run_handler(app_commands.CheckFailure("not allowed"))

        self.assertEqual(self.monitor.error_count, 0)
        self.sent.assert_not_called()
        message = self.interaction.followup.send.call_args[0][0]
        self.assertIn("permission", message)


class TestAlertEmail(unittest.TestCase):
    def test_missing_settings_raise(self):
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaises(RuntimeError):
                send_alert_email("host@example.com", "body")

    def test_log_is_capped(self):
        monitor = PerformanceMonitor("host@example.com", MagicMock(), alert_cooldown=0)
        for i in range(1005):
            monitor.send_error_announcement(ValueError(str(i)), "/courses", now=i)

        self.assertEqual(len(monitor.log), 1000)
        self.assertEqual(monitor.error_count, 1005)


class TestPerformanceTestAlert(unittest.TestCase):
    def setUp(self):
        self.sent = MagicMock()
        self.monitor = PerformanceMonitor("host@example.com", self.sent)

        self.interaction = MagicMock()
        self.interaction.user = "Jay Dog"
        self.interaction.response.send_message = AsyncMock()
        self.interaction.response.defer = AsyncMock()
        self.interaction.followup.send = AsyncMock()

    def run_command(self, test_alert):
        with patch.object(client, "monitor", self.monitor):
            asyncio.run(performance.callback(self.interaction, test_alert=test_alert))

    def test_plain_report_sends_no_email(self):
        self.run_command(False)

        self.sent.assert_not_called()
        self.interaction.response.send_message.assert_awaited_once()

    def test_test_alert_is_emailed_and_reported(self):
        self.run_command(True)

        self.sent.assert_called_once()
        self.assertIn("test alert requested by Jay Dog", self.sent.call_args[0][1])
        reply = self.interaction.followup.send.call_args[0][0]
        self.assertIn("Test alert emailed.", reply)
        self.assertIn("SENT RuntimeError in /performance test_alert", reply)

    def test_second_test_alert_is_held_by_cooldown(self):
        self.run_command(True)
        self.run_command(True)

        self.sent.assert_called_once()
        reply = self.interaction.followup.send.call_args[0][0]
        self.assertIn("was not emailed", reply)
        self.assertIn("SUPPRESSED", reply)


class TestAlertEmailSender(unittest.TestCase):
    settings = {
        "SMTP_HOST": "smtp-relay.example.com",
        "SMTP_USER": "12345@smtp.example.com",
        "SMTP_PASSWORD": "not-a-real-key",
    }

    def send(self, extra):
        with patch.dict("os.environ", {**self.settings, **extra}, clear=True), \
                patch("bot.bot.smtplib.SMTP") as smtp_class:
            send_alert_email("host@example.com", "body")
        smtp = smtp_class.return_value.__enter__.return_value
        return smtp, smtp.send_message.call_args[0][0]

    def test_uses_smtp_from_when_set(self):
        smtp, message = self.send({"SMTP_FROM": "nudgebot.alerts@example.com"})

        smtp.starttls.assert_called_once()
        smtp.login.assert_called_once_with("12345@smtp.example.com", "not-a-real-key")
        self.assertEqual(message["From"], "nudgebot.alerts@example.com")
        self.assertEqual(message["To"], "host@example.com")

    def test_falls_back_to_smtp_user(self):
        _, message = self.send({})

        self.assertEqual(message["From"], "12345@smtp.example.com")


if __name__ == "__main__":
    unittest.main()
