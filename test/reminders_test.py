"""
NudgeBot: Canvas Integration / Discord Bot

Originally written for the CS-3203 Software Engineering class at the University of Oklahoma in Fall 2026.

Copyright 2026 Group K: Luke Sewell, Janes Le, Daniel Brown. Not open source. All rights reserved.
"""

"""
Unit tests for the assignment reminder system (AssignmentReminders in
bot/student_tools.py and the reminder settings methods in backend/backend.py).

The scheduling tests use plain data. The notifier tests use the real
backend with an in-memory database, a fake Canvas feed and a fake
"send a DM" function, so no bot token or Canvas account is needed.
"""

import asyncio
import unittest
from datetime import datetime, timedelta, timezone
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx

from pony.orm import db_session

from backend.backend import BackendConnection
from backend.models import NotificationSetting, SentNotification, User, db
from bot.student_tools import (
    CANVAS_UNREACHABLE,
    NOT_LINKED,
    TOKEN_REJECTED,
    TOKEN_REJECTED_DM,
    AssignmentReminders,
    CanvasAuthError,
    LeadTimeError,
    ReminderNotifier,
    UpcomingAssignment,
    format_announcement,
    format_lead_time,
    format_reminder,
    html_to_text,
    is_canvas_auth_error,
    parse_lead_times,
    planner_item_to_assignment,
    reminder_key,
    resolve_course,
    select_due_reminders,
)

# the in-memory database is shared by all test files; only set it up once
if db.provider is None:
    db.bind(provider="sqlite", filename=":memory:")
if db.schema is None:
    db.generate_mapping(create_tables=True)

NOW = datetime(2026, 12, 2, 18, 0, tzinfo=timezone.utc)


def make_assignment(**overrides: Any) -> UpcomingAssignment:
    values: dict[str, Any] = {
        "item_id": "assignment-1",
        "name": "Homework 1",
        "course_id": 101,
        "course_name": "CS 3203",
        "due_at": NOW + timedelta(hours=10),
        "url": "https://canvas.ou.edu/courses/101/assignments/1",
        "submitted": False,
    }
    values.update(overrides)
    return UpcomingAssignment(**values)


class TestLeadTimes(unittest.TestCase):
    def test_parses_units_and_sorts_longest_first(self):
        self.assertEqual(parse_lead_times("2h, 1d 30m"), [1440, 120, 30])

    def test_weeks_and_duplicates(self):
        self.assertEqual(parse_lead_times("1w 7d 24h"), [10080, 1440])

    def test_rejects_garbage(self):
        for bad in ["", "   ", "tomorrow", "5", "1y", "2 hours"]:
            with self.assertRaises(LeadTimeError, msg=bad):
                parse_lead_times(bad)

    def test_rejects_out_of_range(self):
        with self.assertRaises(LeadTimeError):
            parse_lead_times("1m")
        with self.assertRaises(LeadTimeError):
            parse_lead_times("3w")

    def test_rejects_too_many(self):
        with self.assertRaises(LeadTimeError):
            parse_lead_times("1d 2d 3d 4d 5d 6d")

    def test_format(self):
        self.assertEqual(format_lead_time(1440), "1d")
        self.assertEqual(format_lead_time(1500), "1d 1h")
        self.assertEqual(format_lead_time(30), "30m")


class TestSelectDueReminders(unittest.TestCase):
    def test_nothing_due_yet(self):
        a = make_assignment(due_at=NOW + timedelta(days=3))
        self.assertEqual(select_due_reminders([a], [1440, 60], NOW, set()), [])

    def test_one_lead_time_passed(self):
        a = make_assignment(due_at=NOW + timedelta(hours=10))
        [reminder] = select_due_reminders([a], [1440, 60], NOW, set())
        self.assertEqual(reminder.lead_minutes, 1440)
        self.assertEqual(reminder.keys, (reminder_key(a, 1440),))

    def test_not_sent_twice(self):
        a = make_assignment(due_at=NOW + timedelta(hours=10))
        sent = {reminder_key(a, 1440)}
        self.assertEqual(select_due_reminders([a], [1440, 60], NOW, sent), [])

    def test_second_lead_time_fires_later(self):
        a = make_assignment(due_at=NOW + timedelta(minutes=45))
        sent = {reminder_key(a, 1440)}
        [reminder] = select_due_reminders([a], [1440, 60], NOW, sent)
        self.assertEqual(reminder.lead_minutes, 60)
        self.assertEqual(reminder.keys, (reminder_key(a, 60),))

    def test_several_passed_at_once_sends_one_message(self):
        # e.g. the bot was offline: both 1d and 1h have passed
        a = make_assignment(due_at=NOW + timedelta(minutes=30))
        [reminder] = select_due_reminders([a], [1440, 60], NOW, set())
        self.assertEqual(reminder.lead_minutes, 60)
        self.assertEqual(
            set(reminder.keys), {reminder_key(a, 1440), reminder_key(a, 60)}
        )

    def test_skips_submitted_past_due_and_muted(self):
        assignments = [
            make_assignment(item_id="assignment-1", submitted=True),
            make_assignment(item_id="assignment-2", due_at=NOW - timedelta(minutes=1)),
            make_assignment(item_id="assignment-3", course_id=999),
        ]
        self.assertEqual(
            select_due_reminders(assignments, [1440], NOW, set(), {999}), []
        )

    def test_moved_due_date_reminds_again(self):
        old = make_assignment(due_at=NOW + timedelta(hours=10))
        new = make_assignment(due_at=NOW + timedelta(hours=20))
        sent = {reminder_key(old, 1440)}
        self.assertEqual(len(select_due_reminders([new], [1440], NOW, sent)), 1)

    def test_sorted_soonest_first(self):
        later = make_assignment(
            item_id="assignment-2", due_at=NOW + timedelta(hours=20)
        )
        sooner = make_assignment(
            item_id="assignment-1", due_at=NOW + timedelta(hours=2)
        )
        reminders = select_due_reminders([later, sooner], [1440], NOW, set())
        self.assertEqual(
            [r.assignment.item_id for r in reminders], ["assignment-1", "assignment-2"]
        )


class TestFormatting(unittest.TestCase):
    def test_reminder_uses_discord_timestamps(self):
        a = make_assignment()
        [reminder] = select_due_reminders([a], [1440], NOW, set())
        text = format_reminder(reminder)
        ts = int(a.due_at.timestamp())
        self.assertIn(f"<t:{ts}:R>", text)
        self.assertIn(
            "[Homework 1](https://canvas.ou.edu/courses/101/assignments/1)", text
        )
        self.assertIn("CS 3203", text)

    def test_html_to_text(self):
        html = "<p>Exam moved to <b>Friday</b> &amp; room 120.</p><p>Bring a pencil</p>"
        self.assertEqual(
            html_to_text(html), "Exam moved to Friday & room 120.\nBring a pencil"
        )

    def test_html_to_text_truncates(self):
        self.assertEqual(len(html_to_text("a" * 5000, limit=100)), 100)

    def test_announcement_ping(self):
        text = format_announcement(
            "Exam", "CS 3203", "<p>Hi</p>", None, ping_everyone=True
        )
        self.assertTrue(text.startswith("@everyone"))
        self.assertNotIn("@everyone", format_announcement("Exam", "CS", None, None))


class TestPlannerItems(unittest.TestCase):
    def test_assignment_item(self):
        item = {
            "course_id": 101,
            "plannable_id": "55",
            "plannable_type": "assignment",
            "plannable_date": "2026-12-03T05:59:00Z",
            "plannable": {"title": "Lab 5", "due_at": "2026-12-03T05:59:00Z"},
            "submissions": {"submitted": False, "missing": False},
            "html_url": "/courses/101/assignments/55",
        }
        a = planner_item_to_assignment(item, {101: "CS 3203"})
        assert a is not None
        self.assertEqual(a.item_id, "assignment-55")
        self.assertEqual(a.name, "Lab 5")
        self.assertEqual(a.course_name, "CS 3203")
        self.assertEqual(a.url, "https://canvas.ou.edu/courses/101/assignments/55")
        self.assertEqual(a.due_at, datetime(2026, 12, 3, 5, 59, tzinfo=timezone.utc))
        self.assertFalse(a.submitted)

    def test_submitted_or_marked_complete(self):
        base = {
            "course_id": 101,
            "plannable_id": 1,
            "plannable_type": "quiz",
            "plannable": {"title": "Quiz", "due_at": "2026-12-03T05:59:00Z"},
        }
        submitted = planner_item_to_assignment(
            {**base, "submissions": {"submitted": True}}, {}
        )
        checked_off = planner_item_to_assignment(
            {
                **base,
                "submissions": False,
                "planner_override": {"marked_complete": True},
            },
            {},
        )
        assert submitted is not None and checked_off is not None
        self.assertTrue(submitted.submitted)
        self.assertTrue(checked_off.submitted)

    def test_ignores_notes_and_undated_items(self):
        note = {"plannable_type": "planner_note", "plannable_id": 1, "plannable": {}}
        undated = {"plannable_type": "assignment", "plannable_id": 2, "plannable": {}}
        self.assertIsNone(planner_item_to_assignment(note, {}))
        self.assertIsNone(planner_item_to_assignment(undated, {}))


# ---------- notifier tests with a real temporary database ----------


class TestResolveCourse(unittest.TestCase):
    COURSES = {101: "CS 3203 Software Engineering", 202: "MATH 2924 Calculus IV"}

    def test_by_id_from_autocomplete(self):
        self.assertEqual(
            resolve_course("202", self.COURSES), (202, "MATH 2924 Calculus IV")
        )

    def test_by_typed_name(self):
        self.assertEqual(resolve_course("software", self.COURSES)[0], 101)

    def test_no_match(self):
        self.assertIsNone(resolve_course("history", self.COURSES))


# ---------- notifier tests with the real backend ----------


def canvas_error(status: int) -> httpx.HTTPStatusError:
    request = httpx.Request("GET", "https://canvas.ou.edu/api/v1/courses")
    return httpx.HTTPStatusError(
        str(status), request=request, response=httpx.Response(status, request=request)
    )


# ---------- CWE-306: authentication for critical functions ----------


class TestCanvasAuthentication(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.bot = MagicMock()
        self.reminders = AssignmentReminders(self.bot)
        user = MagicMock()
        user.access_token = "stored token"
        self.bot.backend.get_user = MagicMock(return_value=user)

    def fake_feed(self, verify: Any) -> MagicMock:
        feed = MagicMock()
        feed.verify_token = AsyncMock(side_effect=verify)
        feed.close = AsyncMock()
        return feed

    async def test_valid_token_is_returned(self):
        with patch("bot.student_tools.CanvasFeed", return_value=self.fake_feed([True])):
            self.assertEqual(
                await self.reminders.authenticate_canvas_user(1), "stored token"
            )

    async def test_not_linked(self):
        self.bot.backend.get_user = MagicMock(return_value=None)
        with self.assertRaises(CanvasAuthError) as caught:
            await self.reminders.authenticate_canvas_user(1)
        self.assertEqual(str(caught.exception), NOT_LINKED)

    async def test_rejected_token(self):
        with patch(
            "bot.student_tools.CanvasFeed", return_value=self.fake_feed([False])
        ):
            with self.assertRaises(CanvasAuthError) as caught:
                await self.reminders.authenticate_canvas_user(1)
        self.assertEqual(str(caught.exception), TOKEN_REJECTED)

    async def test_canvas_down(self):
        feed = self.fake_feed(httpx.RequestError("timed out"))
        with patch("bot.student_tools.CanvasFeed", return_value=feed):
            with self.assertRaises(CanvasAuthError) as caught:
                await self.reminders.authenticate_canvas_user(1)
        self.assertEqual(str(caught.exception), CANVAS_UNREACHABLE)
        feed.close.assert_awaited()

    def make_interaction(self) -> MagicMock:
        interaction = MagicMock()
        interaction.user.id = 1
        interaction.response.defer = AsyncMock()
        interaction.followup.send = AsyncMock()
        return interaction

    async def test_reminders_not_turned_on_without_valid_token(self):
        interaction = self.make_interaction()
        with patch(
            "bot.student_tools.CanvasFeed", return_value=self.fake_feed([False])
        ):
            await self.reminders.reminders(interaction, enabled=True)

        self.bot.backend.update_notification_settings.assert_not_called()
        interaction.followup.send.assert_awaited_once_with(
            TOKEN_REJECTED, ephemeral=True
        )

    async def test_turning_reminders_off_needs_no_canvas_check(self):
        interaction = self.make_interaction()
        feed = self.fake_feed([False])
        with patch("bot.student_tools.CanvasFeed", return_value=feed):
            await self.reminders.reminders(interaction, enabled=False)

        feed.verify_token.assert_not_called()
        self.bot.backend.update_notification_settings.assert_called_once()

    async def test_announcement_dms_not_turned_on_without_valid_token(self):
        interaction = self.make_interaction()
        with patch(
            "bot.student_tools.CanvasFeed", return_value=self.fake_feed([False])
        ):
            await self.reminders.announcement_dms(interaction, enabled=True)

        self.bot.backend.update_notification_settings.assert_not_called()

    def test_is_canvas_auth_error(self):
        self.assertTrue(is_canvas_auth_error(canvas_error(401)))
        self.assertFalse(is_canvas_auth_error(canvas_error(500)))
        self.assertFalse(is_canvas_auth_error(ValueError("x")))


class FakeFeed:
    def __init__(self) -> None:
        self.courses: dict[int, str] = {101: "CS 3203", 202: "MATH 2924"}
        self.assignments: list[UpcomingAssignment] = []
        self.announcements: list[dict[str, Any]] = []
        self.error: Exception | None = None

    async def get_courses(self, api_key: str) -> dict[int, str]:
        if self.error is not None:
            raise self.error
        return self.courses

    async def get_upcoming_assignments(self, api_key, course_names, now, window):
        return [a for a in self.assignments if a.due_at <= now + window]

    async def get_announcements(self, api_key, course_ids, since):
        return [
            a
            for a in self.announcements
            if int(a["context_code"].split("_")[1]) in course_ids
        ]


class TestReminderNotifier(unittest.TestCase):
    DISCORD_ID = 424242

    def setUp(self) -> None:
        self.clear()
        with db_session:
            User(discord_id=self.DISCORD_ID, access_token="reminders test token")

        self.backend = BackendConnection(db)
        self.now = NOW
        self.feed = FakeFeed()
        self.dms: list[tuple[int, str]] = []
        self.dms_open = True

        async def send_dm(discord_id: int, text: str) -> bool:
            if not self.dms_open:
                return False
            self.dms.append((discord_id, text))
            return True

        self.notifier = ReminderNotifier(
            self.backend, self.feed, send_dm, clock=lambda: self.now
        )

    def tearDown(self) -> None:
        self.clear()

    def clear(self) -> None:
        with db_session:
            for entity in (NotificationSetting, SentNotification):
                for row in entity.select():
                    row.delete()
            user = User.get(discord_id=self.DISCORD_ID)
            if user is not None:
                user.delete()

    def run_once(self) -> None:
        asyncio.run(self.notifier.run_once())

    def test_settings_round_trip(self):
        self.assertIsNone(self.backend.get_notification_settings(self.DISCORD_ID))
        s = self.backend.update_notification_settings(
            self.DISCORD_ID, reminders_enabled=True, lead_times=[60, 1440]
        )
        assert s is not None
        self.assertTrue(s.reminders_enabled)
        self.assertEqual(s.lead_times, [1440, 60])
        self.assertFalse(s.announcements_enabled)

        s = self.backend.update_notification_settings(
            self.DISCORD_ID, muted_courses={202}
        )
        assert s is not None
        self.assertTrue(s.reminders_enabled)  # untouched
        self.assertEqual(s.muted_courses, {202})

    def test_announcements_since_keeps_time_zone(self):
        s = self.backend.update_notification_settings(
            self.DISCORD_ID, announcements_enabled=True, announcements_since=NOW
        )
        assert s is not None
        self.assertEqual(s.announcements_since, NOW)

    def test_unlinked_user_gets_none(self):
        self.assertIsNone(
            self.backend.update_notification_settings(1, reminders_enabled=True)
        )

    def test_sent_notifications(self):
        self.backend.mark_notifications_sent(self.DISCORD_ID, "reminder", ["a", "b"])
        self.backend.mark_notifications_sent(self.DISCORD_ID, "reminder", ["a"])
        self.assertEqual(
            self.backend.filter_sent_notifications(
                self.DISCORD_ID, "reminder", ["a", "b", "c"]
            ),
            {"a", "b"},
        )
        self.assertEqual(
            self.backend.filter_sent_notifications(
                self.DISCORD_ID, "announcement", ["a"]
            ),
            set(),
        )

        self.backend.prune_sent_notifications(
            datetime.now(timezone.utc) + timedelta(minutes=1)
        )
        self.assertEqual(
            self.backend.filter_sent_notifications(self.DISCORD_ID, "reminder", ["a"]),
            set(),
        )

    def test_reminder_sent_once(self):
        self.backend.update_notification_settings(
            self.DISCORD_ID, reminders_enabled=True, lead_times=[1440, 60]
        )
        self.feed.assignments = [make_assignment(due_at=NOW + timedelta(hours=5))]

        self.run_once()
        self.run_once()
        self.assertEqual(len(self.dms), 1)
        self.assertIn("Homework 1", self.dms[0][1])

        # 4h15m later the 1 hour reminder goes out
        self.now = NOW + timedelta(hours=4, minutes=15)
        self.run_once()
        self.assertEqual(len(self.dms), 2)

    def test_reminders_off_or_muted(self):
        self.feed.assignments = [make_assignment(due_at=NOW + timedelta(hours=5))]
        self.run_once()
        self.assertEqual(self.dms, [])  # never opted in

        self.backend.update_notification_settings(
            self.DISCORD_ID,
            reminders_enabled=True,
            lead_times=[1440],
            muted_courses={101},
        )
        self.run_once()
        self.assertEqual(self.dms, [])

    def test_closed_dms_retry_later(self):
        self.backend.update_notification_settings(
            self.DISCORD_ID, reminders_enabled=True, lead_times=[1440]
        )
        self.feed.assignments = [make_assignment(due_at=NOW + timedelta(hours=5))]

        self.dms_open = False
        self.run_once()
        self.dms_open = True
        self.run_once()
        self.assertEqual(len(self.dms), 1)

    def test_rejected_token_pauses_notifications(self):
        self.backend.update_notification_settings(
            self.DISCORD_ID,
            reminders_enabled=True,
            announcements_enabled=True,
            announcements_since=NOW,
            lead_times=[1440],
        )
        self.feed.error = canvas_error(401)

        self.run_once()
        self.assertEqual(self.dms, [(self.DISCORD_ID, TOKEN_REJECTED_DM)])

        s = self.backend.get_notification_settings(self.DISCORD_ID)
        assert s is not None
        self.assertFalse(s.reminders_enabled)
        self.assertFalse(s.announcements_enabled)
        self.assertEqual(s.lead_times, [1440])  # kept for when they relink

        # paused users are skipped, so the bad token isn't used again
        self.run_once()
        self.assertEqual(len(self.dms), 1)

    def test_other_canvas_errors_dont_pause(self):
        self.backend.update_notification_settings(
            self.DISCORD_ID, reminders_enabled=True, lead_times=[1440]
        )
        self.feed.error = canvas_error(500)

        self.run_once()
        s = self.backend.get_notification_settings(self.DISCORD_ID)
        assert s is not None
        self.assertTrue(s.reminders_enabled)
        self.assertEqual(self.dms, [])

    def test_announcement_dms(self):
        self.backend.update_notification_settings(
            self.DISCORD_ID,
            announcements_enabled=True,
            announcements_since=NOW - timedelta(hours=1),
            muted_courses={202},
        )
        self.feed.announcements = [
            {
                "id": 1,
                "title": "Old",
                "posted_at": "2026-12-01T00:00:00Z",
                "context_code": "course_101",
            },
            {
                "id": 2,
                "title": "Exam moved",
                "message": "<p>Friday</p>",
                "posted_at": "2026-12-02T17:30:00Z",
                "context_code": "course_101",
            },
            {
                "id": 3,
                "title": "Muted",
                "posted_at": "2026-12-02T17:30:00Z",
                "context_code": "course_202",
            },
        ]

        self.run_once()
        self.run_once()
        self.assertEqual(len(self.dms), 1)
        self.assertIn("CS 3203: Exam moved", self.dms[0][1])


if __name__ == "__main__":
    unittest.main()
