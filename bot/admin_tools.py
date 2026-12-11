"""
NudgeBot: Canvas Integration / Discord Bot

Originally written for the CS-3203 Software Engineering class at the University of Oklahoma in Fall 2026.

Copyright 2026 Group K: Luke Sewell, Janes Le, Daniel Brown, Jordan DeJarnett, Will Craddock, Thaufinn Altaf. Not open source. All rights reserved.
"""

from __future__ import annotations

import asyncio
import os
import smtplib
import traceback
from collections import deque
from collections.abc import Callable
from datetime import datetime, timezone
from email.message import EmailMessage
from typing import TYPE_CHECKING

import discord
from discord import app_commands

if TYPE_CHECKING:
    from bot.bot import NudgeBot


class PerformanceMonitor:
    """
    Watch for errors then alert the host by email when one happens,
    being careful not to spam them with repeated alerts from the same source.

    It also keeps the basic metrics shown by /performance.

    :param host_email: Address that receives the alerts.
    :type host_email: str
    :param send_email: Function that sends an email, called as send_email(to, body).
    :type send_email: Callable[[str, str], None]
    :param alert_cooldown: Seconds before another email is sent for the same source.
    :type alert_cooldown: float
    """

    def __init__(
        self,
        host_email: str,
        send_email: Callable[[str, str], None],
        alert_cooldown: float = 600,
    ) -> None:
        self.host_email = host_email
        self.send_email = send_email
        self.alert_cooldown = alert_cooldown
        self.error_count = 0
        # capped so a flood of errors can't use up memory (CWE-770)
        self.log: deque[str] = deque(maxlen=1000)
        self._last_alert: dict[str, float] = {}

        # metrics shown by /performance
        self.started_at = datetime.now(timezone.utc)
        self.commands_run = 0

    def send_error_announcement(
        self, error: Exception, source: str, now: float | None = None
    ) -> bool:
        """
        Log an error and email the host unless the source is in its cooldown.

        A failed email is logged instead of raised, so the bot keeps running,
        and it does not start the cooldown, so the next error tries again.

        :param error: The exception that occurred.
        :type error: Exception
        :param source: Where it happened, e.g. a command name like "/courses".
        :type source: str
        :param now: Current time as a Unix timestamp (defaults to the real time).
        :type now: float | None
        :return: True if an email was sent, False otherwise.
        :rtype: bool
        """
        if now is None:
            now = datetime.now(timezone.utc).timestamp()

        self.error_count += 1
        when = datetime.fromtimestamp(now, timezone.utc).isoformat()
        details = f"{type(error).__name__} in {source} at {when}: {error}"

        last_alert = self._last_alert.get(source)
        if last_alert is not None and now - last_alert < self.alert_cooldown:
            self.log.append(f"SUPPRESSED {details}")
            return False

        try:
            self.send_email(self.host_email, f"NudgeBot error\n\n{details}")
        except Exception as e:
            self.log.append(f"EMAIL FAILED ({type(e).__name__}: {e}) {details}")
            return False

        self._last_alert[source] = now
        self.log.append(f"SENT {details}")
        return True


def send_alert_email(to: str, body: str) -> None:
    """
    Email an alert using the SMTP settings in the environment.

    Needs SMTP_HOST, SMTP_USER and SMTP_PASSWORD (SMTP_PORT defaults to 587).
    SMTP_FROM sets the sender address when the SMTP login is not an email
    address (for example with Brevo); otherwise SMTP_USER is used.

    Every failure is raised as a RuntimeError with a readable reason (never
    the password), which PerformanceMonitor logs as EMAIL FAILED instead of
    crashing the bot.

    :param to: Address that receives the alert.
    :type to: str
    :param body: Text of the alert.
    :type body: str
    """
    host = os.environ.get("SMTP_HOST")
    user = os.environ.get("SMTP_USER")
    password = os.environ.get("SMTP_PASSWORD")
    if not (to and host and user and password):
        raise RuntimeError("email alerts are not configured")

    try:
        port = int(os.environ.get("SMTP_PORT", "587"))
    except ValueError as e:
        raise RuntimeError("SMTP_PORT must be a number") from e

    message = EmailMessage()
    message["Subject"] = "NudgeBot error"
    message["From"] = os.environ.get("SMTP_FROM") or user
    message["To"] = to
    message.set_content(body)

    try:
        with smtplib.SMTP(host, port, timeout=10) as smtp:
            smtp.starttls()
            smtp.login(user, password)
            smtp.send_message(message)
    except smtplib.SMTPAuthenticationError as e:
        raise RuntimeError(
            "email login failed, check SMTP_USER and SMTP_PASSWORD"
        ) from e
    except (smtplib.SMTPException, OSError) as e:
        raise RuntimeError(f"could not send the alert email: {e}") from e


def build_performance_text(bot: NudgeBot, now: datetime | None = None) -> str:
    """
    Build the message shown by /performance.

    :param bot: The running bot, which holds the performance monitor.
    :type bot: NudgeBot
    :param now: Current time (defaults to the real time).
    :type now: datetime | None
    :return: The performance report text.
    :rtype: str
    """
    if now is None:
        now = datetime.now(timezone.utc)

    monitor = bot.monitor
    minutes = int((now - monitor.started_at).total_seconds() // 60)
    hours, minutes = divmod(minutes, 60)
    # latency is NaN before the bot has connected
    latency = bot.latency * 1000 if bot.latency == bot.latency else 0.0
    alerts = "on" if monitor.host_email else "off (no ALERT_EMAIL set)"

    lines = [
        "**NudgeBot performance**",
        f"Uptime: {hours}h {minutes}m",
        f"Latency: {latency:.0f} ms",
        f"Commands run: {monitor.commands_run}",
        f"Errors: {monitor.error_count}",
        f"Email alerts: {alerts}",
        "",
        "**Recent log**",
    ]
    recent = list(monitor.log)[-5:]
    if recent:
        # keep each entry short so the reply fits in one Discord message
        lines += [f"`{entry[:300]}`" for entry in reversed(recent)]
    else:
        lines.append("No errors logged.")
    return "\n".join(lines)


class PerformanceTools:
    """
    Admin tools for watching NudgeBot's health.

    Adds the /performance command, counts finished commands, and sends every
    slash command crash to the bot's PerformanceMonitor.

    :param bot: The bot to add the tools to. Its monitor is set up in main.py.
    :type bot: NudgeBot
    """

    def __init__(self, bot: NudgeBot):
        self.bot = bot

        self.bot.tree.command(name="performance")(self.performance)
        self.bot.tree.error(self.on_app_command_error)
        self.bot.event(self.on_app_command_completion)

    @app_commands.describe(
        test_alert="Send a test alert email through the performance monitor"
    )
    @app_commands.default_permissions(manage_guild=True)
    async def performance(
        self, interaction: discord.Interaction, test_alert: bool = False
    ) -> None:
        """
        Show NudgeBot's uptime, usage and recent errors.

        With test_alert set, a labeled test error is passed through the
        performance monitor first, so the email alert can be checked on demand.

        :param interaction: The Discord interaction that triggered the command.
        :type interaction: discord.Interaction
        :param test_alert: Whether to send a test alert email first.
        :type test_alert: bool
        """
        if not test_alert:
            await interaction.response.send_message(
                build_performance_text(self.bot), ephemeral=True
            )
            return

        # sending email is slow, so defer the reply and keep it off the event loop
        await interaction.response.defer(ephemeral=True)
        sent = await asyncio.to_thread(
            self.bot.monitor.send_error_announcement,
            RuntimeError(f"test alert requested by {interaction.user}"),
            "/performance test_alert",
        )
        print(self.bot.monitor.log[-1])

        if sent:
            status = "Test alert emailed."
        else:
            status = "Test alert was not emailed, see the log below."
        await interaction.followup.send(
            f"{status}\n\n{build_performance_text(self.bot)}", ephemeral=True
        )

    async def on_app_command_completion(
        self,
        interaction: discord.Interaction,
        command: app_commands.Command | app_commands.ContextMenu,
    ) -> None:
        """
        Count every slash command that finishes without an error.

        :param interaction: The Discord interaction that ran the command.
        :type interaction: discord.Interaction
        :param command: The command that finished.
        :type command: app_commands.Command | app_commands.ContextMenu
        """
        self.bot.monitor.commands_run += 1

    async def on_app_command_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ) -> None:
        """
        Handle any slash command that fails.

        Crashes are passed to the PerformanceMonitor, which logs them and emails
        the host, and the user gets a short private message instead of
        "The application did not respond". Permission problems are only
        explained to the user, since they are not bugs.

        :param interaction: The Discord interaction whose command failed.
        :type interaction: discord.Interaction
        :param error: What went wrong.
        :type error: app_commands.AppCommandError
        """
        if isinstance(error, app_commands.CheckFailure):
            message = "You don't have permission to use this command."
        else:
            if isinstance(error, app_commands.CommandInvokeError):
                original: Exception = error.original
            else:
                original = error
            if interaction.command is not None:
                source = f"/{interaction.command.name}"
            else:
                source = "unknown command"

            # sending email is slow, so keep it off the bot's event loop
            await asyncio.to_thread(
                self.bot.monitor.send_error_announcement, original, source
            )
            print(self.bot.monitor.log[-1])
            traceback.print_exception(original)

            message = (
                "Something went wrong running that command. "
                "The bot's host has been notified."
            )

        try:
            if interaction.response.is_done():
                await interaction.followup.send(message, ephemeral=True)
            else:
                await interaction.response.send_message(message, ephemeral=True)
        except discord.HTTPException:
            pass
