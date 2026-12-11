"""
NudgeBot: Canvas Integration / Discord Bot

Originally written for the CS-3203 Software Engineering class at the University of Oklahoma in Fall 2026.

Copyright 2026 Group K: Luke Sewell, Janes Le, Daniel Brown, Jordan DeJarnett, Will Craddock, Thaufinn Altaf. Not open source. All rights reserved.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

import discord
from discord import Permissions, app_commands
from discord.ext import tasks
import httpx
from typing import TYPE_CHECKING
import math
import os

if TYPE_CHECKING:
    from bot.bot import NudgeBot

from collections.abc import Mapping
from typing import Any, TypedDict

# used by the assignment reminder system (see the bottom of this file)
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
import html
import logging
import os
import re


class PrioritizedAssignment(TypedDict):
    name: str
    course: str
    due_date: datetime
    url: str | None
    points: float
    grade_score: float
    urgency_score: float
    priority_score: float


class AssignmentReminders:
    def __init__(self, bot: NudgeBot):
        self.bot = bot

    def register_commands(self):
        command = self.bot.tree.command()(self.assignments)

        command.autocomplete("course")(self.assignments_course_autocomplete)

        # /reminders and friends, plus the loop that sends reminder DMs
        self.start_reminders()

    # Assignments command to get upcoming Canvas assignments
    @app_commands.describe(
        days="Number of days ahead to show assignments",
        course="Course name to filter assignments by",
    )
    async def assignments(
        self,
        interaction: discord.Interaction,
        days: app_commands.Range[int, 1, 60] = 7,
        course: Optional[str] = None,
    ):
        """
        Retrieve and display the user's upcoming Canvas assignments.

        The user's stored Canvas API key is used to retrieve upcoming
        assignments from Canvas. Assignments are filtered by the specified
        number of days and can optionally be filtered by course.

        :param interaction: The Discord interaction that triggered the command.
        :type interaction: discord.Interaction
        :param days: Number of days ahead to show upcoming assignments.
        :type days: int
        :param course: Optional course name used to filter assignments.
        :type course: str | None
        """

        await interaction.response.defer(ephemeral=True)

        # Get the user's Canvas API key
        user = self.bot.backend.get_user(interaction.user.id)

        if not user:
            await interaction.followup.send(
                "You haven't linked your Canvas account yet. Use /link to get started.",
                ephemeral=True,
            )
            return

        api_key = user.access_token

        url = "https://canvas.ou.edu/api/v1/users/self/upcoming_events"
        headers = {"Authorization": f"Bearer {api_key}"}

        courses_url = "https://canvas.ou.edu/api/v1/courses"
        courses_params: httpx.QueryParams = httpx.QueryParams(
            {
                "per_page": "100",
                "enrollment_state": "active",
            }
        )

        try:
            async with httpx.AsyncClient() as http_client:
                # Get upcoming assignments
                response = await http_client.get(url, headers=headers)
                response.raise_for_status()
                events = response.json()

                # Get active courses
                courses_response = await http_client.get(
                    courses_url,
                    headers=headers,
                    params=courses_params,
                )
                courses_response.raise_for_status()
                courses_data = courses_response.json()

                course_names = {}

            for canvas_course in courses_data:
                course_id = canvas_course.get("id")
                course_name = canvas_course.get("name") or canvas_course.get(
                    "course_code", "Unnamed Course"
                )

                course_names[course_id] = course_name

            now = datetime.now(timezone.utc)
            end_date = now + timedelta(days=days)

            upcoming_assignments = []

            for event in events:
                if event.get("type") != "assignment":
                    continue

                assignment = event.get("assignment")

                if not assignment:
                    continue

                due_at = assignment.get("due_at")

                if not due_at:
                    continue

                due_date = datetime.fromisoformat(due_at.replace("Z", "+00:00"))

                if not (now <= due_date <= end_date):
                    continue

                course_id = assignment.get("course_id")
                course_name = course_names.get(course_id, "Unknown Course")

                # If the user selected a course, only include matching assignments
                if course and course.lower() not in course_name.lower():
                    continue

                upcoming_assignments.append((due_date, assignment, course_name))

            upcoming_assignments.sort(key=lambda item: item[0])

            if not upcoming_assignments:
                await interaction.followup.send(
                    f"No assignments due in the next {days} days.",
                    ephemeral=True,
                )
                return

            if course:
                heading = f"**Upcoming {course} assignments - next {days} days**\n"
            else:
                heading = f"**Upcoming assignments - next {days} days**\n"

            message_lines = [heading]

            for due_date, assignment, course_name in upcoming_assignments:
                name = assignment.get("name", "Unnamed Assignment")
                assignment_url = assignment.get("html_url")

                timestamp = int(due_date.timestamp())

                message_lines.append(
                    f"**{name}**\n"
                    f"Course: `{course_name}`\n"
                    f"Due: <t:{timestamp}:F> (<t:{timestamp}:R>)\n"
                    f"[Open in Canvas]({assignment_url})"
                )

            await interaction.followup.send(
                "\n\n".join(message_lines), ephemeral=True, suppress_embeds=True
            )

        except httpx.HTTPStatusError as e:
            await interaction.followup.send(
                f"Failed to retrieve assignments. "
                f"Canvas API returned error status: {e.response.status_code}",
                ephemeral=True,
            )

        except Exception as e:
            print(f"Assignments error: {e}")

            await interaction.followup.send(
                "An unexpected error occurred while retrieving assignments.",
                ephemeral=True,
            )

    # Autocomplete function for assigments command
    async def assignments_course_autocomplete(
        self,
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        """
        Provide course name suggestions for the assignments command.

        Retrieves the user's active Canvas courses and filters the course
        names based on the text currently entered by the user.

        :param interaction: The Discord interaction that triggered the autocomplete.
        :type interaction: discord.Interaction
        :param current: The current text entered in the course option.
        :type current: str
        :return: A list of matching Canvas course choices.
        :rtype: list[app_commands.Choice[str]]
        """
        user = self.bot.backend.get_user(interaction.user.id)

        if not user:
            return []

        api_key = user.access_token

        url = "https://canvas.ou.edu/api/v1/courses"
        headers = {"Authorization": f"Bearer {api_key}"}
        params: dict[str, str] = {
            "per_page": "100",
            "enrollment_state": "active",
        }

        try:
            async with httpx.AsyncClient() as http_client:
                response = await http_client.get(
                    url,
                    headers=headers,
                    params=params,
                )
                response.raise_for_status()
                courses_data = response.json()

            choices = []

            for canvas_course in courses_data:
                course_name = canvas_course.get("name") or canvas_course.get(
                    "course_code", "Unnamed Course"
                )

                if current.lower() in course_name.lower():
                    choices.append(
                        app_commands.Choice(
                            name=course_name[:100],
                            value=course_name,
                        )
                    )

            return choices[:25]

        except Exception as e:
            print(f"Course autocomplete error: {e}")
            return []

    # ===== reminder commands + background loop =====

    def start_reminders(self) -> None:
        """
        Register the reminder commands and start the background loop that
        sends reminder DMs. Called from :meth:`register_commands`, which
        runs inside the bot's ``setup_hook``.

        The loop checks Canvas every ``NOTIFY_INTERVAL_MINUTES`` minutes
        (an optional ``.env`` setting, default 5).
        """
        tree = self.bot.tree

        tree.command(
            name="reminders",
            description="Turn assignment reminders on or off and choose when they're sent",
        )(self.reminders)

        tree.command(
            name="announcement_dms",
            description="Get a DM when a new Canvas announcement is posted",
        )(self.announcement_dms)

        tree.command(
            name="notification_settings",
            description="Show your reminder settings",
        )(self.notification_settings)

        mute = tree.command(
            name="mute_course", description="Stop reminders for one course"
        )(self.mute_course)
        mute.autocomplete("course")(self.course_id_autocomplete)

        unmute = tree.command(
            name="unmute_course", description="Restart reminders for a muted course"
        )(self.unmute_course)
        unmute.autocomplete("course")(self.course_id_autocomplete)

        tree.command(
            name="test_notification",
            description="Send yourself a test reminder DM",
        )(self.test_notification)

        # created here, not in __init__, so building the class in tests
        # doesn't create a loop
        notifier = ReminderNotifier(self.bot.backend, CanvasFeed(), self.send_dm)

        @tasks.loop(minutes=DEFAULT_INTERVAL_MINUTES)
        async def reminder_loop() -> None:
            await notifier.run_once()

        @reminder_loop.before_loop
        async def before_reminder_loop() -> None:
            await self.bot.wait_until_ready()
            reminder_loop.change_interval(minutes=notify_interval_minutes())

        self.reminder_loop = reminder_loop
        reminder_loop.start()

    async def send_dm(self, discord_id: int, text: str) -> bool:
        """
        DM a user. Returns False instead of raising if Discord refuses
        (for example the user turned off DMs from server members).
        """
        try:
            user = self.bot.get_user(discord_id) or await self.bot.fetch_user(
                discord_id
            )
            await user.send(
                fit_discord_message(text),
                allowed_mentions=discord.AllowedMentions.none(),
            )
            return True
        except discord.Forbidden:
            log.info("Can't DM user %s (DMs closed or bot blocked)", discord_id)
        except discord.HTTPException as e:
            log.warning("Failed to DM user %s: %s", discord_id, e)
        return False

    @app_commands.describe(
        enabled="Whether to DM you before assignments are due",
        lead_times="How long before the due date, e.g. '1d, 2h' or '3d 1d 30m' (max 5)",
    )
    async def reminders(
        self,
        interaction: discord.Interaction,
        enabled: bool,
        lead_times: Optional[str] = None,
    ) -> None:
        """
        Turn assignment reminders on or off and choose when they're sent.

        :param interaction: The Discord interaction that triggered the command.
        :type interaction: discord.Interaction
        :param enabled: Whether reminders should be on.
        :type enabled: bool
        :param lead_times: How long before each due date to remind, e.g. "1d, 2h".
        :type lead_times: str | None
        """
        await interaction.response.defer(ephemeral=True)

        parsed: Optional[list[int]] = None
        if lead_times is not None:
            try:
                parsed = parse_lead_times(lead_times)
            except LeadTimeError as e:
                await interaction.followup.send(str(e), ephemeral=True)
                return

        # CWE-306: only turn reminders on for a verified Canvas account.
        # Turning them off is always allowed (Discord already verified who asked).
        if enabled:
            try:
                await self.authenticate_canvas_user(interaction.user.id)
            except CanvasAuthError as e:
                await interaction.followup.send(str(e), ephemeral=True)
                return

        backend = self.bot.backend
        current = backend.get_notification_settings(interaction.user.id)
        if enabled and parsed is None and (current is None or not current.lead_times):
            parsed = list(DEFAULT_LEAD_MINUTES)

        settings = backend.update_notification_settings(
            interaction.user.id, reminders_enabled=enabled, lead_times=parsed
        )
        if settings is None:
            await interaction.followup.send(NOT_LINKED, ephemeral=True)
            return

        if enabled:
            times = ", ".join(format_lead_time(m) for m in settings.lead_times)
            message = (
                f"✅ Assignment reminders are on. I'll DM you {times} before "
                "anything is due (skipping work you've already submitted)."
            )
        else:
            message = "🔕 Assignment reminders are off."

        await interaction.followup.send(message, ephemeral=True)

    @app_commands.describe(enabled="Whether to DM you new Canvas announcements")
    async def announcement_dms(
        self, interaction: discord.Interaction, enabled: bool
    ) -> None:
        """
        Turn DMs for new Canvas announcements on or off.

        :param interaction: The Discord interaction that triggered the command.
        :type interaction: discord.Interaction
        :param enabled: Whether announcement DMs should be on.
        :type enabled: bool
        """
        await interaction.response.defer(ephemeral=True)

        # CWE-306: only turn announcement DMs on for a verified Canvas account
        if enabled:
            try:
                await self.authenticate_canvas_user(interaction.user.id)
            except CanvasAuthError as e:
                await interaction.followup.send(str(e), ephemeral=True)
                return

        # start from now so turning this on doesn't flood old announcements
        settings = self.bot.backend.update_notification_settings(
            interaction.user.id,
            announcements_enabled=enabled,
            announcements_since=datetime.now(timezone.utc) if enabled else None,
        )
        if settings is None:
            await interaction.followup.send(NOT_LINKED, ephemeral=True)
            return

        await interaction.followup.send(
            (
                "✅ I'll DM you new announcements from your Canvas courses."
                if enabled
                else "🔕 Announcement DMs are off."
            ),
            ephemeral=True,
        )

    async def notification_settings(self, interaction: discord.Interaction) -> None:
        """
        Show the user's reminder settings.

        :param interaction: The Discord interaction that triggered the command.
        :type interaction: discord.Interaction
        """
        settings = self.bot.backend.get_notification_settings(interaction.user.id)

        if settings is None:
            await interaction.response.send_message(
                "You don't have any reminders set up yet.\n"
                "Try `/reminders enabled:True lead_times:1d, 2h`.",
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

    @app_commands.describe(course="The course to mute")
    async def mute_course(self, interaction: discord.Interaction, course: str) -> None:
        """
        Stop reminders and announcement DMs for one course.

        :param interaction: The Discord interaction that triggered the command.
        :type interaction: discord.Interaction
        :param course: Canvas course ID (from autocomplete) or part of the course name.
        :type course: str
        """
        await self._set_muted(interaction, course, True)

    @app_commands.describe(course="The course to unmute")
    async def unmute_course(
        self, interaction: discord.Interaction, course: str
    ) -> None:
        """
        Restart reminders for a muted course.

        :param interaction: The Discord interaction that triggered the command.
        :type interaction: discord.Interaction
        :param course: Canvas course ID (from autocomplete) or part of the course name.
        :type course: str
        """
        await self._set_muted(interaction, course, False)

    async def authenticate_canvas_user(self, discord_id: int) -> str:
        """
        CWE-306: Missing Authentication for Critical Function.

        Confirm that a Discord user has a linked Canvas account AND that
        Canvas still accepts their access token, before running a critical
        function that acts on their Canvas account (turning on reminders or
        announcement DMs, muting courses).

        Discord already authenticates *who* ran a slash command
        (``interaction.user.id`` can't be faked), but /link saves whatever is
        DMed to the bot without checking it, so a stored token may be wrong,
        expired or deleted. This checks it with Canvas itself.

        :param discord_id: Discord snowflake ID of the user (from ``interaction.user.id``).
        :type discord_id: int
        :return: The user's verified Canvas access token.
        :rtype: str
        :raises CanvasAuthError: If the user isn't linked, Canvas rejects the
            token, or Canvas can't be reached to check it.
        """
        user = self.bot.backend.get_user(discord_id=discord_id)
        if user is None or not user.access_token:
            raise CanvasAuthError(NOT_LINKED)

        api_key = str(user.access_token)

        feed = CanvasFeed()
        try:
            valid = await feed.verify_token(api_key)
        except Exception as e:
            log.warning("Couldn't verify Canvas token for %s: %s", discord_id, e)
            raise CanvasAuthError(CANVAS_UNREACHABLE) from e
        finally:
            await feed.close()

        if not valid:
            raise CanvasAuthError(TOKEN_REJECTED)

        return api_key

    async def _get_canvas_courses(self, discord_id: int) -> dict[int, str] | None:
        """The user's active Canvas courses (ID -> name), or None if not linked."""
        user = self.bot.backend.get_user(discord_id=discord_id)
        if user is None or not user.access_token:
            return None

        feed = CanvasFeed()
        try:
            return await feed.get_courses(str(user.access_token))
        finally:
            await feed.close()

    async def _set_muted(
        self, interaction: discord.Interaction, course: str, mute: bool
    ) -> None:
        await interaction.response.defer(ephemeral=True)

        # CWE-306: changing notification settings requires a verified Canvas account
        try:
            api_key = await self.authenticate_canvas_user(interaction.user.id)
        except CanvasAuthError as e:
            await interaction.followup.send(str(e), ephemeral=True)
            return

        feed = CanvasFeed()
        try:
            courses = await feed.get_courses(api_key)
        except Exception as e:
            log.warning("Course lookup failed: %s", e)
            await interaction.followup.send(
                "Couldn't reach Canvas to look up that course. Try again later.",
                ephemeral=True,
            )
            return
        finally:
            await feed.close()

        resolved = resolve_course(course, courses)
        if resolved is None:
            await interaction.followup.send(
                f"Couldn't find an active course matching `{course}`.", ephemeral=True
            )
            return

        course_id, name = resolved
        settings = self.bot.backend.get_notification_settings(interaction.user.id)
        muted = set(settings.muted_courses) if settings else set()
        if mute:
            muted.add(course_id)
        else:
            muted.discard(course_id)

        self.bot.backend.update_notification_settings(
            interaction.user.id, muted_courses=muted
        )
        await interaction.followup.send(
            f"🔕 Muted **{name}**." if mute else f"🔔 Unmuted **{name}**.",
            ephemeral=True,
        )

    async def course_id_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        """
        Course suggestions for /mute_course and /unmute_course. The value
        sent back is the Canvas course ID, so courses with similar names
        can't be confused.
        """
        try:
            courses = await self._get_canvas_courses(interaction.user.id)
        except Exception as e:
            log.warning("Course autocomplete failed: %s", e)
            return []

        return [
            app_commands.Choice(name=name[:100], value=str(course_id))
            for course_id, name in (courses or {}).items()
            if current.lower() in name.lower()
        ][:25]

    async def test_notification(self, interaction: discord.Interaction) -> None:
        """
        Send the user a test DM, to check reminders can reach them.

        :param interaction: The Discord interaction that triggered the command.
        :type interaction: discord.Interaction
        """
        await interaction.response.defer(ephemeral=True)
        delivered = await self.send_dm(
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


class AssignmentPriorityList:
    """
    Retrieves, filters, and ranks upcoming assignments based on
    assignment point values and deadline urgency.

    The class provides a discord command that allows users to view prioritized assignments
    within a specified number of days with an optional course filter.

    Priority scores are calculated using weighted grade importantance and deadline urgency.
    """

    GRADE_WEIGHT = 0.60

    URGENCY_WEIGHT = 0.40
    POINTS_NORMALIZATION = 100

    MAX_DAYS = 60

    def __init__(self, bot: NudgeBot):
        """
        Initialize the AssignmentPriorityList instance and register the priority_list command
        with the Discord bot.

        :param bot: The discord bot instance used to register commands and access backend.
        :type bot: NudgeBot
        """
        self.bot = bot

        command = self.bot.tree.command()(self.priority_list)

        command.autocomplete("course")(
            AssignmentReminders(bot).assignments_course_autocomplete
        )

    # Command to create a priority list of what assignments to do first
    @app_commands.describe(
        days="Number of days ahead to show assignments",
        course="Course name to filter assignments by",
    )
    async def priority_list(
        self,
        interaction: discord.Interaction,
        days: app_commands.Range[int, 1, 60] = 7,
        course: Optional[str] = None,
    ):
        """
        Retrieve upcoming Canvas assignments and rank them by priority using createPriorityList().

        Priority is based on assignment point value and deadline urgency.

        :param interaction: The Discord interaction that triggered the command.
        :type interaction: discord.Interaction
        :param days: Number of days ahead to show upcoming assignments.
        :type days: int
        :param course: Optional course name used to filter assignments.
        :type course: str | None
        """

        # CWE-20: Validate the user-supplied course input
        # Ensure the course filter is a string and is not empty or whitespace-only
        if course is not None:
            if not isinstance(course, str) or not course.strip():
                await interaction.followup.send(
                    "Invalid course name. Please provide a valid course name.",
                    ephemeral=True,
                )
                return

            # Remove any leading and trailing whitespaces to normalize input
            course = course.strip()

            # Limit the course name length to prevent any excessively large input
            if len(course) > 100:
                await interaction.followup.send(
                    "Course name cannot exceed 100 characters.",
                    ephemeral=True,
                )
                return

        await interaction.response.defer(ephemeral=True)

        try:
            # Retrieve upcoming assignments through the backend
            events = self.bot.backend.get_upcoming_assignments(interaction.user.id)

            # Retrieve active courses through the backend
            courses = self.bot.backend.get_courses_by_user(interaction.user.id)
            # Create course ID-to-name mapping
            course_names = {course.course_id: course.name for course in courses}

            # Use UTC to compare assignment deadlines
            now = datetime.now(timezone.utc)

            prioritized_assignments = self.create_priority_list(
                events, days=days, course=course, now=now, course_names=course_names
            )

            # if no assignments pass the filters, notify user and stop
            if not prioritized_assignments:
                await interaction.followup.send(
                    f"No upcoming assignments found in the next {days} days.",
                    ephemeral=True,
                )
                return

            # create a heading that reflects if the user filtered by course
            if course:
                heading = (
                    f"**Assignment Priorities: {course}**\n"
                    f"Evaluating the next {days} days.\n"
                )
            else:
                heading = (
                    f"**Assignment Priorities**\n" f"Evaluating the next {days} days.\n"
                )

            # start building the discord message
            message_lines = [heading]

            # format each assignment as a numbered entry
            for index, assignment in enumerate(
                prioritized_assignments,
                start=1,
            ):
                # Convert the due date to a Unix timestamp.
                # Discord uses this format to display localized dates and times.
                due_date = assignment["due_date"]

                if not isinstance(due_date, datetime):
                    continue

                due_timestamp = int(due_date.timestamp())

                # Extract info needed to display each assignment
                name = assignment["name"]
                course_name = assignment["course"]
                priority = assignment["priority_score"]
                points = assignment["points"]
                assignment_url = assignment["url"]

                # Show a link if canvas provides one, otherwise display the plain name
                if assignment_url:
                    assignment_title = f"[{name}]({assignment_url})"
                else:
                    assignment_title = name

                # add the assignment's name, course, point value, priority score, and deadline to list of message lines
                message_lines.append(
                    f"**{index}. {assignment_title}**\n"
                    f"Course: `{course_name}`\n"
                    f"Points: `{points:g}`\n"
                    f"Priority: `{priority:.1f}/100`\n"
                    f"Due: <t:{due_timestamp}:F> "
                    f"(<t:{due_timestamp}:R>)"
                )

            # Combine the heading and assignment entries into one message, seperating with blank line
            message = "\n\n".join(message_lines)

            # send the priority list as an ephemeral discord message
            await interaction.followup.send(
                message,
                ephemeral=True,
                allowed_mentions=discord.AllowedMentions.none(),
            )

        # Error handling
        except httpx.HTTPStatusError as e:
            print(f"Canvas API error: {e.response.status_code} " f"{e.response.text}")

            await interaction.followup.send(
                "Failed to retrieve assignments. "
                f"Canvas returned HTTP {e.response.status_code}.",
                ephemeral=True,
            )

        except httpx.RequestError as e:
            print(f"Canvas connection error: {e}")

            await interaction.followup.send(
                "Could not connect to Canvas. Please try again later.",
                ephemeral=True,
            )

        except Exception as e:
            print(f"Priorities error: {e}")

            await interaction.followup.send(
                "An unexpected error occurred while calculating priorities.",
                ephemeral=True,
            )

    def create_priority_list(
        self,
        assignments: list[dict[str, object]],
        days: int = 7,
        course: str | None = None,
        now: datetime | None = None,
        course_names: dict[int, str] | None = None,
    ) -> list[PrioritizedAssignment]:
        """
        Validate, filter, and rank canvas assignments.

        Assignments are filtered to include only those with valid,
        upcoming deadlines with the requested time range. An optional
        course name can be provided to filter the results further.

        Each eligible assignment receives a priority score calculated
        using a weighted combination of grade importance and deadline urgency.
        Results are sorted from highest to lowest priority with deadlines uses to break
        ties.

        :param assignments: List of Canvas event dictionaries containing
                     assignment information.
        :type assignments: list[dict[str, object]]
        :param days: Number of days ahead to include assignments.
                     must be between 1 and MAX_DAYS.
        :type days: int
        :param course: Optional course name used to filter assignments.
        :type course: str | None
        :param now: Timezone-aware datetime used as the reference time
                    for calculating assignment deadlines. Defaults to
                    the current UTC time.
        :type now: datetime | None
        :param course_names: Mapping of Canvas course IDs to course names.
                            Used to identify and filter assignments by course.
        :type course_names: dict[int, str] | None

        :return: A list of validated assignment dictionaries containing
                assignment details, calculated scores, and priority rankings.
                Results are sorted from highest to lowest priority.
        :rtype: list[PrioritizedAssignment]
        """

        # CWE-20: Validate function parameters before processing arguments

        # ensure that days is an integer and reject any booleans
        # this is necessary because python treats booleans as a subclass of int
        if not isinstance(days, int) or isinstance(days, bool):
            raise ValueError("days must be an integer.")

        # Ensure that the requested range is within permitted limits (No negative values or high values)
        if not 1 <= days <= self.MAX_DAYS:
            raise ValueError(f"days must be between 1 and {self.MAX_DAYS}.")

        # Ensure that the current time is timezone aware to prevent
        # any errors when comparing dates with different timezone info
        if now is None:
            now = datetime.now(timezone.utc)

        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware.")

        # ensure the assignments parameter is a list before iterating it
        if not isinstance(assignments, list):
            raise ValueError("assignments must be a list.")

        course_names = course_names or {}

        end_date = now + timedelta(days=days)

        prioritized_assignments: list[PrioritizedAssignment] = []

        # CWE-20: Validate the external assignment data before processing it
        for event in assignments:

            # ensure each event is a dictionary before accessing its contents
            if not isinstance(event, dict):
                continue

            assignment = event.get("assignment")

            # ensure the assignment field contains a dictionary
            # ignore malformed events that do not match the expected structure
            if not isinstance(assignment, dict):
                continue

            # validate that the due date is provided as a string
            due_at = assignment.get("due_at")

            if not isinstance(due_at, str):
                continue

            # attempt to convert due date into a datetime object
            # ignore dates that do not follow the expected format
            try:
                due_date = datetime.fromisoformat(due_at.replace("Z", "+00:00"))
            except ValueError:
                continue

            # ensure the due date includes timezone information
            # this prevents and invalid comparisons between timezone-aware and
            # non timezone-aware datetime objects
            if due_date.tzinfo is None or due_date.utcoffset() is None:
                continue

            # Only include assignments within the requested time window.
            if not now <= due_date <= end_date:
                continue

            # Validate the course ID before using it to retrieve course information
            course_id = assignment.get("course_id")

            if not isinstance(course_id, int) or isinstance(course_id, bool):
                continue

            course_name = course_names.get(
                course_id,
                "Unknown Course",
            )

            # Apply the optional course filter.
            if course and course.lower() not in course_name.lower():
                continue

            # Ignore assignments that have already been submitted.
            if assignment.get("has_submitted_submissions", False):
                continue

            # Retrieve and validate assignment points.
            points = assignment.get("points_possible", 0)

            if (
                not isinstance(points, (int, float))
                or isinstance(points, bool)
                or not math.isfinite(points)
            ):
                points = 0.0

            points = max(float(points), 0.0)

            # Calculate grade importance.
            grade_score = points / (points + self.POINTS_NORMALIZATION)

            # Calculate deadline urgency.
            hours_remaining = (due_date - now).total_seconds() / 3600

            days_remaining = max(hours_remaining / 24, 0)

            urgency_score = 1 / (days_remaining + 1)

            # Calculate combined priority score.
            priority_score = 100 * (
                self.GRADE_WEIGHT * grade_score + self.URGENCY_WEIGHT * urgency_score
            )

            # Retrieve assignment information.
            name = assignment.get("name")

            if not isinstance(name, str):
                name = "Unnamed Assignment"

            assignment_url = assignment.get("html_url")

            if not isinstance(assignment_url, str):
                assignment_url = None

            prioritized_assignments.append(
                {
                    "name": name,
                    "course": course_name,
                    "due_date": due_date,
                    "url": assignment_url,
                    "points": points,
                    "grade_score": grade_score,
                    "urgency_score": urgency_score,
                    "priority_score": priority_score,
                }
            )

        # Highest priority first, earliest deadline breaks ties.
        prioritized_assignments.sort(
            key=lambda assignment: (
                -assignment["priority_score"],
                assignment["due_date"],
            )
        )

        return prioritized_assignments


class SubmissionStatus:
    """
    Shows whether the user's recent and upcoming assignments have been submitted.

    The class provides a discord command that checks the assignments due within a
    specified number of days before and after today, with an optional course filter.
    """

    # Discord rejects any message longer than this, so longer replies are split up
    MAX_MESSAGE_LENGTH = 2000

    # Canvas assignment types that cannot be submitted online (turned in on paper,
    # nothing to turn in, or not graded). These shouldn't show up as "missing"
    OFFLINE_SUBMISSION_TYPES = ("on_paper", "none", "not_graded")

    # Most pages of results to request from Canvas for one list. Canvas returns
    # 100 items at a time, and this stops us looping forever if it never says
    # that it is out of pages
    MAX_PAGES = 10

    def __init__(self, bot: NudgeBot):
        """
        Initialize the SubmissionStatus instance and register the submissions command
        with the Discord bot.

        :param bot: The discord bot instance used to register commands and access backend.
        :type bot: NudgeBot
        """
        self.bot = bot

        # Register /submissions on the bot's command tree
        command = self.bot.tree.command()(self.submissions)

        # Reuse the course autocomplete from the /assignments command, so typing in
        # the course option suggests the user's active Canvas courses
        command.autocomplete("course")(
            AssignmentReminders(bot).assignments_course_autocomplete
        )

    @app_commands.describe(
        days="Number of days before and after today to check",
        course="Course name to filter assignments by",
    )
    async def submissions(
        self,
        interaction: discord.Interaction,
        days: app_commands.Range[int, 1, 60] = 7,
        course: Optional[str] = None,
    ):
        """
        Show the submission status of the user's recent and upcoming assignments.

        Assignments due within the given number of days before or after today
        are checked. Each one is labeled as submitted, submitted late, or not
        submitted using submission_status(). Excused assignments and assignments
        that cannot be submitted online are labeled as such instead of missing.
        Long replies are split into several messages to fit Discord's length limit.

        :param interaction: The Discord interaction that triggered the command.
        :type interaction: discord.Interaction
        :param days: Number of days before and after today to check.
        :type days: int
        :param course: Optional course name used to filter assignments.
        :type course: str | None
        """
        # Discord only waits a few seconds for a reply, so acknowledge the command
        # now and send the real reply once Canvas has answered
        await interaction.response.defer(ephemeral=True)

        # CWE-89: The only value from the user that reaches the database is their
        # Discord ID, used to look up their Canvas token. Make sure it is a real
        # ID before the backend uses it. The course filter never reaches the
        # database, it is only compared to course names in memory.
        if not self.is_valid_discord_id(interaction.user.id):
            await interaction.followup.send(
                "Could not identify your Discord account.",
                ephemeral=True,
            )
            return

        # Retrieve the user's Canvas API key by using their Discord user ID
        user = self.bot.backend.get_user(interaction.user.id)

        # If the user has not linked their Canvas account, notify them
        if not user:
            await interaction.followup.send(
                "You haven't linked your Canvas account yet. Use /link to get started.",
                ephemeral=True,
            )
            return

        api_key = user.access_token

        # authenticate requests to canvas with the user's api key
        headers = {"Authorization": f"Bearer {api_key}"}

        # request up to 100 of the user's active courses per page
        courses_params: dict[str, str] = {
            "per_page": "100",
            "enrollment_state": "active",
        }

        # request up to 100 assignments per page, and include the user's own
        # submission for each one so we can tell if it was turned in
        assignment_params: dict[str, str] = {
            "per_page": "100",
            "include[]": "submission",
        }

        # Everything that talks to Canvas is inside the try, so any failure ends up
        # with a reply to the user instead of no reply at all
        try:
            # CANVAS_URL is the base address of the school's Canvas, from the .env file
            courses_url = f"{os.environ['CANVAS_URL']}/api/v1/courses"

            # Only assignments due between start_date and end_date are shown, which
            # is the requested number of days before and after right now (in UTC)
            now = datetime.now(timezone.utc)
            start_date = now - timedelta(days=days)
            end_date = now + timedelta(days=days)

            # Each result is (due date, assignment name, course name, status label,
            # link to the assignment in Canvas)
            results: list[tuple[datetime, str, str, str, str]] = []

            async with httpx.AsyncClient() as http_client:
                # Retrieve all of the user's active courses, following Canvas's pages
                courses = await self.get_all_pages(
                    http_client, courses_url, headers, courses_params
                )

                for canvas_course in courses:
                    # Use the course code if the course doesn't have a name
                    course_name = canvas_course.get("name") or canvas_course.get(
                        "course_code", "Unnamed Course"
                    )

                    # If the user selected a course, only check matching courses
                    if course and course.lower() not in course_name.lower():
                        continue

                    # Retrieve all of this course's assignments, including the
                    # user's own submission for each one
                    assignments = await self.get_all_pages(
                        http_client,
                        f"{courses_url}/{canvas_course.get('id')}/assignments",
                        headers,
                        assignment_params,
                    )

                    for assignment in assignments:
                        # Skip assignments without a due date, as there is no
                        # deadline to compare a submission to
                        due_at = assignment.get("due_at")

                        if not due_at:
                            continue

                        # Canvas gives dates in UTC ending in "Z", which
                        # fromisoformat needs written as "+00:00" instead
                        due_date = datetime.fromisoformat(due_at.replace("Z", "+00:00"))

                        # Skip assignments due outside of the requested range
                        if not (start_date <= due_date <= end_date):
                            continue

                        # Canvas includes the user's own submission, but it can
                        # be missing, and submitted_at is empty until they turn
                        # something in
                        submission = assignment.get("submission") or {}
                        submitted_at = submission.get("submitted_at")
                        submission_types = assignment.get("submission_types") or []

                        submitted_date: Optional[datetime] = None
                        if submitted_at:
                            submitted_date = datetime.fromisoformat(
                                submitted_at.replace("Z", "+00:00")
                            )

                        # Compare the dates to find out if it was on time, late,
                        # or never submitted
                        status = self.submission_status(
                            {"due": due_date, "submitted_at": submitted_date}
                        )

                        # Turn the status into the label shown to the user. The
                        # first one that fits is used, so the order matters

                        # Turned in on or before the due date
                        if status == "submitted":
                            label = "Submitted"
                        # Turned in after the due date
                        elif status == "late":
                            label = "Submitted late"
                        # Nothing turned in, but the teacher excused it
                        elif submission.get("excused"):
                            label = "Excused"
                        # Nothing turned in, but it can't be turned in on Canvas
                        elif submission_types and all(
                            t in self.OFFLINE_SUBMISSION_TYPES for t in submission_types
                        ):
                            label = "No online submission"
                        # Nothing turned in and the due date has passed
                        elif due_date < now:
                            label = "Missing (past due)"
                        # Nothing turned in, but there is still time
                        else:
                            label = "Not submitted yet"

                        results.append(
                            (
                                due_date,
                                assignment.get("name", "Unnamed Assignment"),
                                course_name,
                                label,
                                assignment.get("html_url"),
                            )
                        )

            # Soonest due date first
            results.sort(key=lambda item: item[0])

            # If nothing passes the filters, notify the user and stop
            if not results:
                await interaction.followup.send(
                    f"No assignments due within {days} days of today.",
                    ephemeral=True,
                )
                return

            # start building the discord message, one entry per assignment
            message_lines = [
                f"**Submission status - {days} days before and after today**\n"
            ]

            for due_date, name, course_name, label, assignment_url in results:
                # Convert the due date to a Unix timestamp. Discord uses this
                # format to show the date and time in each user's own timezone
                timestamp = int(due_date.timestamp())

                # Canvas doesn't always provide a link
                link = f"\n[Open in Canvas]({assignment_url})" if assignment_url else ""

                message_lines.append(
                    f"**{name}**\n"
                    f"Course: `{course_name}`\n"
                    f"Due: <t:{timestamp}:F> (<t:{timestamp}:R>)\n"
                    f"Status: **{label}**" + link
                )

            # Send in several messages if the list is too long for one, as an
            # ephemeral discord message that only the user can see
            for message in self.split_message(message_lines):
                await interaction.followup.send(message, ephemeral=True, suppress_embeds=True)

        # Error handling

        # Canvas answered with an error, such as 401 when the access token expired
        except httpx.HTTPStatusError as e:
            await interaction.followup.send(
                f"Failed to retrieve submissions. "
                f"Canvas API returned error status: {e.response.status_code}",
                ephemeral=True,
            )

        # Anything else, such as CANVAS_URL not being set or Canvas sending data
        # in a format we didn't expect
        except Exception as e:
            print(f"Submissions error: {e}")

            await interaction.followup.send(
                "An unexpected error occurred while retrieving submissions.",
                ephemeral=True,
            )

    async def get_all_pages(
        self,
        http_client: httpx.AsyncClient,
        url: str,
        headers: dict[str, str],
        params: dict[str, str],
    ) -> list[Any]:
        """
        Get every page of a Canvas list, not just the first one.

        Canvas only returns one page at a time and gives the address of the next
        page in the Link header, so keep following it until there isn't one.
        At most MAX_PAGES pages are requested.

        :param http_client: The HTTP client used to make the requests.
        :type http_client: httpx.AsyncClient
        :param url: The Canvas API address of the list.
        :type url: str
        :param headers: Headers sent with each request, including authorization.
        :type headers: dict[str, str]
        :param params: Query parameters for the first request.
        :type params: dict[str, str]
        :raises httpx.HTTPStatusError: If Canvas returns an error status.
        :return: The items from all of the pages, in order.
        :rtype: list[Any]
        """
        # everything collected from the pages so far
        items: list[Any] = []

        # the first request uses the query parameters we were given
        next_params: dict[str, str] | None = params

        # Stop after MAX_PAGES, in case Canvas never says it is out of pages
        for _ in range(self.MAX_PAGES):
            response = await http_client.get(url, headers=headers, params=next_params)

            # raise an exception if canvas returns an unsuccessful status
            response.raise_for_status()

            # each page is a list, so add its items to the ones we already have
            items.extend(response.json())

            # Canvas puts the address of the next page in the Link header, and
            # httpx reads it into response.links. The last page doesn't have one
            next_url = response.links.get("next", {}).get("url")

            # no next page, so we have everything
            if not next_url:
                break

            # The address of the next page already includes the query parameters
            url = next_url
            next_params = None

        return items

    def split_message(self, blocks: list[str]) -> list[str]:
        """
        Combine message blocks into messages that fit within Discord's length limit.

        Blocks are separated by a blank line and are never split in the middle.

        :param blocks: The pieces of the reply, such as the heading and each assignment.
        :type blocks: list[str]
        :return: The messages to send, in order.
        :rtype: list[str]
        """
        # messages that are full and ready to send
        messages: list[str] = []

        # the message currently being filled up
        current = ""

        for block in blocks:
            # what the current message would look like with this block added to
            # it, with a blank line in between (the first block has nothing before it)
            candidate = f"{current}\n\n{block}" if current else block

            # Start a new message if this block would push the current one over
            if current and len(candidate) > self.MAX_MESSAGE_LENGTH:
                messages.append(current)
                current = block
            else:
                current = candidate

        # the last message is never full enough to be sent inside the loop
        messages.append(current)

        return messages

    @staticmethod
    def is_valid_discord_id(discord_id: object) -> bool:
        """
        Check that a value is a valid Discord ID before it is used in a database lookup.
        For CWE-89

        Discord IDs are positive integers that fit in 64 bits. Anything else,
        such as text containing SQL, is rejected. The database layer also sends
        values as query parameters, so this is an extra layer of protection.

        :param discord_id: The value to check.
        :type discord_id: object
        :return: True if the value is a valid Discord ID, False otherwise.
        :rtype: bool
        """
        # Reject booleans because bool is a subclass of int in python
        if not isinstance(discord_id, int) or isinstance(discord_id, bool):
            return False

        # Discord IDs are positive and fit in a signed 64-bit number (2**63 - 1 is
        # the largest), which is also the biggest value the database can store
        return 0 < discord_id < 2**63

    @staticmethod
    def submission_status(assignment: Mapping[str, Any] | None) -> str:
        """
        Get the submission status of an assignment.

        A submission made exactly at the deadline counts as on time.

        :param assignment: A dict with a "due" datetime and a "submitted_at" datetime (None if nothing was submitted).
        :type assignment: Mapping[str, Any] | None
        :raises ValueError: If the assignment is None or missing/has invalid dates.
        :return: "submitted", "late", or "not_submitted".
        :rtype: str
        """
        # make sure we were given a dict (or something like one) with both dates
        if not isinstance(assignment, Mapping):
            raise ValueError("assignment must be a dict with 'due' and 'submitted_at'")

        if "due" not in assignment or "submitted_at" not in assignment:
            raise ValueError("assignment is missing 'due' or 'submitted_at'")

        due = assignment["due"]
        submitted_at = assignment["submitted_at"]

        # the due date has to be a real date, but the submission date can be empty
        if not isinstance(due, datetime):
            raise ValueError("'due' must be a datetime")

        # nothing was turned in, so there is no date to compare
        if submitted_at is None:
            return "not_submitted"

        if not isinstance(submitted_at, datetime):
            raise ValueError("'submitted_at' must be a datetime or None")

        # python can't compare a date that has a timezone with one that doesn't,
        # so check first and give a clear error instead of a confusing crash
        if (due.tzinfo is None) != (submitted_at.tzinfo is None):
            raise ValueError(
                "'due' and 'submitted_at' must both have a timezone or both not"
            )

        # on or before the due date is on time, anything after it is late
        if submitted_at <= due:
            return "submitted"
        return "late"


# =====================================================================
# Assignment reminders
#
# Everything below is used by AssignmentReminders (/reminders,
# /announcement_dms, /notification_settings, /mute_course,
# /unmute_course, /test_notification) and the background loop that DMs
# reminders. Settings are stored with BackendConnection
# (NotificationSetting and SentNotification in backend/models.py).
#
# Upcoming work comes from the Canvas planner (/api/v1/planner/items)
# instead of /users/self/upcoming_events, because the planner accepts any
# date window (lead times up to two weeks), includes quizzes and graded
# discussions, and reports whether *this* user submitted.
# =====================================================================

log = logging.getLogger("nudgebot.reminders")

DISCORD_MESSAGE_LIMIT = 2000
DEFAULT_INTERVAL_MINUTES = 5

NOT_LINKED = "You haven't linked your Canvas account yet. Use /link to get started."

TOKEN_REJECTED = (
    "Canvas didn't accept your saved access token (it may have expired or been "
    "deleted). Create a new token in Canvas, run /link, and DM me only the new token."
)

CANVAS_UNREACHABLE = "Couldn't reach Canvas to check your account. Try again later."

TOKEN_REJECTED_DM = (
    "⚠️ I paused your NudgeBot reminders because Canvas stopped accepting your "
    "access token. Create a new token in Canvas, run /link, then turn reminders "
    "back on with `/reminders enabled:True`."
)


class CanvasAuthError(Exception):
    """
    CWE-306: raised when a user can't be authenticated with Canvas, so a
    critical function (one that uses their Canvas account) must not run.
    The message is safe to show to the user.
    """


def is_canvas_auth_error(error: BaseException) -> bool:
    """
    CWE-306: whether an error means Canvas rejected the access token (HTTP 401).

    :param error: An exception raised while calling the Canvas API.
    :type error: BaseException
    :rtype: bool
    """
    return (
        isinstance(error, httpx.HTTPStatusError) and error.response.status_code == 401
    )


def notify_interval_minutes() -> float:
    """
    How often the reminder loop checks Canvas, from the optional
    ``NOTIFY_INTERVAL_MINUTES`` setting in ``.env``. Blank or invalid
    values fall back to the default; the minimum is 1 minute.
    """
    try:
        minutes = float(
            os.environ.get("NOTIFY_INTERVAL_MINUTES") or DEFAULT_INTERVAL_MINUTES
        )
    except ValueError:
        minutes = DEFAULT_INTERVAL_MINUTES
    return max(minutes, 1.0)


def fit_discord_message(text: str) -> str:
    """Trim text to Discord's message length limit."""
    if len(text) <= DISCORD_MESSAGE_LIMIT:
        return text
    return text[: DISCORD_MESSAGE_LIMIT - 1] + "…"


def resolve_course(course: str, courses: dict[int, str]) -> tuple[int, str] | None:
    """
    Turn the course option of /mute_course into (course ID, name).

    :param course: A Canvas course ID (what autocomplete sends) or part of
        a course name (if the user typed instead of picking).
    :param courses: The user's courses, Canvas course ID -> name.
    """
    text = course.strip()
    if text.isdigit() and int(text) in courses:
        return int(text), courses[int(text)]
    for course_id, name in courses.items():
        if text.lower() in name.lower():
            return course_id, name
    return None


# limits on the lead times a user can set
MIN_LEAD_MINUTES = 5
MAX_LEAD_MINUTES = 14 * 24 * 60  # two weeks
MAX_LEAD_TIMES = 5

# what new users get when they turn reminders on without picking times
DEFAULT_LEAD_MINUTES = [24 * 60, 60]  # 1 day and 1 hour before

_UNIT_MINUTES = {"m": 1, "h": 60, "d": 24 * 60, "w": 7 * 24 * 60}
_LEAD_TOKEN = re.compile(r"^(\d+)\s*([mhdw])$")


class LeadTimeError(ValueError):
    """Raised when a user's lead time string can't be understood."""


def parse_lead_times(text: str) -> list[int]:
    """
    Turn a string like ``"1d, 2h 30m"`` into a list of minutes.

    Each lead time is a number followed by a unit: ``m`` (minutes),
    ``h`` (hours), ``d`` (days) or ``w`` (weeks). Lead times are
    separated by commas or spaces. Duplicates are removed and the result
    is sorted from longest to shortest.

    :param text: The text the user typed.
    :type text: str
    :return: Lead times in minutes, longest first.
    :rtype: list[int]
    :raises LeadTimeError: If the text is empty, a piece can't be parsed,
        a value is out of range, or there are too many lead times.
    """
    pieces = [p for p in re.split(r"[,\s]+", text.strip().lower()) if p]

    if not pieces:
        raise LeadTimeError("Give at least one lead time, like `1d` or `2h`.")

    minutes: set[int] = set()
    for piece in pieces:
        match = _LEAD_TOKEN.match(piece)
        if match is None:
            raise LeadTimeError(
                f"`{piece}` isn't a lead time. Use a number and a unit, "
                "like `30m`, `2h`, `1d` or `1w`."
            )

        value = int(match.group(1)) * _UNIT_MINUTES[match.group(2)]
        if not MIN_LEAD_MINUTES <= value <= MAX_LEAD_MINUTES:
            raise LeadTimeError(
                f"`{piece}` is out of range. Lead times must be between "
                f"{format_lead_time(MIN_LEAD_MINUTES)} and "
                f"{format_lead_time(MAX_LEAD_MINUTES)}."
            )
        minutes.add(value)

    if len(minutes) > MAX_LEAD_TIMES:
        raise LeadTimeError(f"You can set at most {MAX_LEAD_TIMES} lead times.")

    return sorted(minutes, reverse=True)


def format_lead_time(minutes: int) -> str:
    """
    Turn a number of minutes into short text, e.g. ``1500`` -> ``"1d 1h"``.

    :param minutes: Number of minutes.
    :type minutes: int
    :rtype: str
    """
    parts = []
    for unit, size in (("d", 24 * 60), ("h", 60), ("m", 1)):
        amount, minutes = divmod(minutes, size)
        if amount:
            parts.append(f"{amount}{unit}")
    return " ".join(parts) or "0m"


@dataclass(frozen=True)
class UpcomingAssignment:
    """
    The pieces of a Canvas assignment (or quiz / graded discussion) needed
    to send a reminder.

    :param item_id: Unique ID for the item, e.g. ``"assignment-123"`` or
        ``"quiz-45"`` (Canvas IDs are only unique within a type).
    :param name: Assignment name.
    :param course_id: Canvas course ID.
    :param course_name: Course name to show in the reminder.
    :param due_at: When the assignment is due (timezone aware).
    :param url: Link to the assignment on Canvas, if there is one.
    :param submitted: Whether the user already submitted it (or marked it
        done in their Canvas planner).
    """

    item_id: str
    name: str
    course_id: int
    course_name: str
    due_at: datetime
    url: str | None = None
    submitted: bool = False


@dataclass(frozen=True)
class DueReminder:
    """
    A reminder that should be sent now.

    :param assignment: The assignment the reminder is for.
    :param lead_minutes: The lead time that triggered it (the shortest one
        that has passed, so the message matches how close the deadline is).
    :param keys: Every sent-notification key to record once it is
        delivered. Several lead times can pass at once (for example when
        the bot was offline), and the user only gets one message for them.
    """

    assignment: UpcomingAssignment
    lead_minutes: int
    keys: tuple[str, ...]


def reminder_key(assignment: UpcomingAssignment, lead_minutes: int) -> str:
    """
    Key used to remember that a reminder was sent.

    The due date is part of the key, so if a professor moves the deadline
    the user is reminded again about the new one.
    """
    return f"{assignment.item_id}:{int(assignment.due_at.timestamp())}:{lead_minutes}"


def select_due_reminders(
    assignments: list[UpcomingAssignment],
    lead_times: list[int],
    now: datetime,
    already_sent: set[str],
    muted_course_ids: set[int] | None = None,
) -> list[DueReminder]:
    """
    Decide which assignment reminders should go out right now.

    A lead time "passes" once ``now >= due_at - lead``. For each
    assignment, every passed lead time that hasn't been sent yet is
    grouped into a single reminder, so a user never gets several
    messages for the same assignment at once.

    Assignments that are already submitted, already due, or in a muted
    course are skipped.

    :param assignments: The user's upcoming assignments.
    :param lead_times: The user's lead times in minutes.
    :param now: The current time (timezone aware).
    :param already_sent: Keys from :func:`reminder_key` already sent.
    :param muted_course_ids: Canvas course IDs the user muted.
    :return: Reminders to send, soonest deadline first.
    :rtype: list[DueReminder]
    """
    muted = muted_course_ids or set()
    reminders: list[DueReminder] = []

    for assignment in assignments:
        if assignment.submitted or assignment.course_id in muted:
            continue
        if assignment.due_at <= now:
            continue

        passed = [
            lead
            for lead in lead_times
            if now >= assignment.due_at - timedelta(minutes=lead)
        ]
        unsent = [
            lead
            for lead in passed
            if reminder_key(assignment, lead) not in already_sent
        ]
        if not unsent:
            continue

        reminders.append(
            DueReminder(
                assignment=assignment,
                lead_minutes=min(passed),
                keys=tuple(reminder_key(assignment, lead) for lead in unsent),
            )
        )

    reminders.sort(key=lambda r: r.assignment.due_at)
    return reminders


def format_reminder(reminder: DueReminder) -> str:
    """
    Build the DM text for an assignment reminder.

    Uses Discord timestamps (``<t:...>``) so each user sees the due date
    in their own time zone, the same way /assignments does.
    """
    a = reminder.assignment
    timestamp = int(a.due_at.timestamp())
    title = f"[{a.name}]({a.url})" if a.url else a.name

    return (
        f"⏰ **Reminder:** {title} is due <t:{timestamp}:R>\n"
        f"Course: `{a.course_name}`\n"
        f"Due: <t:{timestamp}:F>"
    )


_TAG = re.compile(r"<[^>]+>")
_BLANK_LINES = re.compile(r"\n\s*\n+")


def html_to_text(message: str | None, limit: int = 1500) -> str:
    """
    Make a Canvas announcement body (HTML) readable in Discord.

    This is a simple tag strip, not a full HTML converter, which is
    enough for a preview with a link back to Canvas.

    :param message: The HTML body from Canvas.
    :param limit: Maximum length; longer text is cut with "…".
    """
    if not message:
        return ""

    text = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>", "\n", message)
    text = html.unescape(_TAG.sub("", text))
    text = _BLANK_LINES.sub("\n\n", text).strip()

    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text


def format_announcement(
    title: str,
    course_name: str,
    message: str | None,
    url: str | None,
    ping_everyone: bool = False,
) -> str:
    """
    Build the Discord text for a Canvas announcement.

    Used both for personal DMs and for the course channels that
    professors set up with /setup_announcements.
    """
    header = f"📢 **{course_name}: {title}**"
    if ping_everyone:
        header = f"@everyone\n{header}"

    lines = [header]
    body = html_to_text(message)
    if body:
        lines.append(body)
    if url:
        lines.append(f"[Read on Canvas]({url})")

    return "\n\n".join(lines)


CANVAS_BASE_URL = "https://canvas.ou.edu"

# planner item types that have a due date worth reminding about
REMINDABLE_TYPES = {"assignment", "quiz", "discussion_topic"}


def parse_canvas_date(value: Any) -> datetime | None:
    """Parse a Canvas ISO 8601 timestamp, returning None if it's missing or bad."""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _absolute_url(url: Any) -> str | None:
    """Planner ``html_url`` values are sometimes relative (``/courses/1/...``)."""
    if not isinstance(url, str) or not url:
        return None
    if url.startswith("/"):
        return CANVAS_BASE_URL + url
    return url


def planner_item_to_assignment(
    item: dict[str, Any], course_names: dict[int, str]
) -> UpcomingAssignment | None:
    """
    Convert one Canvas planner item into an :class:`UpcomingAssignment`.

    Returns None for items that can't be reminded about (planner notes,
    calendar events, items without a due date, etc.).

    :param item: One element of the ``/planner/items`` response.
    :param course_names: Canvas course ID -> course name.
    """
    plannable_type = item.get("plannable_type")
    if plannable_type not in REMINDABLE_TYPES:
        return None

    plannable = item.get("plannable")
    if not isinstance(plannable, dict):
        plannable = {}

    due_at = parse_canvas_date(plannable.get("due_at")) or parse_canvas_date(
        item.get("plannable_date")
    )
    if due_at is None:
        return None

    plannable_id = item.get("plannable_id")
    if plannable_id is None:
        return None

    try:
        course_id = int(item.get("course_id") or 0)
    except (TypeError, ValueError):
        course_id = 0

    course_name = (
        course_names.get(course_id) or item.get("context_name") or "Unknown Course"
    )

    # submissions is False when there's nothing to submit, otherwise a dict
    submissions = item.get("submissions")
    submitted = isinstance(submissions, dict) and bool(
        submissions.get("submitted") or submissions.get("excused")
    )

    # the user can also check items off in their Canvas planner
    override = item.get("planner_override")
    if isinstance(override, dict) and override.get("marked_complete"):
        submitted = True

    name = plannable.get("title") or plannable.get("name") or "Unnamed Assignment"

    return UpcomingAssignment(
        item_id=f"{plannable_type}-{plannable_id}",
        name=str(name),
        course_id=course_id,
        course_name=str(course_name),
        due_at=due_at,
        url=_absolute_url(item.get("html_url")),
        submitted=submitted,
    )


class CanvasFeed:
    """
    Small wrapper around the Canvas endpoints the notifier needs.

    One instance is shared by the notifier loop; it keeps a single
    ``httpx.AsyncClient`` so connections are reused across users.

    :param base_url: Canvas base URL, e.g. ``https://canvas.ou.edu``.
    :param timeout: Request timeout in seconds.
    """

    def __init__(self, base_url: str = CANVAS_BASE_URL, timeout: float = 20.0):
        self.base_url = base_url.rstrip("/")
        self._http = httpx.AsyncClient(timeout=timeout)

    async def close(self) -> None:
        await self._http.aclose()

    async def _get(self, api_key: str, path: str, params: Any = None) -> Any:
        response = await self._http.get(
            f"{self.base_url}/api/v1{path}",
            headers={"Authorization": f"Bearer {api_key}"},
            params=params,
        )
        response.raise_for_status()
        return response.json()

    async def verify_token(self, api_key: str) -> bool:
        """
        CWE-306: ask Canvas whether an access token is valid, by requesting
        the profile of the user it belongs to (``/users/self``).

        :param api_key: The Canvas access token to check.
        :type api_key: str
        :return: True if Canvas accepts the token, False if Canvas rejects it (401).
        :rtype: bool
        :raises httpx.HTTPError: If Canvas can't be reached or returns another error.
        """
        response = await self._http.get(
            f"{self.base_url}/api/v1/users/self",
            headers={"Authorization": f"Bearer {api_key}"},
        )
        if response.status_code == 401:
            return False
        response.raise_for_status()
        return True

    async def get_courses(self, api_key: str) -> dict[int, str]:
        """Return the user's active courses as Canvas course ID -> name."""
        data = await self._get(
            api_key,
            "/courses",
            {"per_page": "100", "enrollment_state": "active"},
        )
        return {
            int(c["id"]): c.get("name") or c.get("course_code") or "Unnamed Course"
            for c in data
            if isinstance(c, dict) and "id" in c
        }

    async def get_upcoming_assignments(
        self,
        api_key: str,
        course_names: dict[int, str],
        now: datetime,
        window: timedelta,
    ) -> list[UpcomingAssignment]:
        """
        Fetch work due between ``now`` and ``now + window``.

        :param window: How far ahead to look. Should be at least the
            user's longest lead time.
        """
        data = await self._get(
            api_key,
            "/planner/items",
            {
                "start_date": now.astimezone(timezone.utc).isoformat(),
                "end_date": (now + window).astimezone(timezone.utc).isoformat(),
                "per_page": "100",
            },
        )

        results = []
        for item in data if isinstance(data, list) else []:
            if not isinstance(item, dict):
                continue
            assignment = planner_item_to_assignment(item, course_names)
            if assignment is not None:
                results.append(assignment)
        return results

    async def get_announcements(
        self, api_key: str, course_ids: list[int], since: datetime
    ) -> list[dict[str, Any]]:
        """
        Fetch announcements posted since ``since`` in the given courses.

        :return: Raw Canvas announcement objects (``id``, ``title``,
            ``message``, ``posted_at``, ``html_url``, ``context_code``),
            oldest first.
        """
        if not course_ids:
            return []

        params: list[tuple[str, str]] = [
            ("context_codes[]", f"course_{cid}") for cid in course_ids
        ]
        params += [
            ("start_date", since.astimezone(timezone.utc).isoformat()),
            ("end_date", datetime.now(timezone.utc).isoformat()),
            ("per_page", "50"),
        ]

        data = await self._get(api_key, "/announcements", params)
        announcements = (
            [a for a in data if isinstance(a, dict)] if isinstance(data, list) else []
        )

        def posted(a: dict[str, Any]) -> datetime:
            return parse_canvas_date(a.get("posted_at")) or since

        announcements.sort(key=posted)
        return announcements


def course_id_from_context(context_code: Any) -> int | None:
    """Turn ``"course_123"`` into ``123``."""
    if isinstance(context_code, str) and context_code.startswith("course_"):
        rest = context_code[len("course_") :]
        if rest.isdigit():
            return int(rest)
    return None


# DM a user: (discord_id, text) -> True if it was delivered
SendDM = Callable[[int, str], Awaitable[bool]]

# how far back to re-check for announcements, in case one shows up in
# Canvas a little after its posted_at time (dedup keys stop repeats)
ANNOUNCEMENT_OVERLAP = timedelta(days=1)

# forget sent-notification records after this long (must be longer than
# the max lead time and the announcement overlap)
SENT_RETENTION = timedelta(days=30)


class ReminderNotifier:
    """
    Checks Canvas and DMs every user whatever reminders are due.

    It doesn't import anything from Discord: the bot passes in a function
    that DMs a user, which keeps this class easy to unit test with fakes.

    Every run (every few minutes, see :meth:`AssignmentReminders.register_commands`) it:

    1. sends due assignment reminders to users who turned them on,
    2. DMs new Canvas announcements to users who turned those on.

    :param backend: The bot's :class:`backend.backend.BackendConnection`.
    :param feed: Canvas access, normally a :class:`CanvasFeed`.
    :param send_dm: Function that DMs a Discord user.
    :param clock: Returns the current time; tests replace it.
    """

    def __init__(
        self,
        backend: Any,
        feed: Any,
        send_dm: SendDM,
        clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ):
        self.backend = backend
        self.feed = feed
        self.send_dm = send_dm
        self.clock = clock
        self._last_prune: datetime | None = None

    async def run_once(self) -> None:
        """
        Do one full pass. Errors for one user are logged and skipped so
        they can't stop everyone else's notifications.
        """
        for settings in self.backend.get_active_notification_settings():
            try:
                await self.notify_user(settings)
            except Exception:
                log.exception("Notifications failed for user %s", settings.discord_id)

        # clean up old sent-notification records about once a day
        now = self.clock()
        if self._last_prune is None or now - self._last_prune > timedelta(days=1):
            self.backend.prune_sent_notifications(now - SENT_RETENTION)
            self._last_prune = now

    async def notify_user(self, settings: Any) -> None:
        """Send one user any reminders and announcement DMs that are due."""
        user = self.backend.get_user(discord_id=settings.discord_id)
        if user is None or not user.access_token:
            return
        api_key = str(user.access_token)

        now = self.clock()

        # CWE-306: if Canvas rejects the stored token, stop using it
        try:
            courses = await self.feed.get_courses(api_key)
        except Exception as e:
            if is_canvas_auth_error(e):
                await self._pause_for_rejected_token(settings)
                return
            raise

        if settings.reminders_enabled and settings.lead_times:
            delivered = await self._send_reminders(settings, api_key, courses, now)
            if not delivered:
                return  # DMs are closed; don't try announcements either

        if settings.announcements_enabled:
            await self._send_announcement_dms(settings, api_key, courses, now)

    async def _pause_for_rejected_token(self, settings: Any) -> None:
        """
        CWE-306: Canvas rejected a user's access token, so the bot can no
        longer authenticate as them. Turn their notifications off (their lead
        times and muted courses are kept) so the loop stops sending the bad
        token to Canvas every few minutes, and tell them how to fix it.
        """
        log.info(
            "Canvas rejected the token for %s; pausing notifications",
            settings.discord_id,
        )
        self.backend.update_notification_settings(
            settings.discord_id,
            reminders_enabled=False,
            announcements_enabled=False,
        )
        await self.send_dm(settings.discord_id, TOKEN_REJECTED_DM)

    async def _send_reminders(
        self, settings: Any, api_key: str, courses: dict[int, str], now: datetime
    ) -> bool:
        """
        :return: False if a DM couldn't be delivered (user blocked DMs).
        """
        # look a bit past the longest lead time
        window = timedelta(minutes=max(settings.lead_times)) + timedelta(hours=1)
        assignments = await self.feed.get_upcoming_assignments(
            api_key, courses, now, window
        )

        candidate_keys = [
            reminder_key(assignment, lead)
            for assignment in assignments
            for lead in settings.lead_times
        ]
        already_sent = self.backend.filter_sent_notifications(
            settings.discord_id, "reminder", candidate_keys
        )

        for reminder in select_due_reminders(
            assignments,
            settings.lead_times,
            now,
            already_sent,
            settings.muted_courses,
        ):
            if not await self.send_dm(settings.discord_id, format_reminder(reminder)):
                return False
            self.backend.mark_notifications_sent(
                settings.discord_id, "reminder", reminder.keys
            )
        return True

    async def _send_announcement_dms(
        self, settings: Any, api_key: str, courses: dict[int, str], now: datetime
    ) -> None:
        since = settings.announcements_since or now

        course_ids = [cid for cid in courses if cid not in settings.muted_courses]
        announcements = await self.feed.get_announcements(api_key, course_ids, since)
        already_sent = self.backend.filter_sent_notifications(
            settings.discord_id,
            "announcement",
            [str(a.get("id")) for a in announcements],
        )

        for announcement in announcements:
            key = str(announcement.get("id"))
            if key in already_sent:
                continue

            posted = parse_canvas_date(announcement.get("posted_at"))
            if posted is not None and posted < since:
                continue

            course_id = course_id_from_context(announcement.get("context_code"))
            text = format_announcement(
                title=str(announcement.get("title") or "New announcement"),
                course_name=courses.get(course_id or 0, "Canvas"),
                message=announcement.get("message"),
                url=announcement.get("html_url"),
            )
            if not await self.send_dm(settings.discord_id, text):
                return
            self.backend.mark_notifications_sent(
                settings.discord_id, "announcement", [key]
            )

        # move the window forward, keeping some overlap for late arrivals
        new_since = now - ANNOUNCEMENT_OVERLAP
        if (
            settings.announcements_since is None
            or new_since > settings.announcements_since
        ):
            self.backend.update_notification_settings(
                settings.discord_id, announcements_since=new_since
            )
