"""
NudgeBot: Canvas Integration / Discord Bot

Originally written for the CS-3203 Software Engineering class at the University of Oklahoma in Fall 2026.

Copyright 2026 Group K: Luke Sewell, Janes Le, Daniel Brown. Not open source. All rights reserved.
"""

"""
TODO: what does this file do ... ?
"""

from datetime import timedelta
from os import environ
from typing import List

# used by the notification settings methods at the bottom of BackendConnection
from dataclasses import dataclass, field
from datetime import timezone
from typing import Iterable

from canvasapi import Canvas
from canvasapi.exceptions import InvalidAccessToken
from pony.orm import Database, db_session, select
from backend.models import *


@dataclass
class NotificationPrefs:
    """One user's reminder settings, as plain data (safe to use outside a db_session).

    :param discord_id: Discord snowflake ID of the user, used to send DMs.
    :param reminders_enabled: Whether assignment reminders are on.
    :param lead_times: Minutes before a due date to remind, longest first.
    :param announcements_enabled: Whether new Canvas announcements are DMed.
    :param announcements_since: Only newer announcements are sent (timezone aware, UTC).
    :param muted_courses: Canvas course IDs the user doesn't want notifications for.
    """

    discord_id: int
    reminders_enabled: bool
    lead_times: list[int]
    announcements_enabled: bool
    announcements_since: datetime | None
    muted_courses: set[int] = field(default_factory=set)


def _int_list(text: str | None) -> list[int]:
    """Parse a comma separated list of integers stored in the database."""
    return [int(part) for part in (text or "").split(",") if part.strip()]


def _to_naive_utc(value: datetime) -> datetime:
    """Datetimes are stored without a time zone, always in UTC."""
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def _to_prefs(setting: NotificationSetting) -> NotificationPrefs:
    since = setting.announcements_since
    return NotificationPrefs(
        discord_id=int(setting.discord_id),
        reminders_enabled=bool(setting.reminders_enabled),
        lead_times=sorted(_int_list(setting.lead_times), reverse=True),
        announcements_enabled=bool(setting.announcements_enabled),
        announcements_since=(
            since.replace(tzinfo=timezone.utc) if since is not None else None
        ),
        muted_courses=set(_int_list(setting.muted_courses)),
    )


class BackendConnection:
    """
    TODO REWRITE

    The :class:`BackendConnection` class provides an asynchronous interface for
    connecting to and interacting with the database.

    :param db_path: Path to the database file.
    :type db_path: str
    """

    def __init__(self, db: Database):
        """
        Initialize database handler.

        TODO REWRITE

        :param db_path: Path to the database file.
        :type db_path: str
        """

        self.db = db

    @db_session
    def update_user(
        self,
        discord_id: int,
        access_token: str,
        canvas_id: int | None = None,
        role: str = "",
    ) -> User:
        """Creates a new User model instance in the database, or updates an existing one if one does not already exist.

        :param discord_id: Discord snowflake of the user.
        :type discord_id: int
        :param access_token: Canvas access token of the user.
        :type access_token: str
        :param canvas_id: Canvas ID of the user, defaults to None
        :type canvas_id: int | None, optional
        :return: The created or updated user instance.
        :rtype: User
        """

        # TODO: input validation

        # TODO: exception handling

        user: User | None
        user = User.get(discord_id=discord_id)

        api = Canvas(environ["CANVAS_URL"], access_token)

        # Using self tells Canvas to identify the user based off the access token
        try:
            canvas_user = api.get_user("self")
        except InvalidAccessToken:
            # access token has expired, so reset canvas ID to None I guess?
            canvas_user = None

        if user is None:
            # create a new one
            user = User(
                discord_id,
                access_token,
                canvas_id=getattr(canvas_user, "id", None),
                role=role,
            )

        else:
            # otherwise, update the user
            user.access_token = access_token
            user.role = role

            if canvas_id is None:
                user.canvas_id = getattr(canvas_user, "id", None)

        # TODO: also do we want to store and keep track of and get when the access token expires? maybe?

        self.db.commit()

        return user

    @db_session
    def get_user(
        self, discord_id: int | None = None, canvas_id: int | None = None
    ) -> User | None:
        """Find a user in the database by EITHER their discord or canvas ID. Must pass value in by keyword argument.
        One of the values must NOT be None, otherwise this returns None. If both are not None, searches by discord ID first.

        :param discord_id: Discord snowflake ID of the user, defaults to None
        :type discord_id: int | None, optional
        :param canvas_id: Canvas ID of the user, defaults to None
        :type canvas_id: int | None, optional
        :return: The user's model, or None if the search could not find anything.
        :rtype: User | None
        """

        # TODO: input validation?

        # TODO: do we need to make a call to canvasapi to get their Canvas user ID via their access token?
        # or do we need to do that when we make them in update_user(), and just assume it shouldn't change?

        user = None
        if discord_id is not None:
            user = User.get(discord_id=discord_id)
        elif canvas_id is not None:
            user = User.get(canvas_id=canvas_id)
        else:
            # TODO: throw an error here or something?
            pass

        return user

    @db_session
    def update_canvas_course(
        self, course_id: int, name: str, code: str, term: int
    ) -> CanvasCourse:
        """Create a new canvas course in the database, or update an existing one if it exists.

        :param course_id: Canvas course ID.
        :type course_id: int
        :param name: Title of the course.
        :type name: str
        :param code: Course code, ex. "CS 3203"
        :type code: str
        :param term: TODO FIXME
        :type term: int
        :return: The newly created course object, or the updated one if it was updated.
        :rtype: CanvasCourse
        """

        # TODO: input validation
        # TODO: exception handling

        course: CanvasCourse | None
        course = CanvasCourse.get(course_id=course_id)

        if course is None:
            course = CanvasCourse(course_id=course_id, name=name, code=code, term=term)

        else:
            course.name = name
            course.code = code
            course.term = term

        self.db.commit()

        return course

    @db_session
    def update_enrollment(self, discord_id: int, course_id: int) -> bool:
        """Enroll a user in a course. This is not an explicit separate enrollments table, but rather
        implicitely uses the one that PonyORM automatically generates. There is currently no way to remove the connection.

        :param discord_id: Discord snowflake ID of the user
        :type discord_id: int
        :param course_id: Canvas course ID
        :type course_id: int
        :return: A boolean indicating whether the operation was successful or not.
        :rtype: bool
        """

        # TODO: input validation
        # TODO: we actually need to call this somewhere, and actually make canvasapi calls and stuff
        # TODO: add a way to un-enroll a user from a course, like, what if they drop it or something? it doens't need to show up in, ex. PriorityList.

        # find the user
        user = self.get_user(discord_id=discord_id)
        if user is None:
            # TODO: error message...?
            return False

        # find the course
        course = self.get_canvas_course(course_id=course_id)
        if course is None:
            # TODO: error message...?
            return False

        user.courses.add(course)

        return True

    @db_session
    def get_canvas_course(self, course_id: int) -> CanvasCourse | None:
        """Gets the CanvasCourse model associated with a given Canvas course ID.

        :param course_id: The identifier of the course, from Canvas
        :type course_id: int
        :return: The CanvasCourse model, or None if it isn't found.
        :rtype: CanvasCourse | None
        """

        if not isinstance(course_id, int):
            # TODO: throw an error?
            return None

        # TODO: grab latest information from canvasapi, and update the course with it
        # api = Canvas(URL, ) #TODO we cannot do this without an API key, so maybe we need to pass that in...?

        course = None
        course = CanvasCourse.get(course_id=course_id)

        return course

    @db_session
    def get_courses_by_user(self, discord_id: int) -> List[CanvasCourse]:
        """Gets a list of Canvas courses associated with a given user. Will automatically pull new information
        from canvas, if the user's access token isn't expired.

        :param discord_id: Discord snowflake ID of the user.
        :type discord_id: int
        :return: A list of associated CanvasCourse models.
        :rtype: List[CanvasCourse]
        """

        # Retrieve the user from the database using their discord ID
        user = User.get(discord_id=discord_id)

        # If the user doesn't exist in database there's no courses to retrieve
        if user is None:
            print("User not found in database")
            return []

        # Make sure the user has linked their Canvas and has an access token
        if not user.access_token:
            print("User has no Canvas access token")
            return []

        # initialize Canvas API connection using the access token. CANVAS_URL is retrieved from an environment variable
        api = Canvas(environ["CANVAS_URL"], user.access_token)

        # Retrieve the Canvas user associated with the access token.
        # Using self tells Canvas to identify the user based off the access token
        try:
            canvas_user = api.get_user("self")
        except InvalidAccessToken:
            # user access token is malformed or has expired
            return []

        # If the user's Canvas ID hasn't been saved into the databse yet, retrieve it from Canvas and update User model.
        if user.canvas_id is None:
            user.canvas_id = canvas_user.id

        # Only retrieve courses with active enrollments. Converting to a list forces CanvasAPI to retrieve
        # the courses from Canvas rather than leave them in a "PaginatedList"
        canvas_courses = list(canvas_user.get_courses(enrollment_state="active"))

        # Iterate through the courses provided
        for course in canvas_courses:
            # Retrieve the Canvas course ID
            # getattr() returns None if the attribute doesn't exist
            # prevents an AttributeError if Canvas doesn't provide the id
            course_id = getattr(course, "id", None)

            # A course ID is required to make a CanvasCourse database record
            # skip any courses that don't have one, also confirm course ID
            # is an integer and not a boolean or negative value
            if (
                not isinstance(course_id, int)
                or isinstance(course_id, bool)
                or course_id <= 0
            ):
                continue

            # Retrieve name and course code
            course_name = getattr(course, "name", None)
            course_code = getattr(course, "course_code", None)

            # Skip courses that don't contain enough information to identify them
            # Validate course name and course code
            if isinstance(course_name, str) and course_name.strip():
                course_name = course_name.strip()

            elif isinstance(course_code, str) and course_code.strip():
                course_name = course_code.strip()

            else:
                course_name = "Unnamed Course"

            # Limit course name length
            course_name = course_name[:100]

            # Create a new CanvasCourse database record or update the existing one
            #  Use the course code as a fall back if course name isn't available
            # use "unkown" if canvas doesn't provide a course code
            # TODO term is left as none rn as I have yet to fix it
            db_course = self.update_canvas_course(
                course_id,
                course_name or course_code or "Unnamed Course",
                course_code or "Unknown",
                None,
            )

            # Associate the retrieved courses with the user
            user.courses.add(db_course)

            # TODO: do we only want to list the ones for the current term?
            # we could make a call to canvas to get the current term, and then
            # maybe add like a current_term=True parameter here? so we default to only those in the current term?

        # return all CanvasCourse records associated with user
        return list(user.courses)

    @db_session
    def create_guild(self, guild_id: int) -> DiscordGuild:
        """Create a new Discord Guild (server) in the database

        :param guild_id: Discord snowflake ID of the guild (server)
        :type guild_id: int
        :return: A new discord guild model instance, or an existing one that matches the guild snowflake.
        :rtype: DiscordGuild
        """

        # TODO input validation

        # TODO: check the discord API...?

        guild: DiscordGuild | None
        guild = DiscordGuild.get(guild_id=guild_id)

        if guild is None:
            guild = DiscordGuild(guild_id=guild_id)

        else:
            # Nothing to update here, really. Leastways I don't think there is
            pass

        self.db.commit()

        return guild

    @db_session
    def get_guild(self, guild_id: int) -> DiscordGuild | None:
        """Get a DiscordGuild model associated with the given guild ID from the database.
        (A discord guild is commonly referred to as a "server")

        :param guild_id: The Discord snowflake ID of the guild (server).
        :type guild_id: int
        :return: The DiscordGuild model with the given ID, or None if one could not be found.
        :rtype: DiscordGuild | None
        """

        # TODO: input validation?
        # TODO: like, check for information from the discord API?

        guild = None
        guild = DiscordGuild.get(guild_id=guild_id)

        return guild

    # this one is just "create channel" because there is no information that should be updated,
    @db_session
    def create_channel(self, channel_id: int, guild_id: int) -> DiscordChannel:
        """Create a new Discord channel instance in the database.

        :param channel_id: Discord snowflake ID of the channel (unique to that channel)
        :type channel_id: int
        :param guild_id: Discord snowflake ID of the guild (server) the channel is in.
        :type guild_id: int
        :return: The new channel instance, or an existing one that matches the snowflake ID.
        :rtype: DiscordChannel
        """

        # TODO input validation

        # TODO check if the channel and guild actually exist...?

        channel: DiscordChannel | None
        channel = DiscordChannel.get(channel_id=channel_id)

        if channel is None:
            channel = DiscordChannel(channel_id=channel_id, guild_id=guild_id)

        else:
            # TODO: throw an error for trying to create an existing one...?
            # might be better just to do nothing and have nothing change... this way you can get the channel?
            pass

        self.db.commit()

        return channel

    @db_session
    def get_channel(self, channel_id: int) -> DiscordChannel | None:
        """Get the DiscordChannel instance for the given channel ID. Discord channels have unique
        snowflake identifiers, so there *should* be no risk of collision.

        :param channel_id: The Discord snowflake ID of the channel.
        :type channel_id: int
        :return: The DiscordChannel model associated with the channel, or None if there isn't one.
        :rtype: DiscordChannel | None
        """

        # TODO: get like, updated information from the Discord API? from the guild associated with the channel? or just the channel?
        channel = None
        channel = DiscordChannel.get(channel_id=channel_id)

        return channel

    @db_session
    def update_assignment(
        self,
        assignment_id: int,
        course_id: int,
        title: str,
        due_at: datetime,
        last_modified: datetime,
        description: str | None = None,
    ) -> Assignment:
        """Creates a new assignment model in the database, or updates one if it already exists.

        :param assignment_id: ID of the assignment from Canvas
        :type assignment_id: int
        :param course_id: ID of the course from Canvas
        :type course_id: int
        :param title: Assignment title
        :type title: str
        :param due_at: When Canvas says the assignment is due at.
        :type due_at: datetime
        :param last_modified: When Canvas says the assignment was last modified.
        :type last_modified: datetime
        :param description: Assignment description, defaults to None
        :type description: str | None, optional
        :return: The new or updated Assignment model
        :rtype: Assignment
        """

        # TODO input validation

        assignment: Assignment | None
        assignment = Assignment.get(assignment_id=assignment_id)

        # if the assignment doesn't exist, it must be new, so make a new one
        if assignment is None:
            assignment = Assignment(
                assignment_id=assignment_id,
                course_id=course_id,
                title=title,
                due_at=due_at,
                last_modified=last_modified,
                description=description,
            )

        # otherwise, update the updatable attributes
        else:
            assignment.title = title
            assignment.description = description
            assignment.due_at = due_at
            assignment.last_modified = last_modified

        self.db.commit()

        return assignment

    @db_session
    def get_assignment(
        self, discord_id: int, assignment_id: int, course_id: int
    ) -> Assignment | None:
        """Gets an assignment from Canvas, updates the local db with it, and returns it.

        :param discord_id: Discord snowflake ID of the user with the assignment.
        :type discord_id: int
        :param assignment_id: Canvas ID of the assignment
        :type assignment_id: int
        :param course_id: Course ID of the Canvas course
        :type course_id: int
        :return: An Assignment model instance, or None if no assignment was found.
        :rtype: Assignment | None
        """

        user = User.get(discord_id=discord_id)

        if user is None:
            # TODO: throw an error?
            return None

        # check Canvas for it
        api = Canvas(environ["CANVAS_URL"], user.access_token)
        assignments = api.get_course(course_id).get_assignments()

        # try and find it
        for asmnt in assignments:
            if asmnt.id == assignment_id:
                assignment = self.update_assignment(
                    asmnt.id,
                    course_id,
                    asmnt.title,
                    asmnt.due_at,
                    asmnt.last_modified,
                    asmnt.description,
                )

                return assignment

        # otherwise, see if it is already in the database
        assignment = Assignment.get(assignment_id=assignment_id, course_id=course_id)

        return assignment

    @db_session
    def update_reminder(
        self,
        discord_id: int,
        assignment_id: int,
        remind_at: datetime | None = None,
        sent_at: datetime | None = None,
    ) -> Reminder:
        """Creates a new reminder instance, or updates one if it already exists. The model doesn't have its own ID,
        so they are identified by the unique combination of discord and assignment IDs, as each user cannot set more than
        one reminder for each assignment. TODO: I think?

        :param discord_id: Discord snowflake ID of the user the reminder is for.
        :type discord_id: int
        :param assignment_id: Assignment idenfitifer, from Canvas
        :type assignment_id: int
        :param remind_at: When to send the reminder, as an absolute time, defaults to 3 days before
        :type remind_at: datetime | None, optional
        :param sent_at: Update this field after you send the reminder, so we do not send it again, defaults to None
        :type sent_at: datetime | None, optional
        :return: The new or updated Reminder model instance.
        :rtype: Reminder
        """

        # TODO input validation
        # TODO validate that the user is actually in the class? is this something we want to do?

        reminder: Reminder | None
        # must search by both discord and assignment ID because reminders are otherwise not unique
        reminder = Reminder.get(discord_id=discord_id, assignment_id=assignment_id)

        # calculate a default reminder date if one was not provided
        r_date: datetime
        assignment = Assignment.get(assignment_id=assignment_id)

        if assignment is None:
            # TODO: throw an error or something, every reminder should have an assignment
            r_date = datetime.now()
        else:
            # default to 3 days before it is due
            r_date = assignment.due_at - timedelta(days=3)

        # doesn't exist, make a new one
        if reminder is None:
            reminder = Reminder(
                discord_id=discord_id, assignment_id=assignment_id, remind_at=r_date
            )

        else:
            # update existing values
            reminder.remind_at = remind_at
            reminder.sent_at = sent_at

        self.db.commit()

        return reminder

    @db_session
    # TODO FIXME VERY IMPORTANT need to make sure that assignment IDs are unique across courses,
    # as all of the code thus far has been written with that assumption. IF NOT, NEED TO ADD EXPLICIT PRIMARY KEYS,
    # and also figure out a good way to discriminate between reminders without having to pass the
    # course id, assignment id, and discord ID every time.
    def get_reminder(self, discord_id: int, assignment_id: int) -> Reminder | None:
        """Get the Reminder model instance associated with the discord and assignment ID.
        You must pass both because reminder's don't have their own explicit primary keys, and so are
        uniquely identified by the discord ID of the user and canvas ID of the assignment the reminder is for,
        as you cannot set multiple reminders for the same assignment, as a user.

        :param discord_id: Discord snowflake ID of the user the reminder is for.
        :type discord_id: int
        :param assignment_id: Canvas identifier of the assignment.
        :type assignment_id: int
        :return: The Reminder model instance for the assignment and user provided.
        :rtype: Reminder | None
        """

        # there shouldn't be any canvasapi calls we need to make here, I don't think...?
        reminder = None
        reminder = Reminder.get(discord_id=discord_id, assignment_id=assignment_id)

        return reminder

    @db_session
    def update_announcement(
        self,
        discord_id: int,
        course_id: int,
        channel_id: int,
        last_checked: datetime | None,
        ping: bool = False,
    ) -> Announcement:
        """Setup a new discord channel to send announcements in, or update one if it exists

        :param discord_id: Discord snowflake ID of the user setting up the announcements.
        :type discord_id: int
        :param course_id: Course identifier from Canvas to check for announcements.
        :type course_id: int
        :param channel_id: Discord snowflake ID of the channel to send announcements in.
        :type channel_id: int
        :param last_checked: The last time Canvas was checked for new/udpated announcements.
        :type last_checked: datetime | None
        :param ping: Whether to @everyone when sending an announcement in the channel, defaults to False
        :type ping: bool, optional
        :return: The new or updated Announcement model instance.
        :rtype: Announcement
        """

        # TODO input validation

        # TODO error handling or something

        announcement: Announcement | None
        announcement = Announcement.get(discord_id=discord_id, course_id=course_id)

        # make a new one if it doesn't exist
        if announcement is None:
            announcement = Announcement(
                discord_id=discord_id,
                course_id=course_id,
                channel_id=channel_id,
                ping=ping,
            )

        # otherwise, update existing values
        else:
            announcement.channel_id = channel_id
            announcement.last_checked = last_checked
            announcement.ping = ping

        self.db.commit()

        return announcement

    @db_session
    def get_announcement(self, course_id: int, channel_id: int) -> Announcement | None:
        """Get an Announcement model representing the configuration for Canvas announcemnets to be send in a Discord channel
        from the database. Each announcement configuration is uniquely identified by its course ID and the channel it is sent in.

        :param course_id: Canvas ID of the course
        :type course_id: int
        :param channel_id: Discord snowflake ID of the channel.
        :type channel_id: int
        :return: An Announcement model if one was found, otherwise None.
        :rtype: Announcement | None
        """

        # TODO: input validation?

        announcement: Announcement | None
        announcement = Announcement.get(course_id=course_id, channel_id=channel_id)

        return announcement

    @db_session
    def delete_announcement(self, course_id: int, channel_id: int) -> bool:
        """Delete the Announcement instance identified by its course ID and channel ID.
        Once deleted, announcements will no longer be polled from that course and sent to
        that Discord channel.

        :param course_id: Canvas ID of the course announcements are configured for
        :type course_id: int
        :param channel_id: Discord snowflake ID of the channel announcements are configured to send in
        :type channel_id: int
        :return: True if the announcement was deleted, False otherwise (e.g. it could not be found.)
        :rtype: bool
        """

        announcement = self.get_announcement(course_id, channel_id)

        if announcement is None:
            return False
        else:
            Announcement.delete(announcement)
            return True

    # === assignment reminder settings (see AssignmentReminders in bot/student_tools.py) ===

    @db_session
    def get_notification_settings(self, discord_id: int) -> NotificationPrefs | None:
        """Get a user's reminder settings.

        :param discord_id: Discord snowflake ID of the user.
        :type discord_id: int
        :return: The settings, or None if the user never set any.
        :rtype: NotificationPrefs | None
        """
        setting = NotificationSetting.get(discord_id=discord_id)
        return _to_prefs(setting) if setting is not None else None

    @db_session
    def update_notification_settings(
        self,
        discord_id: int,
        *,
        reminders_enabled: bool | None = None,
        lead_times: list[int] | None = None,
        announcements_enabled: bool | None = None,
        announcements_since: datetime | None = None,
        muted_courses: set[int] | None = None,
    ) -> NotificationPrefs | None:
        """Change some of a user's reminder settings. Only the arguments that are given are changed.
        The settings row is created with defaults the first time.

        :param discord_id: Discord snowflake ID of the user.
        :type discord_id: int
        :param reminders_enabled: Whether assignment reminders are on.
        :type reminders_enabled: bool | None, optional
        :param lead_times: Minutes before the due date to remind.
        :type lead_times: list[int] | None, optional
        :param announcements_enabled: Whether new Canvas announcements are DMed.
        :type announcements_enabled: bool | None, optional
        :param announcements_since: Only DM announcements posted after this time.
        :type announcements_since: datetime | None, optional
        :param muted_courses: Canvas course IDs to not send notifications for.
        :type muted_courses: set[int] | None, optional
        :return: The updated settings, or None if the user doesn't exist (they need to /link first).
        :rtype: NotificationPrefs | None
        """
        if User.get(discord_id=discord_id) is None:
            return None

        setting = NotificationSetting.get(discord_id=discord_id)
        if setting is None:
            setting = NotificationSetting(discord_id=discord_id)

        if reminders_enabled is not None:
            setting.reminders_enabled = reminders_enabled
        if lead_times is not None:
            setting.lead_times = ",".join(str(m) for m in lead_times)
        if announcements_enabled is not None:
            setting.announcements_enabled = announcements_enabled
        if announcements_since is not None:
            setting.announcements_since = _to_naive_utc(announcements_since)
        if muted_courses is not None:
            setting.muted_courses = ",".join(str(c) for c in sorted(muted_courses))

        self.db.commit()

        return _to_prefs(setting)

    @db_session
    def get_active_notification_settings(self) -> List[NotificationPrefs]:
        """Get settings for every user with reminders or announcement DMs turned on.

        :rtype: List[NotificationPrefs]
        """
        return [
            _to_prefs(setting)
            for setting in NotificationSetting.select()
            if setting.reminders_enabled or setting.announcements_enabled
        ]

    @db_session
    def filter_sent_notifications(
        self, discord_id: int, kind: str, keys: Iterable[str]
    ) -> set[str]:
        """Find which of the given notifications were already sent to a user.

        :param discord_id: Discord snowflake ID of the user.
        :type discord_id: int
        :param kind: "reminder" or "announcement"
        :type kind: str
        :param keys: Item keys to check.
        :type keys: Iterable[str]
        :return: The keys that were already sent.
        :rtype: set[str]
        """
        return {
            key
            for key in set(keys)
            if SentNotification.get(discord_id=discord_id, kind=kind, item_key=key)
            is not None
        }

    @db_session
    def mark_notifications_sent(
        self, discord_id: int, kind: str, keys: Iterable[str]
    ) -> None:
        """Record that notifications were delivered. Keys already recorded are ignored.

        :param discord_id: Discord snowflake ID of the user.
        :type discord_id: int
        :param kind: "reminder" or "announcement"
        :type kind: str
        :param keys: Item keys to record.
        :type keys: Iterable[str]
        """
        now = _to_naive_utc(datetime.now(timezone.utc))
        for key in set(keys):
            if SentNotification.get(discord_id=discord_id, kind=kind, item_key=key) is None:
                SentNotification(
                    discord_id=discord_id, kind=kind, item_key=key, sent_at=now
                )
        self.db.commit()

    @db_session
    def prune_sent_notifications(self, older_than: datetime) -> None:
        """Delete sent-notification records older than the given time, so the table doesn't grow forever.
        Anything older than the longest lead time is safe to forget.

        :param older_than: Delete records sent before this time.
        :type older_than: datetime
        """
        cutoff = _to_naive_utc(older_than)
        for sent in SentNotification.select():
            if sent.sent_at < cutoff:
                sent.delete()
        self.db.commit()
    @db_session
    def get_upcoming_assignments(self, discord_id: int) -> list[dict[str, object]]:
        """
        Retrieve upcoming assignments for a user from Canvas.

        :param discord_id: Discord snowflake ID of the user.
        :return: List of upcoming Canvas assignment events.
        """

        # Retrieve the user
        user = self.get_user(discord_id=discord_id)

        if user is None or not user.access_token:
            return []

        # Connect to Canvas
        api = Canvas(environ["CANVAS_URL"], user.access_token)

        try:
            # Retrieve upcoming events using CanvasAPI
            upcoming_events = list(api.get_upcoming_events())

            return self.validate_events_response(upcoming_events)

        except InvalidAccessToken:
            return []

    def validate_events_response(
        self,
        data: object,
    ) -> list[dict[str, object]]:
        """
        Validate the overall structure of Canvas upcoming events.
        For CWE-20

        Ensures that the response is a list and does not exceed the
        maximum permitted number of events. Invalid entries and events
        without a valid assignment dictionary are disregarded.

        This validation helps prevent unexpected, potentially malicious, external API data from
        being processed by the application.

        :param data: raw JSON response containing Canvas upcoming events.
        :type data: object

        :return: A list containing only events with valid assignment dictionaries.
        :rtype: list[dict[str, object]]
        """

        # CWE-20: ensure the api response is a list before processing it
        if not isinstance(data, list):
            raise ValueError("Canvas events response must be a list.")

        # limit the number of events processed to prevent really large responses
        # from consuming an unecessary amount of resources
        if len(data) > 1000:
            raise ValueError("Canvas events response exceeds the size limit.")

        validated_events = []

        for event in data:

            # Ensure each event is a dictionary
            if not isinstance(event, dict):
                continue

            assignment = event.get("assignment")

            # Only retain events containing an assignment dictionary
            if not isinstance(assignment, dict):
                continue

            validated_events.append(event)

        return validated_events
