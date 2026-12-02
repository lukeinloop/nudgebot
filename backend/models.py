#TODO: standard file header

from datetime import datetime
from pony.orm import Database, Required, Optional, PrimaryKey, Set, db_session, set_sql_debug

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
    discord_id = PrimaryKey(int)
    # canvas user ID (optional, can be filled out once the access token is stored)
    canvas_id = Optional(int, unique=True)
    # canvas access token (generated from canvas settings page)
    access_token = Required(str, unique=True, max_len=72)

    # entity relationships (PonyORM requires all relationships to be bi-directionally defined)
    channels = Set("DiscordChannel")

    courses = Set("CanvasCourse")
    reminders = Set("Reminder")
    announcements = Set("Announcement")

    updated_at = Required(datetime, sql_default='CURRENT_TIMESTAMP')

    def __init__(self, discord_id: int, access_token: str, **kwargs):
        """User model for keeping track of Discord and Canvas IDs

        :param discord_id: Discord snowflake of the user (primary key)
        :type discord_id: int
        :param access_token: Canvas access token of the user
        :type access_token: str
        """
        #TODO: re-add encryption
        super().__init__(discord_id=discord_id, access_token=access_token, **kwargs)


class CanvasCourse(db.Entity):
    # the unique identifier of the course, from Canvas
    course_id = PrimaryKey(int, auto=False)
    # name of the course, from Canvas
    name = Required(str, max_len=100)
    # course code (ex: CS3203), from Canvas
    code = Required(str, max_len=16)
    # TODO FIXME we might have to get this from the Term object, and then do some math to assign it to a human-readable semester
    term = Required(int)

    # entity relationships:
    users = Set(User)
    assignments = Set("Assignment")
    announcements = Set("Announcement")

    updated_at = Required(datetime, sql_default='CURRENT_TIMESTAMP')

    def __init__(self, course_id: int, name: str, code: str, term: int, **kwargs):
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


class Role(db.Entity):
    role_id = PrimaryKey(int, auto=True)

    role = Required(str, max_len=20)

    updated_at = Required(datetime, sql_default='CURRENT_TIMESTAMP')

    def __init__(self, role: str, **kwargs):
        """Internal model for roles used in the enrollments table.

        :param role: Role to create (ex 'student')
        :type role: str
        """
        super().__init__(role=role, **kwargs)


class DiscordGuild(db.Entity):
    # guild (server) snowflake
    guild_id = PrimaryKey(int)

    # entity relationships (no need to have users directly related to guilds, as channels are)
    channels = Set("DiscordChannel")

    updated_at = Required(datetime, sql_default='CURRENT_TIMESTAMP')

    def __init__(self, guild_id: int, **kwargs):
        """Model representing a discord guild, or 'server'.

        :param guild_id: Discord snowflake ID of the guild
        :type guild_id: int
        """
        super().__init__(guild_id=guild_id, **kwargs)


class DiscordChannel(db.Entity):
    # channel snowflake
    channel_id = PrimaryKey(int)
    # guild the channel is in
    guild_id = Required(DiscordGuild)
    #TODO: do we want to store any other data? perhaps some human-readable stuff for confirmation messages?

    # entity relationships
    users = Set(User)
    announcements = Set("Announcement")

    updated_at = Required(datetime, sql_default='CURRENT_TIMESTAMP')

    def __init__(self, channel_id: int, guild_id: int, **kwargs):
        """Model representing a Discord text channel.

        :param channel_id: Discord snowflake ID of the channel
        :type channel_id: int
        :param guild_id: Discord snowflake ID of the guild the channel is in
        :type guild_id: int
        """
        super().__init__(channel_id=channel_id, guild_id=guild_id, **kwargs)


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

    updated_at = Required(datetime, sql_default='CURRENT_TIMESTAMP')

    def __init__(self, assignment_id: int, course_id: int, title: str, due_at: datetime, last_modified: datetime, **kwargs):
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
        super().__init__(assignment_id=assignment_id, course_id=course_id, title=title, due_at=due_at, last_modified=last_modified, **kwargs)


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

    updated_at = Required(datetime, sql_default='CURRENT_TIMESTAMP')

    def __init__(self, discord_id: int, assignment_id: int, remind_at: datetime, **kwargs):
        """Reminder model to keep track of when reminders are due, and which have already been sent.

        :param discord_id: Discord snowflake of the user the reminder is for.
        :type discord_id: int
        :param assignment_id: Assignment ID the reminder is for.
        :type assignment_id: int
        :param remind_at: When to send the reminder, in absolute time.
        :type remind_at: datetime
        """
        super().__init__(discord_id=discord_id, assignment_id=assignment_id, remind_at=remind_at, **kwargs)


class Announcement(db.Entity):
    # user the announcement is configured for (must be a professor)
    discord_id = Required(User)
    # course the announcement is configured for
    course_id = Required(CanvasCourse)
    # discord channel to send the announcement in
    channel_id = Required(DiscordChannel)

    # whether to ping (send an "@everyone") or not
    ping = Optional(bool, default=True)

    # when the canvas course page was last checked for new announcements
    last_checked = Optional(datetime)

    updated_at = Required(datetime, sql_default='CURRENT_TIMESTAMP')

    def __init__(self, discord_id: int, course_id: int, channel_id: int, ping: bool = True, **kwargs):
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
        super().__init__(discord_id=discord_id, course_id=course_id, channel_id=channel_id, ping=ping, **kwargs)



# ===============================================================

if __name__ == "__main__":
    db.bind(provider='sqlite', filename=':memory:')
    set_sql_debug(True)
    db.generate_mapping(create_tables=True)

    with db_session:
        user = User(discord_id=1, access_token="abcdefg")
        canvas_course = CanvasCourse(course_id=2, name="test course", code="CS 3203", term=34)

        db.commit()
        
        server = DiscordGuild(guild_id=1234567)
        channel = DiscordChannel(guild_id=server.guild_id, channel_id=676767)

        assignment = Assignment(assignment_id=314, course_id=canvas_course.course_id, title="Test Assignment", due_at=datetime.now(), last_modified=datetime.now())
        db.commit()
        
        announcement = Announcement(discord_id=user.discord_id, course_id=canvas_course.course_id, channel_id=channel.channel_id)

        # roles
        student_role = Role(role="Student")
        professor_role = Role(role="Professor")
        ta_role = Role(role="TA")

        db.commit()
