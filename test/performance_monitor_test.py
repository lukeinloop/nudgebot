import asyncio
import smtplib
import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from discord import app_commands

from bot.admin_tools import (
    PerformanceMonitor,
    PerformanceTools,
    build_performance_text,
    send_alert_email,
)
from bot.bot import NudgeBot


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


def make_bot(monitor):
    bot = NudgeBot(intents=discord.Intents.none())
    bot.monitor = monitor
    return bot


class TestPerformanceText(unittest.TestCase):
    def setUp(self):
        self.monitor = PerformanceMonitor("", send_alert_email)
        self.monitor.started_at = datetime(2026, 12, 11, 10, 0, tzinfo=timezone.utc)
        self.bot = make_bot(self.monitor)
        self.now = datetime(2026, 12, 11, 12, 15, tzinfo=timezone.utc)

    def test_shows_uptime_and_counts(self):
        self.monitor.commands_run = 12
        text = build_performance_text(self.bot, now=self.now)

        self.assertIn("Uptime: 2h 15m", text)
        self.assertIn("Commands run: 12", text)
        self.assertIn("Errors: 0", text)
        self.assertIn("No errors logged.", text)

    def test_shows_newest_log_entries_first(self):
        self.monitor.send_error_announcement(ValueError("old"), "/courses", now=0)
        self.monitor.send_error_announcement(ValueError("new"), "/assignments", now=10)
        text = build_performance_text(self.bot, now=self.now)

        self.assertIn("Errors: 2", text)
        self.assertLess(text.index("new"), text.index("old"))

    def test_alerts_off_without_email(self):
        text = build_performance_text(self.bot, now=self.now)
        self.assertIn("Email alerts: off", text)


class TestPerformanceTools(unittest.TestCase):
    def setUp(self):
        self.sent = MagicMock()
        self.monitor = PerformanceMonitor("host@example.com", self.sent)
        self.bot = make_bot(self.monitor)
        self.tools = PerformanceTools(self.bot)

        self.interaction = MagicMock()
        self.interaction.user = "Jay Dog"
        self.interaction.command.name = "courses"
        self.interaction.response.is_done.return_value = True
        self.interaction.response.send_message = AsyncMock()
        self.interaction.response.defer = AsyncMock()
        self.interaction.followup.send = AsyncMock()

    def test_registers_admin_only_command(self):
        command = self.bot.tree.get_command("performance")

        self.assertIsNotNone(command)
        self.assertIsNotNone(command.default_permissions)
        self.assertTrue(command.default_permissions.manage_guild)

    def test_registers_error_handler_and_counter(self):
        self.assertEqual(self.bot.tree.on_error, self.tools.on_app_command_error)

        asyncio.run(self.tools.on_app_command_completion(self.interaction, MagicMock()))
        self.assertEqual(self.monitor.commands_run, 1)

    def test_plain_report_sends_no_email(self):
        asyncio.run(self.tools.performance(self.interaction, test_alert=False))

        self.sent.assert_not_called()
        self.interaction.response.send_message.assert_awaited_once()

    def test_test_alert_is_emailed_and_reported(self):
        asyncio.run(self.tools.performance(self.interaction, test_alert=True))

        self.sent.assert_called_once()
        self.assertIn("test alert requested by Jay Dog", self.sent.call_args[0][1])
        reply = self.interaction.followup.send.call_args[0][0]
        self.assertIn("Test alert emailed.", reply)
        self.assertIn("SENT RuntimeError in /performance test_alert", reply)

    def test_second_test_alert_is_held_by_cooldown(self):
        asyncio.run(self.tools.performance(self.interaction, test_alert=True))
        asyncio.run(self.tools.performance(self.interaction, test_alert=True))

        self.sent.assert_called_once()
        reply = self.interaction.followup.send.call_args[0][0]
        self.assertIn("was not emailed", reply)
        self.assertIn("SUPPRESSED", reply)

    def test_crash_is_reported_and_user_told(self):
        command = MagicMock()
        command.name = "courses"
        error = app_commands.CommandInvokeError(command, ValueError("boom"))

        asyncio.run(self.tools.on_app_command_error(self.interaction, error))

        self.assertEqual(self.monitor.error_count, 1)
        self.assertIn("ValueError in /courses", self.sent.call_args[0][1])
        message = self.interaction.followup.send.call_args[0][0]
        self.assertIn("host has been notified", message)

    def test_permission_problem_is_not_reported(self):
        error = app_commands.CheckFailure("not allowed")

        asyncio.run(self.tools.on_app_command_error(self.interaction, error))

        self.assertEqual(self.monitor.error_count, 0)
        self.sent.assert_not_called()
        message = self.interaction.followup.send.call_args[0][0]
        self.assertIn("permission", message)


class TestLogCap(unittest.TestCase):
    def test_log_is_capped(self):
        monitor = PerformanceMonitor("host@example.com", MagicMock(), alert_cooldown=0)
        for i in range(1005):
            monitor.send_error_announcement(ValueError(str(i)), "/courses", now=i)

        self.assertEqual(len(monitor.log), 1000)
        self.assertEqual(monitor.error_count, 1005)


class TestAlertEmailSender(unittest.TestCase):
    settings = {
        "SMTP_HOST": "smtp-relay.example.com",
        "SMTP_USER": "12345@smtp.example.com",
        "SMTP_PASSWORD": "not-a-real-key",
    }

    def send(self, extra, smtp_error=None):
        with patch.dict("os.environ", {**self.settings, **extra}, clear=True), patch(
            "bot.admin_tools.smtplib.SMTP"
        ) as smtp_class:
            smtp = smtp_class.return_value.__enter__.return_value
            if smtp_error is not None:
                smtp.login.side_effect = smtp_error
            send_alert_email("host@example.com", "body")
        return smtp, smtp.send_message.call_args[0][0]

    def test_missing_settings_raise(self):
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaises(RuntimeError):
                send_alert_email("host@example.com", "body")

    def test_uses_smtp_from_when_set(self):
        smtp, message = self.send({"SMTP_FROM": "nudgebot.alerts@example.com"})

        smtp.starttls.assert_called_once()
        smtp.login.assert_called_once_with("12345@smtp.example.com", "not-a-real-key")
        self.assertEqual(message["From"], "nudgebot.alerts@example.com")
        self.assertEqual(message["To"], "host@example.com")

    def test_falls_back_to_smtp_user(self):
        _, message = self.send({})

        self.assertEqual(message["From"], "12345@smtp.example.com")

    def test_failed_login_gives_clear_error(self):
        bad_login = smtplib.SMTPAuthenticationError(535, b"bad credentials")

        with self.assertRaises(RuntimeError) as caught:
            self.send({}, smtp_error=bad_login)

        self.assertIn("email login failed", str(caught.exception))
        self.assertNotIn("not-a-real-key", str(caught.exception))

    def test_bad_port_gives_clear_error(self):
        with self.assertRaises(RuntimeError) as caught:
            self.send({"SMTP_PORT": "abc"})

        self.assertIn("SMTP_PORT", str(caught.exception))

    def test_failed_login_is_logged_not_raised(self):
        def bad_send(to, body):
            raise RuntimeError("email login failed, check SMTP_USER and SMTP_PASSWORD")

        monitor = PerformanceMonitor("host@example.com", bad_send)
        sent = monitor.send_error_announcement(ValueError("boom"), "/courses", now=0)

        self.assertFalse(sent)
        self.assertIn("EMAIL FAILED (RuntimeError: email login failed", monitor.log[0])


if __name__ == "__main__":
    unittest.main()
