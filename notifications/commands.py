import logging
import os
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Optional

import discord
from discord import app_commands
from discord.ext import tasks

from notifications.canvas_feed import CanvasFeed
from notifications.notifier import Notifier
from notifications.scheduler import (
    DEFAULT_LEAD_MINUTES,
    LeadTimeError,
    format_lead_time,
    parse_lead_times,
)

if TYPE_CHECKING:
    from bot.bot import NudgeBot

log = logging.getLogger("nudgebot.notifications")

DISCORD_MESSAGE_LIMIT = 2000
DEFAULT_INTERVAL_MINUTES = 5

NOT_LINKED = "You haven't linked your Canvas account yet. Use /link to get started."


def _fit(text: str) -> str:
    """Trim text to Discord's message length limit."""
    if len(text) <= DISCORD_MESSAGE_LIMIT:
        return text
    return text[: DISCORD_MESSAGE_LIMIT - 1] + "…"


def setup_notifications(client: "NudgeBot") -> "tasks.Loop[Any]":
    """
    Register the /notifications commands and create the background loop.

    The loop is returned instead of started, because discord.py loops
    must be started once the bot's event loop is running (in
    ``setup_hook``).

    :param client: The bot.
    :return: The notification loop.
    """

    # ---------- sending ----------

    async def send_dm(discord_id: int, text: str) -> bool:
        try:
            user = client.get_user(discord_id) or await client.fetch_user(discord_id)
            await user.send(_fit(text), allowed_mentions=discord.AllowedMentions.none())
            return True
        except discord.Forbidden:
            log.info("Can't DM user %s (DMs closed or bot blocked)", discord_id)
        except discord.HTTPException as e:
            log.warning("Failed to DM user %s: %s", discord_id, e)
        return False

    async def send_channel(channel_id: int, text: str, ping: bool) -> bool:
        try:
            channel = client.get_channel(channel_id) or await client.fetch_channel(
                channel_id
            )
            if not isinstance(channel, (discord.TextChannel, discord.Thread)):
                log.warning("Channel %s isn't a text channel", channel_id)
                return False
            await channel.send(
                _fit(text),
                allowed_mentions=discord.AllowedMentions(
                    everyone=ping, users=False, roles=False
                ),
            )
            return True
        except discord.HTTPException as e:
            log.warning("Failed to post in channel %s: %s", channel_id, e)
            return False

    # ---------- background loop ----------

    state: dict[str, Notifier] = {}

    @tasks.loop(minutes=DEFAULT_INTERVAL_MINUTES)
    async def notification_loop() -> None:
        # created on the first run, because client.db is set in main.py
        # after this module is imported
        if "notifier" not in state:
            state["notifier"] = Notifier(client.db, CanvasFeed(), send_dm, send_channel)
        await state["notifier"].run_once()

    @notification_loop.before_loop
    async def before_notification_loop() -> None:
        await client.wait_until_ready()
        minutes = float(
            os.environ.get("NOTIFY_INTERVAL_MINUTES", DEFAULT_INTERVAL_MINUTES)
        )
        notification_loop.change_interval(minutes=max(minutes, 1.0))

    # ---------- commands ----------

    group = app_commands.Group(
        name="notifications",
        description="Choose when NudgeBot reminds you about Canvas work",
    )

    @group.command(name="view", description="Show your notification settings")
    async def view(interaction: discord.Interaction) -> None:
        settings = await client.db.get_notification_settings(interaction.user.id)

        if settings is None:
            await interaction.response.send_message(
                "You don't have any notifications set up yet.\n"
                "Try `/notifications reminders enabled:True lead_times:1d, 2h` "
                "or `/notifications announcements enabled:True`.",
                ephemeral=True,
            )
            return

        if settings.reminders_enabled and settings.lead_times:
            times = ", ".join(format_lead_time(m) for m in settings.lead_times)
            reminders = f"On, {times} before each due date"
        else:
            reminders = "Off"

        muted = (
            ", ".join(f"`{c}`" for c in sorted(settings.muted_courses))
            if settings.muted_courses
            else "None"
        )

        await interaction.response.send_message(
            "**Your notification settings**\n"
            f"Assignment reminders: {reminders}\n"
            f"Announcement DMs: {'On' if settings.announcements_enabled else 'Off'}\n"
            f"Muted courses: {muted}\n\n"
            "Notifications are sent as DMs, so keep DMs from this server turned on.",
            ephemeral=True,
        )

    @group.command(
        name="reminders",
        description="Turn assignment reminders on or off and choose when they're sent",
    )
    @app_commands.describe(
        enabled="Whether to DM you before assignments are due",
        lead_times="How long before the due date, e.g. '1d, 2h' or '3d 1d 30m' (max 5)",
    )
    async def reminders(
        interaction: discord.Interaction,
        enabled: bool,
        lead_times: Optional[str] = None,
    ) -> None:
        parsed: Optional[list[int]] = None
        if lead_times is not None:
            try:
                parsed = parse_lead_times(lead_times)
            except LeadTimeError as e:
                await interaction.response.send_message(str(e), ephemeral=True)
                return

        current = await client.db.get_notification_settings(interaction.user.id)
        if enabled and parsed is None and (current is None or not current.lead_times):
            parsed = list(DEFAULT_LEAD_MINUTES)

        settings = await client.db.update_notification_settings(
            interaction.user.id, reminders_enabled=enabled, lead_times=parsed
        )
        if settings is None:
            await interaction.response.send_message(NOT_LINKED, ephemeral=True)
            return

        if enabled:
            times = ", ".join(format_lead_time(m) for m in settings.lead_times)
            message = (
                f"✅ Assignment reminders are on. I'll DM you {times} before "
                "anything is due (skipping work you've already submitted)."
            )
        else:
            message = "🔕 Assignment reminders are off."

        await interaction.response.send_message(message, ephemeral=True)

    @group.command(
        name="announcements",
        description="Get a DM when a new Canvas announcement is posted",
    )
    @app_commands.describe(enabled="Whether to DM you new Canvas announcements")
    async def announcements(interaction: discord.Interaction, enabled: bool) -> None:
        # start from now so turning this on doesn't flood old announcements
        settings = await client.db.update_notification_settings(
            interaction.user.id,
            announcements_enabled=enabled,
            announcements_since=(
                datetime.now(timezone.utc).timestamp() if enabled else None
            ),
        )
        if settings is None:
            await interaction.response.send_message(NOT_LINKED, ephemeral=True)
            return

        await interaction.response.send_message(
            (
                "✅ I'll DM you new announcements from your Canvas courses."
                if enabled
                else "🔕 Announcement DMs are off."
            ),
            ephemeral=True,
        )

    async def _resolve_course(
        interaction: discord.Interaction, course: str
    ) -> Optional[tuple[int, str]]:
        """Turn the course option (an ID from autocomplete, or typed name) into (id, name)."""
        api_key = await client.db.get_api_key(interaction.user.id)
        if not api_key:
            return None

        feed = CanvasFeed()
        try:
            courses = await feed.get_courses(api_key)
        finally:
            await feed.close()

        if course.strip().isdigit() and int(course) in courses:
            return int(course), courses[int(course)]
        for course_id, name in courses.items():
            if course.lower() in name.lower():
                return course_id, name
        return None

    async def _set_muted(
        interaction: discord.Interaction, course: str, mute: bool
    ) -> None:
        await interaction.response.defer(ephemeral=True)

        settings = await client.db.get_notification_settings(interaction.user.id)
        if settings is None and not await client.db.user_exists(interaction.user.id):
            await interaction.followup.send(NOT_LINKED, ephemeral=True)
            return

        try:
            resolved = await _resolve_course(interaction, course)
        except Exception as e:
            log.warning("Course lookup failed: %s", e)
            await interaction.followup.send(
                "Couldn't reach Canvas to look up that course. Try again later.",
                ephemeral=True,
            )
            return

        if resolved is None:
            await interaction.followup.send(
                f"Couldn't find an active course matching `{course}`.", ephemeral=True
            )
            return

        course_id, name = resolved
        muted = set(settings.muted_courses) if settings else set()
        if mute:
            muted.add(course_id)
        else:
            muted.discard(course_id)

        await client.db.update_notification_settings(
            interaction.user.id, muted_courses=muted
        )
        await interaction.followup.send(
            f"🔕 Muted **{name}**." if mute else f"🔔 Unmuted **{name}**.",
            ephemeral=True,
        )

    @group.command(name="mute", description="Stop notifications for one course")
    @app_commands.describe(course="The course to mute")
    async def mute(interaction: discord.Interaction, course: str) -> None:
        await _set_muted(interaction, course, True)

    @group.command(
        name="unmute", description="Restart notifications for a muted course"
    )
    @app_commands.describe(course="The course to unmute")
    async def unmute(interaction: discord.Interaction, course: str) -> None:
        await _set_muted(interaction, course, False)

    async def course_autocomplete(
        interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        api_key = await client.db.get_api_key(interaction.user.id)
        if not api_key:
            return []

        feed = CanvasFeed()
        try:
            courses = await feed.get_courses(api_key)
        except Exception as e:
            log.warning("Course autocomplete failed: %s", e)
            return []
        finally:
            await feed.close()

        return [
            app_commands.Choice(name=name[:100], value=str(course_id))
            for course_id, name in courses.items()
            if current.lower() in name.lower()
        ][:25]

    mute.autocomplete("course")(course_autocomplete)
    unmute.autocomplete("course")(course_autocomplete)

    @group.command(name="test", description="Send yourself a test notification")
    async def test(interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        delivered = await send_dm(
            interaction.user.id,
            "👋 This is a test notification from NudgeBot. Reminders will look like this!",
        )
        await interaction.followup.send(
            (
                "Sent! Check your DMs."
                if delivered
                else "I couldn't DM you. Turn on *Direct Messages* in this server's "
                "Privacy Settings, then try again."
            ),
            ephemeral=True,
        )

    client.tree.add_command(group)
    return notification_loop
