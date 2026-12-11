from time import sleep
import unittest, os, traceback

from backend.models import *

# make db instance in memory (no self. because models defines a global db instance)
db.bind(provider="sqlite", filename=":memory:")
db.generate_mapping(create_tables=True)


class TestModelsLite(unittest.TestCase):
    """A small, short unit test to verify the models all work. When you make a new model
    in models.py, add a short test case for it here. It doesn't need to be thorough, this is
    just to ensure we catch any big SQL setup errors here.
    """

    def setUp(self):
        super().setUp()

    def tearDown(self):
        super().tearDown()

        # don't need to delete any files, DB lives in memory for the unit test
        db.drop_all_tables(True)
        db.create_tables(True)
        db.commit()

    # === actual test methods ===
    @db_session
    def test_user(self):
        try:
            user = User(discord_id=67676767, access_token="this is a test access token")

            self.assertTrue(True)
        except Exception:
            self.fail(f"An exception occured: {traceback.format_exc()}")

    @db_session
    def test_user_canvas_id(self):
        user = User(discord_id=67676767, access_token="this is a test access token")

        canvas_id = 3141592
        user.canvas_id = canvas_id

        self.assertEqual(canvas_id, user.canvas_id)

    @db_session
    def test_canvas_course(self):
        try:
            course = CanvasCourse(
                course_id=67676767, name="Test Course 1", code="CS 3203", term=1
            )

        except Exception:
            self.fail(f"An exception occured: {traceback.format_exc()}")

    @db_session
    def test_guild(self):
        try:
            guild = DiscordGuild(guild_id=986234)

        except Exception:
            self.fail(f"An exception occured: {traceback.format_exc()}")

    @db_session
    def test_channel(self):
        try:
            guild_id = 986234
            channel_id = 23498987
            guild = DiscordGuild(guild_id=guild_id)
            channel = DiscordChannel(guild_id=guild_id, channel_id=channel_id)

        except Exception:
            self.fail(f"An exception occured: {traceback.format_exc()}")

    @db_session
    def test_assignment(self):
        try:
            course_id = 676767
            course = CanvasCourse(
                course_id=course_id, name="Test Course 1", code="CS 3203", term=1
            )
            assignment = Assignment(
                assignment_id=314,
                course_id=course_id,
                title="Test Assignment",
                due_at=datetime.now(),
                last_modified=datetime.now(),
            )

        except Exception:
            self.fail(f"An exception occured: {traceback.format_exc()}")

    @db_session
    def test_announcement(self):
        try:
            discord_id = 234987234
            course_id = 234092734
            guild_id = 986234
            channel_id = 23498987

            user = User(
                discord_id=discord_id,
                access_token="aefpoihawefpioh awpeihf apwihfpoaihwefphawfph",
            )
            course = CanvasCourse(
                course_id=course_id, name="Test Course 23 idk", code="CS 3203", term=67
            )
            guild = DiscordGuild(guild_id=guild_id)
            channel = DiscordChannel(guild_id=guild_id, channel_id=channel_id)

            announcement = Announcement(
                discord_id=discord_id, course_id=course_id, channel_id=channel_id
            )

        except Exception:
            self.fail(f"An exception occured: {traceback.format_exc()}")

    @db_session
    def test_role(self):
        try:
            student = User(
                discord_id=123456, access_token="student_token", role="Student"
            )

            professor = User(
                discord_id=123457, access_token="professor_token", role="Professor"
            )

            ta = User(discord_id=123458, access_token="ta_token", role="TA")

            assert student.role == "Student"
            assert professor.role == "Professor"
            assert ta.role == "TA"

        except Exception:
            self.fail(f"An exception occured: {traceback.format_exc()}")

    @db_session
    def test_notification_setting(self):
        try:
            setting = NotificationSetting(discord_id=67676767)

            self.assertFalse(setting.reminders_enabled)
            self.assertEqual("1440,60", setting.lead_times)

        except Exception:
            self.fail(f"An exception occured: {traceback.format_exc()}")

    @db_session
    def test_sent_notification(self):
        try:
            sent = SentNotification(
                discord_id=67676767,
                kind="reminder",
                item_key="assignment-55:1796000000:1440",
                sent_at=datetime(2026, 12, 10, 12, 0),
            )

        except Exception:
            self.fail(f"An exception occured: {traceback.format_exc()}")
