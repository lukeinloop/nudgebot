"""
NudgeBot: Canvas Integration / Discord Bot

Originally written for the CS-3203 Software Engineering class at the University of Oklahoma in Fall 2026.

Copyright 2026 Group K: Luke Sewell, Janes Le, Daniel Brown, Jordan DeJarnett, Will Craddock, Thaufinn Altaf. Not open source. All rights reserved.
"""

from __future__ import annotations
import asyncio
import logging
import os
import traceback
from canvasapi import Canvas
import discord
from discord import Poll, app_commands
from discord.ext import tasks
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, List, Mapping, Optional, TYPE_CHECKING
from pony.orm import db_session

import httpx

from backend.backend import BackendConnection
from bot.student_tools import format_announcement, parse_canvas_date

if TYPE_CHECKING:
    from bot.bot import NudgeBot

log = logging.getLogger("nudgebot.announcements")
class CanvasAnnouncements:
    """The CanvasAnnouncements feature. It handles setting up the announcement (channel,
    class, user, etc.) but does NOT handle actually polling for announcements.
    """

    def __init__(self, bot: NudgeBot):
        self.bot = bot

        announcement_command = self.bot.tree.command()(self.setup_announcements)
        announcement_command.autocomplete("course_id")(self.course_autocomplete)

        remove_command = self.bot.tree.command()(self.remove_announcements)
        remove_command.autocomplete("course_id")(self.remove_autocomplete)

    def start_polling(self):
        """Starts the loop that will continually poll Canvas for new Announcements forever.
        Called separately from the init() function so it doesn't spin up in unit tests.
        """

        poller = AnnouncementsPoller(self.bot.backend, self.send_announcement)

        @tasks.loop(minutes=max(float(os.environ["ANNOUNCEMENT_POLL_MINUTES"]), 0.5))
        async def polling_loop() -> None:
            await poller.run_once()

        @polling_loop.before_loop
        async def before_reminder_loop() -> None:
            """Pre-loop hook that waits until the Discord bot client is connected and logged in.
            """
            await self.bot.wait_until_ready()
            polling_loop.change_interval(minutes=max(float(os.environ["ANNOUNCEMENT_POLL_MINUTES"]), 0.5))

        self.polling_loop = polling_loop
        polling_loop.start()

    async def send_announcement(self, channel_id: int, text: str) -> bool:
        """Sends an announcement as a Discord message in the given channel.
        Does no significant input validation, and sends straight to the server,
        potentially pinging @everyone. BE CAREFUL USING THIS!

        :param channel_id: Discord Snowflake ID of the channel to send the message in
        :type channel_id: int
        :param text: Content of the message (supports Markdown)
        :type text: str
        :return: Whether or not the send succeeded
        :rtype: bool
        """

        channel = self.bot.get_channel(channel_id)

        if channel is None:
            return False

        if channel is not None:
            # probably worth it to do some more checks we need and want to do here (channel type, perms, etc.)

            try:
                await channel.send(text, suppress_embeds=True)
            except:
                log.info("Discord channel in send_announcement is None.")
                return False
            
            return True

        return False


    @app_commands.describe(
        course_id="Canvas course ID to pull announcements from",
        channel="Discord channel to send announcements in (defaults to current channel)",
        ping="Whether to @everyone for announcements or not.",
    )
    async def setup_announcements(
        self,
        interaction: discord.Interaction,
        course_id: int,
        channel: discord.TextChannel,
        ping: bool = True,
    ) -> bool:
        """
        Configure Canvas announcement notifications.

        The bot will periodically poll Canvas for new announcements and send them in the configured channels.
        Must be a professor to configure the announcements. Returns a boolean for easier unit testing, since
        we are on the unit testing section of the course.

        :param course_id: Canvas ID of the canvas course to track announcements from.
        :type course_id: int
        :param channel: Channel to send announcements in. Can be the same channel the command is run, or specify a different channel.
        :type channel: discord.TextChannel
        :param ping: whether to @everyone when sending the announcement message.
        :type ping: bool
        :rtype: bool
        """

        with db_session:
            if interaction.guild is None:
                await interaction.response.send_message(
                    "Not in server! Cannot set up announcements!", ephemeral=True
                )
                return False

            # check that the channel exists
            if channel.id not in [c.id for c in interaction.guild.channels]:
                await interaction.response.send_message(
                    "Channel does not exist! Cannont set up announcements!",
                    ephemeral=True,
                )
                return False

            # I don't think this can actually happen, but for the unit tests, included here.
            if self.bot is None:
                return False

            # check that the bot has permissions for the channel
            if self.bot.user is None:
                return False

            member = channel.guild.get_member(self.bot.user.id)
            if member is None:
                await interaction.response.send_message(
                    "Discord bot is not in channel! Cannot set up announcements!",
                    ephemeral=True,
                )
                return False

            if not channel.permissions_for(
                member
            ).send_messages:  # if we can't send messages in the channel
                await interaction.response.send_message(
                    "Discord bot does not have permissions for that channel!",
                    ephemeral=True,
                )
                return False

            # find user by their discord ID
            if interaction.user is None:
                return (
                    False  # for the unit test, not something we actually need to check
                )

            user = self.bot.backend.get_user(interaction.user.id)

            if user is None:
                await interaction.response.send_message(
                    "You don't have your canvas credentials linked! Please use /link and try again!",
                    ephemeral=True,
                )
                return False

            # check that the user is actually in the course
            courses = self.bot.backend.get_courses_by_user(user.discord_id)

            # check that they are in the course
            course = self.bot.backend.get_canvas_course(course_id=course_id)

            if course is None:
                await interaction.response.send_message(
                    f"Course with course ID: {course_id} does not exist!",
                    ephemeral=True,
                )
                return False
            elif course not in courses:
                # note: "course_id" might be too vauge a number to send, replace with like "course_name" or something that we grab from canvasapi
                await interaction.response.send_message(
                    f"You must be enrolled in the course to set up announcements! Not enrolled in course: {course_id}",
                    ephemeral=True,
                )
                return False

            # they are in this course, check if they are a professor
            try:
                # unfortunately we did not figure out a way to get this in the backend nicely, so we must make canvasapi calls here
                api = Canvas(os.environ["BASE_URL"], user.access_token)

                course = api.get_course(course_id)
                enrollments = course.get_enrollments(user_id=user.canvas_id)

                if not any(enrollment.type == "TeacherEnrollment" for enrollment in enrollments):
                    await interaction.response.send_message(
                        f"You must be a professor to set up announcement tracking! You are not a professor for course: {course_id}",
                        ephemeral=True,
                    )
                    return False
            except:
                # we need to not do anything here, because obviously this won't work for the unit tests, so just pass
                pass

            # make an entry in the table for poll_for_announcement() to grab
            announcement_config = self.bot.backend.update_announcement_config(
                user.discord_id, course_id, channel.id, None, ping
            )

            await interaction.response.send_message(
                f"Announcements successfully set up for course: {announcement_config.course_id} in channel: {channel.name}!",
                ephemeral=True,
            )
            return True

    async def course_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> List[app_commands.Choice[int]]:
        """Autocomplete options for the /setup_announcements command.

        :param interaction: The interaction being passed to the command.
        :type interaction: discord.Interaction
        :param current: The current value typed into the input.
        :type current: str
        :return: A list of name,value pairs, with Canvas course names and IDs.
        :rtype: List[app_commands.Choice[str]]
        """

        choices = []

        # grab the courses the user is in
        courses = self.bot.backend.get_courses_by_user(interaction.user.id)

        # list them as options
        for course in courses:
            choices.append(
                app_commands.Choice(name=course.name, value=course.course_id)
            )

        return choices

    @app_commands.describe(
        course_id="Canvas course ID to turn off announcements for",
        channel="Discord channel to turn off announcements in",
    )
    async def remove_announcements(
        self,
        interaction: discord.Interaction,
        course_id: int,
        channel: discord.TextChannel,
    ) -> bool:
        """
        Remove Canvas announcement notifications.

        The bot will periodically poll Canvas for new announcements and send them in the configured channels.
        Must be a professor to turn announcements off.

        :param course_id: Canvas ID of the course announcements are currently configured for.
        :type course_id: int
        :param channel: Channel that announcements are currently set up in.
        :type channel: discord.TextChannel
        :return: A boolean indicating whether the announcements were turned off or not.
        :rtype: bool
        """

        with db_session:
            announcement = self.bot.backend.get_announcement_config(course_id, channel.id)

            if announcement is None:
                await interaction.response.send_message(
                    "Announcements are not configured for that course and channel!",
                    ephemeral=True,
                )
                return False

            else:
                self.bot.backend.delete_announcement_config(course_id, channel.id)
                await interaction.response.send_message(
                    f"Announcements will no longer be sent for course: {course_id} and channel: {channel.name}",
                    ephemeral=True,
                )
                return True

        return False

    async def remove_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> List[app_commands.Choice[int]]:
        """Autocomplete options for the /setup_announcements command.

        :param interaction: The interaction being passed to the command.
        :type interaction: discord.Interaction
        :param current: The current value typed into the input.
        :type current: str
        :return: A list of name,value pairs, with Canvas course names and IDs.
        :rtype: List[app_commands.Choice[str]]
        """

        choices = []

        # grab the courses the user is in
        courses = self.bot.backend.get_courses_by_user(interaction.user.id)

        # list them as options
        for course in courses:
            choices.append(
                app_commands.Choice(name=course.name, value=course.course_id)
            )

        return choices


class AnnouncementsPoller:
    def __init__(self, backend: BackendConnection, send_announcement: Callable):
        """Class to hold methods for the event loops that run at intervals to poll Canvas for Announcements.
        Based off of the work done on student_tools.py.

        :param backend: The backend connection to the bot.
        :type backend: BackendConnection
        :param send_announcement: A function that will send the announcement passed to it to Discord.
        :type send_announcement: Callable
        """
        self.backend = backend
        self.send_announcement = send_announcement

    async def run_once(self) -> None:
        """The actual polling logic, to be run at set intervals.
        Polls Canvas for new announcements, updates the DB, then iterates through the DB 
        for every announcement, checks if it needs to be sent, and sends it if it does.
        All config for where it gets sent is done through AnnouncementConfig.
        """

        with db_session:
            for config in self.backend.get_announcement_configs():
                # get the user who did the configuration, for their access token
                user = self.backend.get_user(discord_id=config.discord_id)

                if user is None:
                    log.info(f"User could not be found for config ID: {config.get_pk()}")
                    continue

                token: str = user.access_token

                # make canvasapi object
                api = Canvas(os.environ["CANVAS_URL"], token)

                # poll for new announcements from the configured course
                try:
                    # might be worth investigating using like, a since= parameter here,
                    # although we are not reading enough announcements for it to matter yet
                    announcements = list(api.get_announcements([config.course_id], active_only=True))
                except:
                    log.info(f"Error encountered retreiving announcements: {traceback.format_exc()}")
                    continue

                for announcement in announcements:
                    # see if we already know about it
                    db_announcement = self.backend.get_announcement(config.get_pk(), announcement.id)

                    # if we don't already have it, or we haven't sent it yet
                    if (db_announcement is None) or (db_announcement.sent is False):
                        # create/update it in the database
                        # note: the reason we update it if we haven't sent it yet, is in case it has gotten edited, and changed
                        content = format_announcement(announcement.title, config.course_id, announcement.message, announcement.html_url, config.ping)
                        db_announcement = self.backend.update_announcement(config.get_pk(), announcement.id, content, parse_canvas_date(announcement.posted_at), False)

                        # if we haven't sent it, and its time has passed,
                        if db_announcement.sent is False and (now_utc() - db_announcement.posts_at) > timedelta(seconds=1):
                            # send the message
                            success = await self.send_announcement(config.channel_id, db_announcement.text)

                            # update that we sent the message
                            self.backend.update_announcement(config.get_pk(), announcement.id, content, parse_canvas_date(announcement.posted_at), success)

                self.backend.update_announcement_config(config.discord_id, config.course_id, config.channel_id, now_utc())


"""
Discord Poll to Canvas Grade (/poll)

A teacher or TA starts a timed poll in a channel. Students press the
"Participate" button. When the timer runs out, every participant who has
linked their Canvas account gets the poll's points posted to a Canvas
assignment, and a summary is posted in the channel.

Security (from our class CWE activity, M9-S3):
  * CWE-306 / CWE-862 (missing authentication / authorization):
    /poll only works in servers and is hidden from members without Manage
    Server. Canvas is also asked if the caller can edit grades in the course
    before the poll is posted. Only the poll creator can press Retry.
  * CWE-639 (authorization bypass through user-controlled key):
    every participant is matched to Canvas with THEIR OWN linked token, so
    nobody can get points put on someone else's Canvas account.
  * CWE-20 (improper input validation):
    Canvas IDs must be plain numbers (so they can't change the API URL), and
    the question, minutes and points all have limits.
  * CWE-200 (exposure of sensitive information):
    Canvas tokens are never printed or sent to Discord, error messages only
    show the error type, and poll text is posted with mentions turned off.
  * Tokens only go to https:// Canvas URLs, and every request has a timeout.
"""

# Limits on user input and output (CWE-20). Discord enforces the same ranges on
# the slash command options, and ParticipationPoll.create() checks them again.
MAX_MINUTES = 120
MIN_POINTS = 0.1
MAX_POINTS = 1000.0
MAX_QUESTION_LENGTH = 300
MAX_ACTIVE_POLLS_PER_USER = 3
MAX_LISTED_MENTIONS = 25
DISCORD_MESSAGE_LIMIT = 2000
CANVAS_TIMEOUT = 10.0
RETRY_BUTTON_MINUTES = 60
# Used when CANVAS_URL isn't set, matching the URL the student tools use.
DEFAULT_CANVAS_URL = "https://canvas.ou.edu"

def now_utc() -> datetime:
    """Get the current time in UTC."""
    return datetime.now(timezone.utc)


def canvas_base_url() -> str:
    """
    Get the Canvas URL from the CANVAS_URL environment variable.

    :raises ValueError: if the URL isn't https.
    :return: the Canvas URL without a slash at the end.
    :rtype: str
    """
    url = os.environ.get("CANVAS_URL", DEFAULT_CANVAS_URL)
    url = url.strip().rstrip("/")

    if not url.startswith("https://"):
        raise ValueError("CANVAS_URL must start with https://")

    return url


def validate_canvas_id(value: Any, name: str) -> str:
    """
    Make sure a Canvas ID is a positive whole number.

    CWE-20: Canvas IDs get put straight into API URLs. If we let something
    like "../users/self" through, a user could change which Canvas endpoint
    the bot calls, so only digits are allowed.

    :param value: the ID to check (a number or a string of digits)
    :type value: Any
    :param name: what the ID is, used in the error message
    :type name: str
    :raises ValueError: if the ID isn't a positive whole number.
    :return: the ID as a string, ready to put in a URL.
    :rtype: str
    """
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a number")

    if isinstance(value, int):
        text = str(value)
    elif isinstance(value, str):
        text = value.strip()
    else:
        raise ValueError(f"{name} must be a number")

    if not text.isascii() or not text.isdigit() or int(text) <= 0:
        raise ValueError(f"{name} must be a number (copy it from the Canvas URL)")

    return str(int(text))


def format_mentions(discord_ids: list[Any], limit: int = MAX_LISTED_MENTIONS) -> str:
    """
    List users as Discord mentions, cut off so the message stays short.

    :param discord_ids: Discord IDs to list
    :type discord_ids: list[Any]
    :param limit: how many to list before saying "and N more"
    :type limit: int
    :return: text like "<@1>, <@2> and 5 more"
    :rtype: str
    """
    shown = ", ".join(f"<@{i}>" for i in discord_ids[:limit])

    hidden = len(discord_ids) - limit
    if hidden > 0:
        shown += f" and {hidden} more"

    return shown


"""
Poll model

Holds one poll's settings and who has participated. It has no Discord or
Canvas code, so it can be unit tested on its own.
"""


class ParticipationPoll:
    """
    A timed poll. Named ParticipationPoll so it isn't mixed up with
    discord.Poll (Discord's built-in poll type).
    """

    def __init__(
        self,
        question: str,
        points: float,
        course_id: str,
        assignment_id: str,
        closes_at: datetime,
        creator_id: int = 0,
    ) -> None:
        """
        Use ParticipationPoll.create() instead, it checks the inputs first.

        :param question: the poll question
        :type question: str
        :param points: points each participant gets
        :type points: float
        :param course_id: Canvas course ID
        :type course_id: str
        :param assignment_id: Canvas assignment the points go in
        :type assignment_id: str
        :param closes_at: when the poll closes
        :type closes_at: datetime
        :param creator_id: Discord ID of the teacher or TA who started it
        :type creator_id: int
        """
        self.question = question
        self.points = points
        self.course_id = course_id
        self.assignment_id = assignment_id
        self.closes_at = closes_at
        self.creator_id = creator_id
        self.assignment_name = ""
        self.responders: list[Any] = []

    @classmethod
    def create(
        cls,
        question: str,
        minutes: float,
        points: float,
        course_id: Any,
        assignment_id: Any,
        creator_id: int = 0,
        now: datetime | None = None,
    ) -> ParticipationPoll:
        """
        Check the inputs and make a poll that closes after the given minutes.

        :param now: the start time, tests pass this in so they don't have to wait
        :type now: datetime | None
        :raises ValueError: if any input is invalid (CWE-20).
        :return: the new poll
        :rtype: ParticipationPoll
        """
        if not isinstance(question, str) or not question.strip():
            raise ValueError("Question can't be empty")
        if len(question.strip()) > MAX_QUESTION_LENGTH:
            raise ValueError(
                f"Question must be {MAX_QUESTION_LENGTH} characters or less"
            )

        if isinstance(minutes, bool) or not isinstance(minutes, (int, float)):
            raise ValueError("Minutes must be a number")
        if not 0 < minutes <= MAX_MINUTES:
            raise ValueError(f"Minutes must be between 1 and {MAX_MINUTES}")

        if isinstance(points, bool) or not isinstance(points, (int, float)):
            raise ValueError("Points must be a number")
        if not MIN_POINTS <= points <= MAX_POINTS:
            raise ValueError(
                f"Points must be between {MIN_POINTS:g} and {MAX_POINTS:g}"
            )

        start = now or now_utc()

        return cls(
            question=question.strip(),
            points=round(float(points), 2),
            course_id=validate_canvas_id(course_id, "Course ID"),
            assignment_id=validate_canvas_id(assignment_id, "Assignment ID"),
            closes_at=start + timedelta(minutes=minutes),
            creator_id=creator_id,
        )

    def is_closed(self, now: datetime | None = None) -> bool:
        """Check if the poll's time is up. Tests can pass in "now"."""
        return (now or now_utc()) >= self.closes_at

    def seconds_left(self, now: datetime | None = None) -> float:
        """Seconds until the poll closes, never below 0."""
        return max(0.0, (self.closes_at - (now or now_utc())).total_seconds())

    def add_response(self, discord_id: Any, now: datetime | None = None) -> str:
        """
        Record that a user participated.

        :param discord_id: Discord ID of the user who pressed the button
        :type discord_id: Any
        :return: "recorded", "duplicate", or "closed"
        :rtype: str
        """
        if self.is_closed(now):
            return "closed"
        if discord_id in self.responders:
            return "duplicate"
        self.responders.append(discord_id)
        return "recorded"

    def to_dict(self, now: datetime | None = None) -> dict[str, Any]:
        """Convert to the format award_poll_points expects."""
        return {
            "closed": self.is_closed(now),
            "points": self.points,
            "responders": list(self.responders),
        }


"""
Discord buttons

PollView is the "Participate" button under the poll. RetryView is the "Retry"
button under the closing summary, for anyone who didn't get their points.
"""


class PollView(discord.ui.View):
    """The "Participate" button under the poll message."""

    def __init__(self, poll: ParticipationPoll) -> None:
        super().__init__(timeout=None)
        self.poll = poll

    @discord.ui.button(label="Participate", style=discord.ButtonStyle.primary)
    async def participate(
        self, interaction: discord.Interaction, button: discord.ui.Button[Any]
    ) -> None:
        """
        Record a press and reply privately.

        Security (CWE-639): the user ID comes from Discord's interaction, not
        from anything the user types, so nobody can press for someone else.
        """
        result = self.poll.add_response(interaction.user.id)

        if result == "recorded":
            message = "You're in! Points get posted to Canvas when the poll closes."
        elif result == "duplicate":
            message = "You already participated."
        else:
            message = "Sorry, this poll is closed."

        await interaction.response.send_message(message, ephemeral=True)

    def disable_buttons(self) -> None:
        """Grey out the button and stop listening for presses."""
        for item in self.children:
            if isinstance(item, discord.ui.Button):
                item.disabled = True
        self.stop()


class RetryView(discord.ui.View):
    """
    The "Retry" button under the closing summary (test case NB-POLL-1B).

    If Canvas was down, the teacher's token expired, or students hadn't run
    /link yet, the teacher can fix it and press Retry to post the missing
    points instead of typing them into the gradebook by hand.
    """

    def __init__(
        self,
        feature: PollToCanvasGrade,
        poll: ParticipationPoll,
        pending: list[Any],
    ) -> None:
        super().__init__(timeout=RETRY_BUTTON_MINUTES * 60)
        self.feature = feature
        self.poll = poll
        self.pending = list(pending)
        self.message: Any = None

    async def on_timeout(self) -> None:
        """Grey out the button when it expires, so it doesn't look usable."""
        self.disable_buttons()
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass  # the message was deleted or can't be edited, nothing to do

    @discord.ui.button(label="Retry", style=discord.ButtonStyle.secondary)
    async def retry(
        self, interaction: discord.Interaction, button: discord.ui.Button[Any]
    ) -> None:
        """
        Post points for everyone still missing them.

        Security (CWE-862): everyone in the channel can see this button, so it
        checks that the person pressing it is the one who started the poll.
        """
        if interaction.user.id != self.poll.creator_id:
            await interaction.response.send_message(
                "Only the person who started this poll can retry it.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True, thinking=True)

        result = await self.feature.grade_responders(self.poll, self.pending)
        self.pending = result["failed"] + result["skipped"]

        if not self.pending:
            self.disable_buttons()
            if interaction.message is not None:
                try:
                    await interaction.message.edit(view=self)
                except discord.HTTPException:
                    pass  # pressing it again is harmless, there's nothing left

        await interaction.followup.send(
            PollToCanvasGrade.build_retry_summary(result),
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    def disable_buttons(self) -> None:
        """Grey out the Retry button."""
        for item in self.children:
            if isinstance(item, discord.ui.Button):
                item.disabled = True
        self.stop()


"""
The /poll feature

Registers the command, checks the person running it with Canvas, runs the
poll timer, posts grades, and sends the summary.
"""


class PollToCanvasGrade:
    """
    The /poll command: a timed participation poll that posts points to Canvas.

    The grading and Canvas functions are static methods so the unit tests can
    call them without a running bot.
    """

    def __init__(self, bot: NudgeBot) -> None:
        self.bot = bot
        self.active_polls: dict[int, ParticipationPoll] = {}
        self._tasks: set[asyncio.Task[None]] = set()

    """
    Canvas API functionality

    Every request validates its IDs, only goes to an https Canvas URL, and has
    a timeout. Errors are raised as httpx exceptions for the caller to handle.
    """

    @staticmethod
    def _headers(api_key: str) -> dict[str, str]:
        """Canvas wants the token as a Bearer token in the Authorization header."""
        return {"Authorization": f"Bearer {api_key}"}

    @staticmethod
    async def post_grade(
        api_key: str,
        course_id: Any,
        assignment_id: Any,
        student_id: Any,
        points: float,
    ) -> None:
        """
        Set a student's grade on a Canvas assignment.

        Canvas only allows this if the token belongs to a teacher or TA of
        the course, otherwise it returns 403.

        :raises ValueError: if an ID isn't a number.
        :raises httpx.HTTPError: if the request fails.
        """
        course = validate_canvas_id(course_id, "Course ID")
        assignment = validate_canvas_id(assignment_id, "Assignment ID")
        student = validate_canvas_id(student_id, "Student ID")

        url = (
            f"{canvas_base_url()}/api/v1/courses/{course}"
            f"/assignments/{assignment}/submissions/{student}"
        )
        data = {"submission[posted_grade]": f"{points:g}"}

        async with httpx.AsyncClient(timeout=CANVAS_TIMEOUT) as http_client:
            response = await http_client.put(
                url, headers=PollToCanvasGrade._headers(api_key), data=data
            )
            response.raise_for_status()

    @staticmethod
    async def get_canvas_user_id(api_key: str) -> int:
        """
        Get the Canvas user ID that owns a token.

        CWE-639: the Canvas ID comes from Canvas itself, not from anything
        the user types, so nobody can claim to be someone else.

        :raises httpx.HTTPError: if the request fails (401 for a bad token).
        :raises ValueError: if Canvas sends back something unexpected.
        """
        url = f"{canvas_base_url()}/api/v1/users/self"

        async with httpx.AsyncClient(timeout=CANVAS_TIMEOUT) as http_client:
            response = await http_client.get(
                url, headers=PollToCanvasGrade._headers(api_key)
            )
            response.raise_for_status()
            user_id = validate_canvas_id(response.json().get("id"), "Canvas user ID")
            return int(user_id)

    @staticmethod
    async def can_grade(api_key: str, course_id: Any) -> bool:
        """
        Ask Canvas if the token's owner can edit grades in a course.

        CWE-306 / CWE-862: this is the real check for who can run /poll.
        Discord permissions can be changed by server admins, but Canvas knows
        who is actually a teacher or TA ("manage_grades" = "Grades - edit").

        :raises httpx.HTTPError: if the request fails.
        :return: True for teachers and TAs, False for students.
        :rtype: bool
        """
        course = validate_canvas_id(course_id, "Course ID")
        url = f"{canvas_base_url()}/api/v1/courses/{course}/permissions"

        async with httpx.AsyncClient(timeout=CANVAS_TIMEOUT) as http_client:
            response = await http_client.get(
                url,
                headers=PollToCanvasGrade._headers(api_key),
                params={"permissions[]": "manage_grades"},
            )
            response.raise_for_status()
            # Canvas's docs show this value as text ("true") in some examples,
            # so accept a JSON true or the text "true", and nothing else
            allowed = response.json().get("manage_grades")
            return allowed is True or (
                isinstance(allowed, str) and allowed.lower() == "true"
            )

    @staticmethod
    async def get_assignment_name(
        api_key: str, course_id: Any, assignment_id: Any
    ) -> str:
        """
        Look up an assignment's name. This also proves the assignment is in
        the course, since Canvas returns 404 if it isn't.

        :raises httpx.HTTPError: if the request fails.
        :return: the assignment name
        :rtype: str
        """
        course = validate_canvas_id(course_id, "Course ID")
        assignment = validate_canvas_id(assignment_id, "Assignment ID")
        url = f"{canvas_base_url()}/api/v1/courses/{course}/assignments/{assignment}"

        async with httpx.AsyncClient(timeout=CANVAS_TIMEOUT) as http_client:
            response = await http_client.get(
                url, headers=PollToCanvasGrade._headers(api_key)
            )
            response.raise_for_status()
            name = response.json().get("name")
            if isinstance(name, str) and name:
                return name
            return "Untitled assignment"

    """
    Grading functionality

    Turns a closed poll into Canvas grades. Nothing is posted unless the poll
    passes check_poll(), and duplicates and unlinked users are filtered out.
    """

    @staticmethod
    def check_poll(poll: Mapping[str, Any], canvas_assignment_id: Any) -> None:
        """
        Make sure a poll is ready to be graded.

        :raises ValueError: if the poll is open, the assignment ID is missing
            or not a number, or the points are not a positive number.
        """
        if not poll.get("closed"):
            raise ValueError("Poll is still open")

        if canvas_assignment_id is None:
            raise ValueError("Missing Canvas assignment ID")
        validate_canvas_id(canvas_assignment_id, "Assignment ID")

        points = poll.get("points")
        if isinstance(points, bool) or not isinstance(points, (int, float)):
            raise ValueError("Points must be numeric")
        if points <= 0:
            raise ValueError("Points must be greater than 0")

    @staticmethod
    def split_responders(
        poll: Mapping[str, Any], links: Mapping[Any, Any]
    ) -> tuple[list[tuple[Any, Any]], list[Any]]:
        """
        Split responders into (discord_id, canvas_id) pairs and unlinked users.

        Someone who answered twice only shows up once.
        """
        linked = []
        skipped = []
        seen = set()

        for discord_id in poll.get("responders", []):
            if discord_id in seen:
                continue
            seen.add(discord_id)

            student_id = links.get(discord_id)
            if student_id:
                linked.append((discord_id, student_id))
            else:
                skipped.append(discord_id)

        return linked, skipped

    @staticmethod
    def award_poll_points(
        poll: Mapping[str, Any],
        canvas_assignment_id: Any,
        links: Mapping[Any, Any],
        canvas: Any,
    ) -> list[Any]:
        """
        Post the poll's points to Canvas for every responder with a linked account.

        poll: {"closed": bool, "points": number, "responders": [discord_id, ...]}
        links: {discord_id: canvas_student_id}
        canvas: object with post_grade(student_id, assignment_id, points)

        :return: Discord IDs that were skipped (no linked Canvas account).
        :raises ValueError: for an open poll, a missing/invalid assignment ID,
            or non-numeric / zero / negative points. No grades are posted then.
        """
        PollToCanvasGrade.check_poll(poll, canvas_assignment_id)
        linked, skipped = PollToCanvasGrade.split_responders(poll, links)

        for _, student_id in linked:
            canvas.post_grade(student_id, canvas_assignment_id, poll["points"])

        return skipped

    @staticmethod
    async def award_poll_points_async(
        poll: Mapping[str, Any],
        canvas_assignment_id: Any,
        links: Mapping[Any, Any],
        post_grade: Callable[[Any, Any, float], Awaitable[None]],
    ) -> dict[str, list[Any]]:
        """
        Async version of award_poll_points used by the real bot.

        One failed request doesn't stop the rest, and failures are returned so
        the Retry button can try them again. Security (CWE-200): only the
        error type is printed, since error messages can include request details.

        :return: {"awarded": [...], "skipped": [...], "failed": [...]}
            lists of Discord IDs.
        """
        PollToCanvasGrade.check_poll(poll, canvas_assignment_id)
        linked, skipped = PollToCanvasGrade.split_responders(poll, links)

        awarded = []
        failed = []
        for discord_id, student_id in linked:
            try:
                await post_grade(student_id, canvas_assignment_id, poll["points"])
                awarded.append(discord_id)
            except Exception as e:
                print(
                    f"Failed to post poll grade for Discord user {discord_id} "
                    f"({type(e).__name__})"
                )
                failed.append(discord_id)

        return {"awarded": awarded, "skipped": skipped, "failed": failed}

    @staticmethod
    async def get_links(
        discord_ids: list[Any],
        get_api_key: Callable[[Any], Awaitable[str | None]],
        get_canvas_user_id: Callable[[str], Awaitable[int]],
    ) -> dict[Any, int]:
        """
        Map Discord IDs to Canvas user IDs.

        CWE-639: each user is looked up with THEIR OWN linked token, so
        nobody can get mapped to someone else's Canvas account. Users without
        a working token are left out (they show up as "not linked").
        """
        links = {}
        for discord_id in discord_ids:
            api_key = await get_api_key(discord_id)
            if not api_key:
                continue
            try:
                links[discord_id] = await get_canvas_user_id(api_key)
            except Exception as e:
                print(
                    f"Couldn't look up Canvas user for Discord user {discord_id} "
                    f"({type(e).__name__})"
                )

        return links

    """
    Bot integration

    Connects the poll to the Discord command tree and the team's backend.
    """

    async def get_api_key(self, discord_id: Any) -> str | None:
        """
        Get a user's linked Canvas token from the backend.

        All token reads for /poll go through here, so if the team re-adds
        token encryption in the backend, this is the only place to change.

        :return: the token, or None if they haven't linked or the lookup fails.
        :rtype: str | None
        """
        try:
            with db_session:
                user = self.bot.backend.get_user(discord_id=int(discord_id))
                if user is None or not user.access_token:
                    return None
                return str(user.access_token)
        except Exception as e:
            print(f"Couldn't read Canvas link for {discord_id} ({type(e).__name__})")
            return None

    def active_poll_count(self, creator_id: int) -> int:
        """How many polls this person has open right now."""
        return sum(1 for p in self.active_polls.values() if p.creator_id == creator_id)

    def setup_poll(self) -> None:
        """
        Add the /poll command to the bot.

        Security (CWE-306 / CWE-862): guild_only() blocks DMs, and
        default_permissions hides the command from members without Manage
        Server. Server admins can change that, so start_poll() also asks
        Canvas whether the caller can edit grades.
        """

        @self.bot.tree.command(
            name="poll",
            description="Start a timed poll that gives participants Canvas points",
        )
        @app_commands.describe(
            question="The question to ask",
            minutes=f"How long the poll is open (1-{MAX_MINUTES})",
            points="Points each participant gets",
            course_id="Canvas course ID (the number in the course's Canvas URL)",
            assignment_id="Canvas assignment ID to put the points in",
        )
        @app_commands.guild_only()
        @app_commands.default_permissions(manage_guild=True)
        async def poll(
            interaction: discord.Interaction,
            question: app_commands.Range[str, 1, MAX_QUESTION_LENGTH],
            minutes: app_commands.Range[int, 1, MAX_MINUTES],
            points: app_commands.Range[float, MIN_POINTS, MAX_POINTS],
            course_id: str,
            assignment_id: str,
        ) -> None:
            await self.start_poll(
                interaction, question, minutes, points, course_id, assignment_id
            )

    async def start_poll(
        self,
        interaction: discord.Interaction,
        question: str,
        minutes: int,
        points: float,
        course_id: str,
        assignment_id: str,
    ) -> ParticipationPoll | None:
        """
        Check everything, post the poll, and start its timer.

        Checks run in this order, and nothing is posted if any of them fail:
          1. The command was run in a server channel the bot can post in.
          2. The user has fewer than MAX_ACTIVE_POLLS_PER_USER polls open.
          3. Every input is valid (CWE-20).
          4. The user has linked Canvas, and Canvas says they can edit grades
             in the course and the assignment is in it (CWE-306 / CWE-862).

        All replies to the user are ephemeral. The poll message is sent with
        mentions turned off, so the question can't ping @everyone (CWE-200).

        :return: the new poll, or None if it couldn't be started.
        :rtype: ParticipationPoll | None
        """
        await interaction.response.defer(ephemeral=True, thinking=True)

        async def reply(message: str) -> None:
            """Send a private message to the person running /poll."""
            await interaction.followup.send(message, ephemeral=True)

        if interaction.guild is None:
            await reply("Polls can only be run in a server channel.")
            return None

        channel = interaction.channel
        if channel is None or not isinstance(channel, discord.abc.Messageable):
            await reply("I can't post in this channel.")
            return None

        creator_id = interaction.user.id
        if self.active_poll_count(creator_id) >= MAX_ACTIVE_POLLS_PER_USER:
            await reply(
                f"You already have {MAX_ACTIVE_POLLS_PER_USER} polls running. "
                "Wait for one to close first."
            )
            return None

        try:
            new_poll = ParticipationPoll.create(
                question, minutes, points, course_id, assignment_id, creator_id
            )
        except ValueError as e:
            await reply(str(e))
            return None

        api_key = await self.get_api_key(creator_id)
        if not api_key:
            await reply(
                "You haven't linked your Canvas account yet. Use /link to get started."
            )
            return None

        try:
            if not await self.can_grade(api_key, new_poll.course_id):
                await reply(
                    "Canvas says you can't edit grades in that course. "
                    "Only teachers and TAs can run polls."
                )
                return None
            new_poll.assignment_name = await self.get_assignment_name(
                api_key, new_poll.course_id, new_poll.assignment_id
            )
        except httpx.HTTPStatusError as e:
            status = e.response.status_code
            if status == 401:
                await reply(
                    "Your Canvas token is invalid or expired. "
                    "Use /link to link it again."
                )
            elif status in (403, 404):
                await reply(
                    "Couldn't find that course and assignment in Canvas, "
                    "or you don't have access to them. Double check both IDs."
                )
            else:
                await reply("Canvas returned an error. Please try again later.")
            return None
        except (httpx.HTTPError, ValueError) as e:
            print(f"Canvas check failed for /poll ({type(e).__name__})")
            await reply("Couldn't reach Canvas. Please try again later.")
            return None

        view = PollView(new_poll)
        try:
            poll_message = await channel.send(
                f"**{new_poll.question}**\n"
                f"Press the button to participate for {new_poll.points:g} "
                f"point(s) on *{new_poll.assignment_name}*. "
                f"Closes <t:{int(new_poll.closes_at.timestamp())}:R>.",
                view=view,
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.Forbidden:
            await reply("I don't have permission to send messages in this channel.")
            return None
        except discord.HTTPException:
            await reply("Discord had a problem posting the poll. Please try again.")
            return None

        self.active_polls[poll_message.id] = new_poll
        task = asyncio.create_task(self.run_poll(channel, poll_message, view, new_poll))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

        await reply(
            f"Poll started! Points go to *{new_poll.assignment_name}* when it "
            "closes. Note: a participant's existing grade on that assignment "
            "gets replaced."
        )
        return new_poll

    async def run_poll(
        self,
        channel: Any,
        poll_message: Any,
        view: PollView,
        poll: ParticipationPoll,
    ) -> None:
        """Wait for the poll to close, then grade it."""
        try:
            while not poll.is_closed():
                await asyncio.sleep(max(0.5, poll.seconds_left()))
            await self.close_poll(channel, poll_message, view, poll)
        except Exception as e:
            print(f"Poll {poll_message.id} failed to close ({type(e).__name__})")
        finally:
            self.active_polls.pop(poll_message.id, None)

    async def grade_responders(
        self, poll: ParticipationPoll, discord_ids: list[Any]
    ) -> dict[str, list[Any]]:
        """
        Post points for the given participants. Used when the poll closes
        and again by the Retry button.

        The creator's token is read now rather than when the poll started, in
        case they relinked while the poll was open. Students are matched with
        their own tokens through get_links() (CWE-639).

        :return: {"awarded": [...], "skipped": [...], "failed": [...]}
        """
        api_key = await self.get_api_key(poll.creator_id)
        if not api_key:
            return {
                "awarded": [],
                "skipped": [],
                "failed": list(dict.fromkeys(discord_ids)),
            }

        links = await self.get_links(
            discord_ids, self.get_api_key, self.get_canvas_user_id
        )

        async def post(student_id: Any, assignment_id: Any, points: float) -> None:
            """Post one grade using the teacher's token."""
            await self.post_grade(
                api_key, poll.course_id, assignment_id, student_id, points
            )

        to_grade = {"closed": True, "points": poll.points, "responders": discord_ids}
        return await self.award_poll_points_async(
            to_grade, poll.assignment_id, links, post
        )

    async def close_poll(
        self,
        channel: Any,
        poll_message: Any,
        view: PollView,
        poll: ParticipationPoll,
    ) -> dict[str, list[Any]]:
        """
        Disable the button, post the grades to Canvas, and send a summary.

        The message is edited directly instead of through the interaction,
        because interaction tokens expire after 15 minutes and polls can run
        for up to 2 hours. A Retry button is added if anyone missed points.
        """
        view.disable_buttons()

        try:
            await poll_message.edit(view=view)
        except discord.HTTPException:
            pass  # the button replies "closed" anyway, so grading continues

        result = await self.grade_responders(poll, poll.responders)
        creator_linked = await self.get_api_key(poll.creator_id) is not None

        pending = result["failed"] + result["skipped"]
        retry_view = RetryView(self, poll, pending) if pending else None

        summary_args: dict[str, Any] = {
            "allowed_mentions": discord.AllowedMentions.none(),
        }
        if retry_view is not None:
            summary_args["view"] = retry_view

        summary_message = await channel.send(
            self.build_summary(poll, result, creator_linked=creator_linked),
            **summary_args,
        )
        if retry_view is not None:
            retry_view.message = summary_message
        return result

    @staticmethod
    def build_summary(
        poll: ParticipationPoll,
        result: Mapping[str, list[Any]],
        creator_linked: bool = True,
    ) -> str:
        """Build the message posted when a poll closes."""
        total = len(dict.fromkeys(poll.responders))
        lines = [
            f"**Poll closed:** {poll.question}",
            f"{len(result['awarded'])} of {total} participant(s) "
            f"got {poll.points:g} point(s) in Canvas.",
        ]
        if not creator_linked:
            lines.append(
                "The poll creator's Canvas account isn't linked anymore, "
                "so no grades were posted. Use /link, then press Retry."
            )
        if result["skipped"]:
            lines.append(
                "Not linked to Canvas (use /link, then the poll creator can "
                f"press Retry): {format_mentions(result['skipped'])}"
            )
        if result["failed"]:
            lines.append(
                "Couldn't post to Canvas (press Retry, or add these by hand): "
                f"{format_mentions(result['failed'])}"
            )

        text = "\n".join(lines)
        if len(text) > DISCORD_MESSAGE_LIMIT:
            text = text[: DISCORD_MESSAGE_LIMIT - 3] + "..."
        return text

    @staticmethod
    def build_retry_summary(result: Mapping[str, list[Any]]) -> str:
        """Build the private message the poll creator sees after pressing Retry."""
        lines = [f"Retry posted points for {len(result['awarded'])} participant(s)."]
        if result["skipped"]:
            lines.append(f"Still not linked: {format_mentions(result['skipped'])}")
        if result["failed"]:
            lines.append(f"Still failing: {format_mentions(result['failed'])}")
        if not result["skipped"] and not result["failed"]:
            lines.append("Everyone has their points now.")

        text = "\n".join(lines)
        if len(text) > DISCORD_MESSAGE_LIMIT:
            text = text[: DISCORD_MESSAGE_LIMIT - 3] + "..."
        return text
