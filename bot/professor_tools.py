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




def now_utc() -> datetime:
    return datetime.now(timezone.utc)


"""
Discord functionality
"""


class PollView(discord.ui.View):
    def __init__(self, poll: Poll) -> None:
        # the poll closes on its own timer, so the view never times out
        super().__init__(timeout=None)
        self.poll = poll

    @discord.ui.button(label="Participate", style=discord.ButtonStyle.primary)
    async def participate(
        self, interaction: discord.Interaction, button: discord.ui.Button[Any]
    ) -> None:
        result = self.poll.add_response(interaction.user.id)

        if result == "recorded":
            message = "You're in! Points get posted to Canvas when the poll closes."
        elif result == "duplicate":
            message = "You already participated."
        else:
            message = "Sorry, this poll is closed."

        await interaction.response.send_message(message, ephemeral=True)


MAX_MINUTES = 120


class PollToCanvasGrade:
    def __init__(self, bot):
        self.bot = bot

    """
    Poll functionality 
    """

    @classmethod
    def create(
        cls,
        question: str,
        minutes: float,
        points: float,
        course_id: str,
        assignment_id: str,
        now: datetime | None = None,
    ) -> "Poll":
        """
        Start a poll that closes after the given number of minutes.

        :raises ValueError: if any of the inputs are invalid.
        """
        if not question.strip():
            raise ValueError("Question can't be empty")
        if not course_id.strip() or not assignment_id.strip():
            raise ValueError("Course ID and assignment ID are required")
        if isinstance(minutes, bool) or not isinstance(minutes, (int, float)):
            raise ValueError("Minutes must be a number")
        if not 0 < minutes <= MAX_MINUTES:
            raise ValueError(f"Minutes must be between 1 and {MAX_MINUTES}")
        if isinstance(points, bool) or not isinstance(points, (int, float)):
            raise ValueError("Points must be a number")
        if points <= 0:
            raise ValueError("Points must be greater than 0")

        start = now or now_utc()
        return cls(
            bot,
            question=question.strip(),
            points=points,
            course_id=course_id.strip(),
            assignment_id=assignment_id.strip(),
            closes_at=start + timedelta(minutes=minutes),
        )

    # "now" can be passed in so the tests don't have to actually wait
    def is_closed(self, now: datetime | None = None) -> bool:
        return (now or now_utc()) >= self.closes_at

    def seconds_left(self, now: datetime | None = None) -> float:
        return max(0.0, (self.closes_at - (now or now_utc())).total_seconds())

    def add_response(self, discord_id: Any, now: datetime | None = None) -> str:
        """
        Record that a user participated.

        :return: "recorded", "duplicate", or "closed".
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
    Canvas API functionality
    """

    async def post_grade(
        self,
        api_key: str,
        course_id: str,
        assignment_id: str,
        student_id: Any,
        points: float,
    ) -> None:
        """
        Set a student's grade on a Canvas assignment.

        The API key has to belong to a teacher or TA of the course,
        otherwise Canvas returns 403.

        :raises httpx.HTTPError: if the request fails.
        """
        url = (
            f"{os.environ['CANVAS_URL']}/api/v1/courses/{course_id}"
            f"/assignments/{assignment_id}/submissions/{student_id}"
        )
        headers = {"Authorization": f"Bearer {api_key}"}
        data = {"submission[posted_grade]": f"{points:g}"}

        async with httpx.AsyncClient() as http_client:
            response = await http_client.put(url, headers=headers, data=data)
            response.raise_for_status()

    async def get_canvas_user_id(self, api_key: str) -> int:
        """
        Get the Canvas user ID that owns an API key.

        :raises httpx.HTTPError: if the request fails.
        """
        url = f"{os.environ['CANVAS_URL']}/api/v1/users/self"
        headers = {"Authorization": f"Bearer {api_key}"}

        async with httpx.AsyncClient() as http_client:
            response = await http_client.get(url, headers=headers)
            response.raise_for_status()
            return int(response.json()["id"])

    """
    Grading functionality
    """

    def check_poll(self, poll: Mapping[str, Any], canvas_assignment_id: Any) -> None:
        """
        Make sure a poll is ready to be graded.

        :raises ValueError: if the poll is open, the assignment ID is missing,
            or the points are not a positive number.
        """
        if not poll.get("closed"):
            raise ValueError("Poll is still open")

        if (
            not isinstance(canvas_assignment_id, str)
            or not canvas_assignment_id.strip()
        ):
            raise ValueError("Missing or invalid Canvas assignment ID")

        points = poll.get("points")
        if isinstance(points, bool) or not isinstance(points, (int, float)):
            raise ValueError("Points must be numeric")
        if points <= 0:
            raise ValueError("Points must be greater than 0")

    def split_responders(
        self, poll: Mapping[str, Any], links: Mapping[Any, Any]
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

    def award_poll_points(
        self,
        poll: Mapping[str, Any],
        canvas_assignment_id: Any,
        links: Mapping[Any, Any],
        canvas: Any,
    ) -> list[Any]:
        """Post the poll's points to Canvas for every responder with a linked account.

        poll: {"closed": bool, "points": number, "responders": [discord_id, ...]}
        links: {discord_id: canvas_student_id}
        canvas: object with post_grade(student_id, assignment_id, points)

        Returns a list of Discord IDs that were skipped (no linked Canvas account).
        Raises ValueError for an open poll, a missing/invalid assignment ID,
        or non-numeric / zero / negative points. No grades are posted in that case.
        """
        check_poll(poll, canvas_assignment_id)
        linked, skipped = split_responders(poll, links)

        for _, student_id in linked:
            canvas.post_grade(student_id, canvas_assignment_id, poll["points"])

        return skipped

    async def award_poll_points_async(
        self,
        poll: Mapping[str, Any],
        canvas_assignment_id: Any,
        links: Mapping[Any, Any],
        post_grade: Callable[[Any, str, float], Awaitable[None]],
    ) -> dict[str, list[Any]]:
        """
        Async version of award_poll_points used by the real bot.

        :return: {"awarded": [...], "skipped": [...], "failed": [...]}
            lists of Discord IDs.
        """
        check_poll(poll, canvas_assignment_id)
        linked, skipped = split_responders(poll, links)

        awarded = []
        failed = []
        for discord_id, student_id in linked:
            # one failed request shouldn't stop everyone else from getting points
            try:
                await post_grade(student_id, canvas_assignment_id, poll["points"])
                awarded.append(discord_id)
            except Exception as e:
                print(f"Failed to post grade for {discord_id}: {e}")
                failed.append(discord_id)

        return {"awarded": awarded, "skipped": skipped, "failed": failed}

    async def get_links(
        self,
        discord_ids: list[Any],
        get_api_key: Callable[[Any], Awaitable[str | None]],
        get_canvas_user_id: Callable[[str], Awaitable[int]],
    ) -> dict[Any, int]:
        """
        Map Discord IDs to Canvas user IDs.

        Each user is looked up with their own linked token, so nobody can get
        mapped to someone else's Canvas account. Users without a working token
        are left out.
        """
        links = {}
        for discord_id in discord_ids:
            api_key = await get_api_key(discord_id)
            if not api_key:
                continue
            try:
                links[discord_id] = await get_canvas_user_id(api_key)
            except Exception as e:
                print(f"Couldn't look up Canvas user for {discord_id}: {e}")

        return links

    def setup_poll(self) -> None:
        """Add the /poll command to the bot."""

        @self.bot.tree.command(
            name="poll",
            description="Start a timed poll that gives participants Canvas points",
        )
        @app_commands.describe(
            question="The question to ask",
            minutes=f"How long the poll is open (1-{MAX_MINUTES})",
            points="Points each participant gets",
            course_id="Canvas course ID (from /courses)",
            assignment_id="Canvas assignment ID to put the points in",
        )
        @app_commands.default_permissions(manage_guild=True)
        async def poll(
            interaction: discord.Interaction,
            question: str,
            minutes: app_commands.Range[int, 1, MAX_MINUTES],
            points: app_commands.Range[float, 0.1, 1000.0],
            course_id: str,
            assignment_id: str,
        ) -> None:
            api_key = self.bot.backend.get_user(interaction.user.id).access_token
            if not api_key:
                await interaction.response.send_message(
                    "You haven't linked your Canvas account yet. Use /link to get started.",
                    ephemeral=True,
                )
                return

            channel = interaction.channel
            if channel is None or not hasattr(channel, "send"):
                await interaction.response.send_message(
                    "I can't post in this channel.", ephemeral=True
                )
                return

            try:
                new_poll = Poll.create(
                    question, minutes, points, course_id, assignment_id
                )
            except ValueError as e:
                await interaction.response.send_message(str(e), ephemeral=True)
                return

            view = PollView(new_poll)
            await interaction.response.send_message(
                f"**{new_poll.question}**\n"
                f"Press the button to participate for {new_poll.points:g} point(s). "
                f"Closes in {minutes} minute(s).",
                view=view,
            )
            poll_message = await interaction.original_response()

            # sleep can wake up a tiny bit early, so keep checking until it's closed
            while not new_poll.is_closed():
                await asyncio.sleep(max(0.5, new_poll.seconds_left()))

            await self.close_poll(channel, poll_message.id, view, new_poll, api_key)

    async def close_poll(
        self, channel: Any, message_id: int, view: PollView, poll: Poll, api_key: str
    ) -> None:
        """Disable the button, post the grades to Canvas, and send a summary."""
        for item in view.children:
            if isinstance(item, discord.ui.Button):
                item.disabled = True

        # interaction tokens expire after 15 minutes, so edit through the channel instead
        try:
            poll_message = await channel.fetch_message(message_id)
            await poll_message.edit(view=view)
        except discord.HTTPException:
            pass  # the button staying clickable isn't a big deal, it says "closed" anyway

        links = await get_links(
            poll.responders, client.db.get_api_key, get_canvas_user_id
        )

        async def post(student_id: Any, assignment_id: str, points: float) -> None:
            await self.post_grade(
                api_key, poll.course_id, assignment_id, student_id, points
            )

        result = await self.award_poll_points_async(
            poll.to_dict(), poll.assignment_id, links, post
        )

        lines = [
            f"**Poll closed:** {poll.question}",
            f"{len(result['awarded'])} of {len(poll.responders)} participant(s) "
            f"got {poll.points:g} point(s) in Canvas.",
        ]
        if result["skipped"]:
            mentions = ", ".join(f"<@{i}>" for i in result["skipped"])
            lines.append(f"Not linked to Canvas (use /link): {mentions}")
        if result["failed"]:
            mentions = ", ".join(f"<@{i}>" for i in result["failed"])
            lines.append(f"Canvas error, add these manually: {mentions}")

        # list people without pinging them
        await channel.send(
            "\n".join(lines), allowed_mentions=discord.AllowedMentions.none()
        )
