# TODO: standard file header

from datetime import datetime
from pony.orm import (
    Database,
    Required,
    Optional,
    PrimaryKey,
    Set,
    db_session,
    set_sql_debug,
    composite_key,
)

db = Database()

# TODO: https://stackoverflow.com/questions/14461851/how-to-have-an-automatic-timestamp-in-sqlite

"""This is the models.py file, which contains each of the PonyORM Models used in the code.
This file takes the place of the previous raw SQL table definition that was in backend.py.
PonyORM is an "advanced object-relational mapper. An ORM allows developers to work with the content of a database in the form of objects"
The documentation can be found at: https://docs.ponyorm.org/index.html

An important requirement is for every model to contain a the line
    `updated_at = Required(datetime, sql_default='CURRENT_TIMESTAMP')`
So we can keep track of when any row is touched by default.
"""


class User(db.Entity):
    # discord snowflake ID of the user
    discord_id = PrimaryKey(int, size=64)
    # canvas user ID (optional, can be filled out once the access token is stored)
    canvas_id = Optional(int, unique=True)
    # canvas access token (generated from canvas settings page)
    access_token = Required(str, unique=True, max_len=72)
    # role (TODO: find some way to make this an enum or something), one of 'professor' 'student' or 'ta'
    role = Optional(str, max_len=20)

    # entity relationships (PonyORM requires all relationships to be bi-directionally defined)
    courses = Set("CanvasCourse")
    reminders = Set("Reminder")
    # announcements = Set("AnnouncementConfiguration")

    updated_at = Required(datetime, sql_default="CURRENT_TIMESTAMP")

    def __init__(self, discord_id: int, access_token: str, **kwargs):
        """User model for keeping track of Discord and Canvas IDs

        :param discord_id: Discord snowflake of the user (primary key)
        :type discord_id: int
        :param access_token: Canvas access token of the user
        :type access_token: str
        """
        # TODO: re-add encryption
        super().__init__(discord_id=discord_id, access_token=access_token, **kwargs)


class CanvasCourse(db.Entity):
    # the unique identifier of the course, from Canvas
    course_id = PrimaryKey(int, auto=False)
    # name of the course, from Canvas
    name = Required(str, max_len=100)
    # course code (ex: CS3203), from Canvas
    code = Required(str, max_len=64)
    # TODO FIXME we might have to get this from the Term object, and then do some math to assign it to a human-readable semester
    term = Optional(int)

    # entity relationships:
    users = Set(User)
    assignments = Set("Assignment")
    # announcements = Set("AnnouncementConfiguration")

    updated_at = Required(datetime, sql_default="CURRENT_TIMESTAMP")

    def __init__(
        self, course_id: int, name: str, code: str, term: int | None = None, **kwargs
    ):
        """Canvas course model for caching Canvas "Course" API objects. See
            https://developerdocs.instructure.com/services/canvas/resources/courses

        :param course_id: ID of the course, from Canvas
        :type course_id: int
        :param name: Name of the course, from Canvas
        :type name: str
        :param code: Course code, ex. "CS 3203"
        :type code: str
        :param term: Course term, ex. "Fa 2026"
        :type term: int
        """
        super().__init__(course_id=course_id, name=name, code=code, term=term, **kwargs)

class Assignment(db.Entity):
    # should be taken from Canvas
    assignment_id = PrimaryKey(int)

    # Canvas course ID, foreign key
    course_id = Required(CanvasCourse)
    # assignment title, from Canvas
    title = Required(str, max_len=255)
    # assignment description, from Canvas
    description = Optional(str, max_len=255)

    # when the assignment is due, as listed in Canvas
    due_at = Required(datetime)

    # the last time the assignment was modified in Canvas (i.e. so we can check for an updated due date)
    last_modified = Required(datetime)

    # entity relationships
    reminders = Set("Reminder")

    updated_at = Required(datetime, sql_default="CURRENT_TIMESTAMP")

    def __init__(
        self,
        assignment_id: int,
        course_id: int,
        title: str,
        due_at: datetime,
        last_modified: datetime,
        **kwargs
    ):
        """Model for caching Canvas Assignment API objects.

        :param assignment_id: ID of the assignment, from Canvas
        :type assignment_id: int
        :param course_id: ID of the Canvas course the assignment belongs to
        :type course_id: int
        :param title: Name of the assignment
        :type title: str
        :param due_at: When the assignment is due, from Canvas
        :type due_at: datetime
        :param last_modified: When the assignment was last updated, from Canvas
        :type last_modified: datetime
        """
        super().__init__(
            assignment_id=assignment_id,
            course_id=course_id,
            title=title,
            due_at=due_at,
            last_modified=last_modified,
            **kwargs
        )


class Reminder(db.Entity):
    """Reminder model to keep track of when reminders are due, and which have already been sent."""

    # user the reminder is for
    discord_id = Required(User)
    # assignment the reminder is for
    assignment_id = Required(Assignment)

    # defaults to 3 days before Canvas says it is due
    remind_at = Required(datetime)

    # when the reminder was sent (or NULL if it was not sent)
    sent_at = Optional(datetime)

    updated_at = Required(datetime, sql_default="CURRENT_TIMESTAMP")

    def __init__(
        self, discord_id: int, assignment_id: int, remind_at: datetime, **kwargs
    ):
        """Reminder model to keep track of when reminders are due, and which have already been sent.

        :param discord_id: Discord snowflake of the user the reminder is for.
        :type discord_id: int
        :param assignment_id: Assignment ID the reminder is for.
        :type assignment_id: int
        :param remind_at: When to send the reminder, in absolute time.
        :type remind_at: datetime
        """
        super().__init__(
            discord_id=discord_id,
            assignment_id=assignment_id,
            remind_at=remind_at,
            **kwargs
        )


class AnnouncementConfiguration(db.Entity):
    # user the announcement is configured for (must be a professor)
    discord_id = Required(int, size=64)
    # course the announcement is configured for
    course_id = Required(int)
    # discord channel to send the announcement in
    channel_id = Required(int, size=64)

    # explicit primary key
    composite_key(discord_id, course_id, channel_id)

    # whether to ping (send an "@everyone") or not
    ping = Optional(bool, default=True)

    # when the canvas course page was last checked for new announcements
    last_checked = Optional(datetime)

    updated_at = Required(datetime, sql_default="CURRENT_TIMESTAMP")

    def __init__(
        self,
        discord_id: int,
        course_id: int,
        channel_id: int,
        ping: bool = True,
        **kwargs
    ):
        """Model to keep track of Discord channels to send announcements for Courses in.

        :param discord_id: Discord snowflake of the user who set the announcements up.
        :type discord_id: int
        :param course_id: Course the announcements are pulled from.
        :type course_id: int
        :param channel_id: Discord snowflake of the channel to send the announcements in.
        :type channel_id: int
        :param ping: Whether to @everyone when sending an announcement, defaults to True
        :type ping: bool, optional
        """
        super().__init__(
            discord_id=discord_id,
            course_id=course_id,
            channel_id=channel_id,
            ping=ping,
            **kwargs
        )

class Announcement(db.Entity):
    # AnnouncementConfig associated with this announcement
    config_id = Required(int)

    # actual announcement ID
    announcement_id = Required(int)

    # actual content of the announcement
    text = Required(str, 1000)

    # when the announcement will be published / public / visible
    posts_at = Required(datetime)

    # if we have sent it where it needs to be sent
    sent = Required(bool, default=False)

    composite_key(config_id, announcement_id)

    def __init__(
            self,
            config_id: int,
            announcement_id: int,
            text: str,
            posts_at: datetime,
            sent: bool = False,
            **kwargs
        ):
            """Represents an actual Announcement object from Canvas.

            :param config_id: AnnouncementConfig ID for this Announcement
            :type config_id: int
            :param announcement_id: Canvas ID of this Announcement (not unique across courses)
            :type announcement_id: int
            :param text: The content of the Announcement
            :type text: str
            :param posts_at: When the Announcement goes public (since class Announcements are a professor feature, we can see ahead of time)
            :type posts_at: datetime
            :param sent: If the Announcement has been sent or not, defaults to False
            :type sent: bool, optional
            """
            super().__init__(
                config_id=config_id,
                announcement_id=announcement_id,
                text=text,
                posts_at=posts_at,
                sent=sent,
                **kwargs
            )

class NotificationSetting(db.Entity):
    """Each user's assignment reminder preferences (see AssignmentReminders in bot/student_tools.py).

    A row is created the first time the user runs /reminders, /announcement_dms or /mute_course.
    Users without a row get no reminders.
    """

    # discord snowflake ID of the user (same as User.discord_id)
    discord_id = PrimaryKey(int, size=64)
    # whether assignment reminder DMs are on
    reminders_enabled = Required(bool, default=False)
    # minutes before the due date to remind, comma separated (ex: "1440,60" = 1 day and 1 hour)
    lead_times = Required(str, max_len=100, default="1440,60")
    # whether new Canvas announcements are DMed to the user
    announcements_enabled = Required(bool, default=False)
    # only DM announcements posted after this time (UTC)
    announcements_since = Optional(datetime)
    # Canvas course IDs the user muted, comma separated
    muted_courses = Optional(str, max_len=1000, default="")

    updated_at = Required(datetime, sql_default="CURRENT_TIMESTAMP")

    def __init__(self, discord_id: int, **kwargs):
        """Notification preferences for one user.

        :param discord_id: Discord snowflake of the user (primary key)
        :type discord_id: int
        """
        super().__init__(discord_id=discord_id, **kwargs)


class SentNotification(db.Entity):
    """Every reminder or announcement DM already delivered, so nothing is sent twice.

    Old rows are deleted after 30 days by the reminder loop.
    """

    # discord snowflake ID of the user the notification was sent to
    discord_id = Required(int, size=64)
    # "reminder" or "announcement"
    kind = Required(str, max_len=20)
    # what was sent. For reminders this includes the item, its due date and the lead time
    # (ex: "assignment-55:1796000000:1440"); for announcements it is the Canvas announcement ID
    item_key = Required(str, max_len=100)
    # when it was sent (UTC)
    sent_at = Required(datetime)

    composite_key(discord_id, kind, item_key)

    updated_at = Required(datetime, sql_default="CURRENT_TIMESTAMP")

    def __init__(
        self, discord_id: int, kind: str, item_key: str, sent_at: datetime, **kwargs
    ):
        """A notification that was delivered.

        :param discord_id: Discord snowflake of the user it was sent to.
        :type discord_id: int
        :param kind: "reminder" or "announcement"
        :type kind: str
        :param item_key: Identifies what was sent.
        :type item_key: str
        :param sent_at: When it was sent (UTC).
        :type sent_at: datetime
        """
        super().__init__(
            discord_id=discord_id,
            kind=kind,
            item_key=item_key,
            sent_at=sent_at,
            **kwargs
        )