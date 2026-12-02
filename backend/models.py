from datetime import datetime
from time import time

from pony.orm import Database, Required, Optional, PrimaryKey, db_session, set_sql_debug

#TODO can we... move this somewhere else??? I don't like having big objects declared at the top like this...
db = Database()

# TODO: https://stackoverflow.com/questions/14461851/how-to-have-an-automatic-timestamp-in-sqlite


#TODO: explain how these models work,
# include a link to the documentation,
# and also include a requirement for having: "updated_at = Required(datetime, sql_default='CURRENT_TIMESTAMP')" at the end of it or something


class User(db.Entity):
    """User model for keeping track of Discord and Canvas IDs."""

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


class CanvasCourse(db.Entity):
    """Canvas course model, see:
    https://developerdocs.instructure.com/services/canvas/resources/courses
    """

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


class Role(db.Entity):
    """Internal constant model for roles used in the enrollments table."""

    role = Required(str, max_len=20)

    updated_at = Required(datetime, sql_default='CURRENT_TIMESTAMP')


class DiscordGuild(db.Entity):
    """TODO: docstring"""

    # guild (server) snowflake
    guild_id = PrimaryKey(int)

    # entity relationships (no need to have users directly related to guilds, as channels are)
    channels = Set("DiscordChannel")

    updated_at = Required(datetime, sql_default='CURRENT_TIMESTAMP')


class DiscordChannel(db.Entity):
    """TODO: docstring"""

    # channel snowflake
    channel_id = PrimaryKey(int)
    # guild the channel is in
    guild_id = Required(DiscordGuild)
    #TODO: do we want to store any other data? perhaps some human-readable stuff for confirmation messages?

    # entity relationships
    users = Set(User)
    announcements = Set("Announcement")

    updated_at = Required(datetime, sql_default='CURRENT_TIMESTAMP')


class Assignment(db.Entity):
    """Assignment model for caching Canvas data."""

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


class Announcement(db.Entity):
    """TODO: docstring"""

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



# ===============================================================

if __name__ == "__main__":
    db.bind(provider='sqlite', filename=':memory:')
    set_sql_debug(True)
    db.generate_mapping(create_tables=True)

    with db_session:
        internal_user = InternalUser()
        canvas_user = CanvasUser()
        canvas_course = CanvasCourse()
        server = DiscordGuild()
        channel = DiscordChannel()
        announcement = Announcement()
        assignment = Assignment()

        #TODO make roles
        role = Role()

        db.commit()
