"""
NudgeBot: Canvas Integration / Discord Bot

Originally written for the CS-3203 Software Engineering class at the University of Oklahoma in Fall 2026.

Copyright 2026 Group K: Luke Sewell, Janes Le, Daniel Brown. Not open source. All rights reserved.
"""

# this file was modified from: https://github.com/Rapptz/discord.py/blob/v2.7.1/examples/app_commands/basic.py

from collections.abc import Callable
from datetime import datetime, timezone

import discord
from discord import app_commands

import httpx

from backend.backend import BackendConnection

from bot.student_tools import (
    AssignmentReminders,
    AssignmentPriorityList,
    SubmissionStatus,
)

from bot.professor_tools import (
    CanvasAnnouncements,
    PollToCanvasGrade,
)


class NudgeBot(discord.Client):
    """
    Discord client for NudgeBot.

    This class manages the Discord client, command tree, and database
    connection used by NudgeBot.

    :param intents: The Discord intents that the client should use.
    :type intents: discord.Intents
    """

    def __init__(self, *, intents: discord.Intents):
        """Initialize NudgeBot client.

        :param intents: The Discord intents that the client should use.
        :type intents: discord.Intents
        """
        super().__init__(intents=intents)

        self.guild_id: discord.Object
        self.backend: BackendConnection

        self.tree = app_commands.CommandTree(self)

    async def setup_hook(self):
        """
        Set up and synchronize NudgeBot's commands.

        If a guild ID has been configured global application commands
        are copied to that guild.
        """

        # Student commands
        self.assignment_reminders = AssignmentReminders(self)
        self.assignment_reminders.register_commands()

        self.assignment_priority_list = AssignmentPriorityList(self)
        self.submission_status = SubmissionStatus(self)

        # Professor commands
        self.canvas_announcements = CanvasAnnouncements(self)

        self.poll_to_canvas_grade = PollToCanvasGrade(self)
        self.poll_to_canvas_grade.setup_poll()

        if self.guild_id is None:
            await self.tree.sync()
            return

        # TODO: temporary, this should really be in like, an on_guild_join() event or something
        self.backend.create_guild(self.guild_id.id)

        # This copies the global commands over to your guild.
        self.tree.copy_global_to(guild=self.guild_id)
        await self.tree.sync(guild=self.guild_id)

    async def poll_for_announcements(self):
        # TODO figure out how we're going to do this
        pass


intents = discord.Intents(
    guilds=True, messages=True, members=True, message_content=True
)
client = NudgeBot(intents=intents)


@client.event
async def on_ready():
    """
    Handle the event triggered when NudgeBot has successfully logged in.

    This event prints NudgeBot's username and Discord ID to the console.
    """
    if client.user is not None:
        print(f"Logged in as {client.user} (ID: {client.user.id})")
        print("------")
    else:
        print("Failed to connect!")


# Link command to get and store canvas API token
@client.tree.command()
async def link(interaction: discord.Interaction):
    """
    "Securely" link the user's Canvas and Discord accounts.

    The user is instructed to generate a Canvas API access token and
    provide it through a direct message. Using direct messages
    prevents the API token from being exposed in a server to others.

    :param interaction: The Discord interaction that triggered the command.
    :type interaction: discord.Interaction
    """

    # Ask for API token in DMs so there is no risk of it being exposed in a server
    await interaction.response.defer(ephemeral=True)
    try:
        # Create a DM channel if one doesn't already exist.
        dm_channel = interaction.user.dm_channel

        if dm_channel is None:
            dm_channel = await interaction.user.create_dm()

        # Send Canvas instructions.
        await dm_channel.send(
            "Go to your Canvas settings and generate a new "
            "Access Token. Copy and paste the Access Token below "
            "and send it."
        )

        # Let the user know everything worked.
        await interaction.followup.send(
            "Please check your DMs for further instructions!", ephemeral=True
        )

    except discord.Forbidden:
        await interaction.followup.send(
            "I couldn't send you a DM! Please enable direct "
            "messages from server members and try again.",
            ephemeral=True,
        )

    except discord.HTTPException:
        await interaction.followup.send(
            "Something went wrong communicating with Discord. "
            "Please try again later.",
            ephemeral=True,
        )


# Courses command to get course list
@client.tree.command()
async def courses(interaction: discord.Interaction):
    """
    Retrieve and display the user's active Canvas courses.

    The user's stored Canvas API key is retrieved from the database and
    used to request their active courses from the Canvas API. The course
    names and IDs are then displayed in an ephemeral Discord message,
    which hides it from other uses in the server.

    :param interaction: The Discord interaction that triggered the command.
    :type interaction: discord.Interaction
    """
    await interaction.response.defer(ephemeral=True)

    # TODO this entire function (the courses command) might need an @db_session decorator too?
    courses = client.backend.get_courses_by_user(interaction.user.id)

    if len(courses) == 0:
        await interaction.followup.send(
            "No active courses found. Have you linked your Canvas account yet?",
            ephemeral=True,
        )
        return

    message_lines = []
    for course in courses:
        message_lines.append(f"• **{course.name}** (ID: `{course.code}`)")

    # Send the finalized list
    await interaction.followup.send("\n".join(message_lines), ephemeral=True)


# !!! THIS IS ONLY FOR INTERACTING IN DMS !!!
# !!! EVERYTHING ELSE SHOULD BE HANDLED THROUGH A SLASH COMMAND !!!
@client.event
async def on_message(message: discord.Message):
    """
    Process direct messages sent to NudgeBot.

    Direct messages are used to receive and store Canvas API tokens.
    Messages sent in servers are ignored because all other
    functionality is handled through slash commands.

    :param message: The Discord message received by the bot.
    :type message: discord.Message
    """
    # first check and see if we are triggering on ourself
    assert client.user is not None

    if message.author.id == client.user.id:
        return

    if type(message.channel) == discord.DMChannel:
        # this is someone trying to give us their API token, so store it
        client.backend.update_user(message.author.id, message.content.strip())

    # otherwise, do nothing
    return


def build_help_text(
    commands: list[
        app_commands.Command | app_commands.Group | app_commands.ContextMenu
    ],
) -> str:
    """
    Build the message shown by /help.

    Every slash command is listed alphabetically with its description,
    so new commands show up automatically. Commands that are hidden from
    regular members by default are marked as admin-only.

    :param commands: The commands registered on the bot's command tree.
    :type commands: list[app_commands.Command | app_commands.Group | app_commands.ContextMenu]
    :return: The help message text.
    :rtype: str
    """
    lines = ["**NudgeBot commands**"]
    for command in sorted(commands, key=lambda c: c.name):
        # context menu commands (right-click) have no description, skip them
        if isinstance(command, app_commands.ContextMenu):
            continue
        line = f"`/{command.name}` - {command.description}"
        if command.default_permissions is not None:
            line += " *(admins only)*"
        lines.append(line)
    lines.append("")
    lines.append("New here? Start with `/link` to connect your Canvas account.")
    return "\n".join(lines)


@client.tree.command(name="help")
async def help_command(interaction: discord.Interaction) -> None:
    """
    List every NudgeBot command and what it does.

    :param interaction: The Discord interaction that triggered the command.
    :type interaction: discord.Interaction
    """
    await interaction.response.send_message(
        build_help_text(client.tree.get_commands()), ephemeral=True
    )


class PerformanceMonitor:
    """
    Watch for errors then alert the host by email when one happens,
    being careful not to spam them with repeated alerts from the same source.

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
        self.log: list[str] = []
        self._last_alert: dict[str, float] = {}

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
            self.log.append(f"EMAIL FAILED ({type(e).__name__}) {details}")
            return False

        self._last_alert[source] = now
        self.log.append(f"SENT {details}")
        return True
