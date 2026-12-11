"""
NudgeBot: Canvas Integration / Discord Bot

Originally written for the CS-3203 Software Engineering class at the University of Oklahoma in Fall 2026.

Copyright 2026 Group K: Luke Sewell, Janes Le, Daniel Brown. Not open source. All rights reserved.
"""

"""
Unit tests for /poll grading and the Discord side of the feature.
Discord and Canvas are both mocked, so no bot token or Canvas token is needed.
"""

import io
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import discord
import httpx

from bot.professor_tools import (
    MAX_ACTIVE_POLLS_PER_USER,
    ParticipationPoll,
    PollToCanvasGrade,
    PollView,
    RetryView,
)


class FakeCanvas:
    def __init__(self):
        self.grades = {}

    def post_grade(self, student_id, assignment_id, points):
        self.grades[student_id] = points


class TestAwardPollPoints(unittest.TestCase):
    def setUp(self):
        self.canvas = FakeCanvas()
        self.links = {"disc1": "canvas1", "disc2": "canvas2"}

    def award(self, poll, assignment_id="1"):
        return PollToCanvasGrade.award_poll_points(
            poll, assignment_id, self.links, self.canvas
        )

    def test_participants_awarded_points(self):
        self.award({"closed": True, "points": 2, "responders": ["disc1", "disc2"]})
        self.assertEqual(self.canvas.grades, {"canvas1": 2, "canvas2": 2})

    def test_open_poll_posts_nothing(self):
        with self.assertRaises(ValueError):
            self.award({"closed": False, "points": 2, "responders": ["disc1"]})
        self.assertEqual(self.canvas.grades, {})

    def test_duplicate_responder_awarded_once(self):
        self.award({"closed": True, "points": 2, "responders": ["disc1", "disc1"]})
        self.assertEqual(self.canvas.grades, {"canvas1": 2})

    def test_single_participant(self):
        self.award({"closed": True, "points": 5, "responders": ["disc2"]})
        self.assertEqual(self.canvas.grades, {"canvas2": 5})

    def test_zero_responses_posts_nothing(self):
        self.award({"closed": True, "points": 2, "responders": []})
        self.assertEqual(self.canvas.grades, {})

    def test_unlinked_responder_skipped_and_reported(self):
        skipped = self.award(
            {"closed": True, "points": 2, "responders": ["disc1", "disc9"]}
        )
        self.assertEqual(self.canvas.grades, {"canvas1": 2})
        self.assertEqual(skipped, ["disc9"])

    def test_invalid_points_rejected(self):
        for bad in (0, -1, "two", None, True):
            with self.subTest(points=bad):
                with self.assertRaises(ValueError):
                    self.award({"closed": True, "points": bad, "responders": ["disc1"]})
        self.assertEqual(self.canvas.grades, {})

    def test_missing_or_unsafe_assignment_id_rejected(self):
        poll = {"closed": True, "points": 2, "responders": ["disc1"]}
        for bad in ("", None, "A1", "../1"):
            with self.subTest(assignment_id=bad):
                with self.assertRaises(ValueError):
                    self.award(poll, bad)
        self.assertEqual(self.canvas.grades, {})


class TestAwardPollPointsAsync(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.links = {"disc1": "canvas1", "disc2": "canvas2"}
        self.post_grade = AsyncMock()

    async def award(self, poll, assignment_id="1"):
        return await PollToCanvasGrade.award_poll_points_async(
            poll, assignment_id, self.links, self.post_grade
        )

    async def test_awards_all_linked_responders(self):
        result = await self.award(
            {"closed": True, "points": 2, "responders": ["disc1", "disc2"]}
        )
        self.assertEqual(result["awarded"], ["disc1", "disc2"])
        self.post_grade.assert_any_await("canvas1", "1", 2)
        self.post_grade.assert_any_await("canvas2", "1", 2)

    async def test_one_failure_does_not_stop_the_rest(self):
        # first call fails, second works
        self.post_grade.side_effect = [Exception("Canvas error"), None]
        result = await self.award(
            {"closed": True, "points": 2, "responders": ["disc1", "disc2"]}
        )
        self.assertEqual(result["failed"], ["disc1"])
        self.assertEqual(result["awarded"], ["disc2"])

    async def test_unlinked_and_duplicate(self):
        result = await self.award(
            {"closed": True, "points": 1, "responders": ["disc1", "disc1", "disc9"]}
        )
        self.assertEqual(result["awarded"], ["disc1"])
        self.assertEqual(result["skipped"], ["disc9"])
        self.assertEqual(self.post_grade.await_count, 1)

    async def test_invalid_poll_posts_nothing(self):
        bad_polls = [
            ({"closed": False, "points": 2, "responders": ["disc1"]}, "1"),
            ({"closed": True, "points": 0, "responders": ["disc1"]}, "1"),
            ({"closed": True, "points": 2, "responders": ["disc1"]}, ""),
        ]
        for poll, assignment_id in bad_polls:
            with self.assertRaises(ValueError):
                await self.award(poll, assignment_id)
        self.post_grade.assert_not_awaited()

    async def test_tokens_never_logged(self):
        self.post_grade.side_effect = Exception("Bearer secret_token leaked")
        # CWE-200: the printed error must not include the exception message
        output = io.StringIO()
        with redirect_stdout(output):
            await self.award({"closed": True, "points": 2, "responders": ["disc1"]})
        self.assertIn("disc1", output.getvalue())
        self.assertNotIn("secret_token", output.getvalue())


class TestGetLinks(unittest.IsolatedAsyncioTestCase):
    async def test_only_users_with_working_tokens(self):
        tokens = {1: "token1", 2: None, 3: "bad_token"}
        canvas_ids = {"token1": 111}

        async def get_api_key(discord_id):
            return tokens[discord_id]

        async def get_canvas_user_id(token):
            if token not in canvas_ids:
                raise Exception("invalid token")
            return canvas_ids[token]

        links = await PollToCanvasGrade.get_links(
            [1, 2, 3], get_api_key, get_canvas_user_id
        )
        self.assertEqual(links, {1: 111})

    async def test_each_user_looked_up_with_their_own_token(self):
        get_api_key = AsyncMock(side_effect=lambda d: f"token-{d}")
        get_canvas_user_id = AsyncMock(return_value=5)

        await PollToCanvasGrade.get_links([1, 2], get_api_key, get_canvas_user_id)

        self.assertEqual(
            [c.args[0] for c in get_canvas_user_id.await_args_list],
            ["token-1", "token-2"],
        )


"""
Discord side of /poll
"""


def make_user(token):
    user = MagicMock()
    user.access_token = token
    return user


def make_bot(users):
    """Fake bot whose backend knows the given {discord_id: token} links."""
    bot = MagicMock()
    bot.backend.get_user.side_effect = lambda discord_id=None, **_: (
        make_user(users[discord_id]) if discord_id in users else None
    )
    return bot


def make_interaction(user_id=42, in_guild=True):
    interaction = MagicMock()
    interaction.user.id = user_id
    interaction.guild = MagicMock() if in_guild else None
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()

    message = MagicMock()
    message.id = 9001
    message.edit = AsyncMock()

    interaction.channel = MagicMock(spec=discord.TextChannel)
    interaction.channel.send = AsyncMock(return_value=message)
    return interaction


def assert_no_pings(test, allowed_mentions):
    """
    Check that a message can't ping anyone (CWE-200).

    discord.AllowedMentions doesn't support ==, so check each setting.
    """
    test.assertIsInstance(allowed_mentions, discord.AllowedMentions)
    test.assertFalse(allowed_mentions.everyone)
    test.assertFalse(allowed_mentions.users)
    test.assertFalse(allowed_mentions.roles)


def last_reply(interaction):
    args, kwargs = interaction.followup.send.call_args
    assert kwargs.get("ephemeral") is True
    return args[0]


class TestPollCommandRegistration(unittest.TestCase):
    def test_poll_command_added_to_tree(self):
        bot = MagicMock()
        PollToCanvasGrade(bot).setup_poll()
        kwargs = bot.tree.command.call_args.kwargs
        self.assertEqual(kwargs["name"], "poll")
        self.assertIn("Canvas", kwargs["description"])


class TestStartPoll(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.bot = make_bot({42: "teacher_token"})
        self.feature = PollToCanvasGrade(self.bot)
        self.interaction = make_interaction()

        self.can_grade = AsyncMock(return_value=True)
        self.get_assignment_name = AsyncMock(return_value="Participation 1")
        self.run_poll = AsyncMock()
        for name in ("can_grade", "get_assignment_name"):
            p = patch.object(PollToCanvasGrade, name, getattr(self, name))
            p.start()
            self.addCleanup(p.stop)
        p = patch.object(self.feature, "run_poll", self.run_poll)
        p.start()
        self.addCleanup(p.stop)

    async def start(self, **overrides):
        args = dict(
            question="Pick one",
            minutes=10,
            points=2,
            course_id="123",
            assignment_id="456",
        )
        args.update(overrides)
        return await self.feature.start_poll(self.interaction, **args)

    async def test_starts_poll(self):
        poll = await self.start()

        self.assertIsNotNone(poll)
        self.assertEqual(poll.creator_id, 42)
        self.assertEqual(poll.assignment_name, "Participation 1")
        self.can_grade.assert_awaited_once_with("teacher_token", "123")
        self.assertIn(9001, self.feature.active_polls)

        args, kwargs = self.interaction.channel.send.call_args
        self.assertIn("Pick one", args[0])
        self.assertIsInstance(kwargs["view"], PollView)
        self.assertIn("Poll started", last_reply(self.interaction))

    async def test_question_cannot_ping_everyone(self):
        await self.start(question="@everyone free points")
        kwargs = self.interaction.channel.send.call_args.kwargs
        assert_no_pings(self, kwargs["allowed_mentions"])

    async def test_setup_messages_are_private(self):
        await self.start()
        self.assertTrue(self.interaction.response.defer.call_args.kwargs["ephemeral"])

    async def test_dm_rejected(self):
        self.interaction.guild = None
        self.assertIsNone(await self.start())
        self.assertIn("server", last_reply(self.interaction))
        self.interaction.channel.send.assert_not_awaited()

    async def test_unlinked_user_rejected(self):
        self.interaction.user.id = 7
        self.assertIsNone(await self.start())
        self.assertIn("/link", last_reply(self.interaction))
        self.can_grade.assert_not_awaited()
        self.interaction.channel.send.assert_not_awaited()

    async def test_student_cannot_start_poll(self):
        self.can_grade.return_value = False
        self.assertIsNone(await self.start())
        self.assertIn("teachers and TAs", last_reply(self.interaction))
        self.interaction.channel.send.assert_not_awaited()
        self.assertEqual(self.feature.active_polls, {})

    async def test_bad_input_never_reaches_canvas(self):
        self.assertIsNone(await self.start(course_id="../users/self"))
        self.can_grade.assert_not_awaited()
        self.interaction.channel.send.assert_not_awaited()

    async def test_canvas_errors_explained(self):
        request = httpx.Request("GET", "https://canvas.ou.edu")
        cases = [(401, "/link"), (403, "IDs"), (404, "IDs"), (500, "try again")]
        for status, expected in cases:
            with self.subTest(status=status):
                self.can_grade.side_effect = httpx.HTTPStatusError(
                    "err",
                    request=request,
                    response=httpx.Response(status, request=request),
                )
                self.assertIsNone(await self.start())
                self.assertIn(expected, last_reply(self.interaction))
        self.interaction.channel.send.assert_not_awaited()

    async def test_canvas_unreachable(self):
        self.can_grade.side_effect = httpx.HTTPError("timed out")
        self.assertIsNone(await self.start())
        self.assertIn("Couldn't reach Canvas", last_reply(self.interaction))

    async def test_missing_channel_permission(self):
        self.interaction.channel.send.side_effect = discord.Forbidden(MagicMock(), "no")
        self.assertIsNone(await self.start())
        self.assertIn("permission", last_reply(self.interaction))
        self.assertEqual(self.feature.active_polls, {})

    async def test_too_many_active_polls(self):
        for i in range(MAX_ACTIVE_POLLS_PER_USER):
            self.feature.active_polls[i] = MagicMock(creator_id=42)
        self.assertIsNone(await self.start())
        self.assertIn("already have", last_reply(self.interaction))
        self.can_grade.assert_not_awaited()


class TestPollButton(unittest.IsolatedAsyncioTestCase):
    async def press(self, view, user_id):
        interaction = MagicMock()
        interaction.user.id = user_id
        interaction.response.send_message = AsyncMock()
        await view.participate.callback(interaction)
        args, kwargs = interaction.response.send_message.call_args
        self.assertTrue(kwargs["ephemeral"])
        return args[0]

    async def test_button_records_once(self):
        poll = ParticipationPoll.create("q", 10, 1, "1", "2")
        view = PollView(poll)
        self.assertIn("You're in", await self.press(view, 5))
        self.assertIn("already", await self.press(view, 5))
        self.assertEqual(poll.responders, [5])

    async def test_button_after_close(self):
        start = datetime.now(timezone.utc) - timedelta(minutes=5)
        poll = ParticipationPoll.create("q", 1, 1, "1", "2", now=start)
        view = PollView(poll)
        self.assertIn("closed", await self.press(view, 5))
        self.assertEqual(poll.responders, [])


class TestClosePoll(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        start = datetime.now(timezone.utc) - timedelta(minutes=10)
        self.poll = ParticipationPoll.create(
            "Pick one", 5, 2, "123", "456", creator_id=42, now=start
        )
        # 1 and 2 linked, 3 not linked, 1 pressed twice somehow
        self.poll.responders = [1, 2, 3, 1]

        self.bot = make_bot({42: "teacher_token", 1: "tok1", 2: "tok2"})
        self.feature = PollToCanvasGrade(self.bot)
        self.channel = MagicMock()
        self.channel.send = AsyncMock()
        self.message = MagicMock(id=9001)
        self.message.edit = AsyncMock()

        self.post_grade = AsyncMock()
        self.canvas_ids = AsyncMock(
            side_effect=lambda token: {"tok1": 101, "tok2": 102}[token]
        )
        for name, mock in (
            ("post_grade", self.post_grade),
            ("get_canvas_user_id", self.canvas_ids),
        ):
            p = patch.object(PollToCanvasGrade, name, mock)
            p.start()
            self.addCleanup(p.stop)

    async def close(self):
        view = PollView(self.poll)
        result = await self.feature.close_poll(
            self.channel, self.message, view, self.poll
        )
        return view, result

    async def test_grades_posted_with_creators_token(self):
        view, result = await self.close()

        self.assertEqual(result["awarded"], [1, 2])
        self.assertEqual(result["skipped"], [3])
        self.post_grade.assert_any_await("teacher_token", "123", "456", 101, 2)
        self.post_grade.assert_any_await("teacher_token", "123", "456", 102, 2)
        self.assertEqual(self.post_grade.await_count, 2)

    async def test_button_disabled(self):
        view, _ = await self.close()
        self.assertTrue(all(item.disabled for item in view.children))
        self.message.edit.assert_awaited_once()

    async def test_summary_does_not_ping(self):
        await self.close()
        args, kwargs = self.channel.send.call_args
        self.assertIn("2 of 3", args[0])
        self.assertIn("<@3>", args[0])
        assert_no_pings(self, kwargs["allowed_mentions"])

    async def test_summary_never_contains_tokens(self):
        await self.close()
        text = self.channel.send.call_args.args[0]
        for token in ("teacher_token", "tok1", "tok2"):
            self.assertNotIn(token, text)

    async def test_creator_unlinked_posts_nothing(self):
        self.bot.backend.get_user.side_effect = lambda discord_id=None, **_: None
        _, result = await self.close()
        self.post_grade.assert_not_awaited()
        self.assertEqual(result["failed"], [1, 2, 3])
        self.assertIn("no grades were posted", self.channel.send.call_args.args[0])

    async def test_message_edit_failure_still_grades(self):
        self.message.edit.side_effect = discord.HTTPException(MagicMock(), "gone")
        _, result = await self.close()
        self.assertEqual(result["awarded"], [1, 2])

    async def test_run_poll_cleans_up(self):
        self.feature.active_polls[9001] = self.poll
        view = PollView(self.poll)
        await self.feature.run_poll(self.channel, self.message, view, self.poll)
        self.assertNotIn(9001, self.feature.active_polls)
        self.channel.send.assert_awaited_once()


    async def test_retry_button_added_when_someone_missed_points(self):
        await self.close()
        self.assertIsInstance(self.channel.send.call_args.kwargs["view"], RetryView)
        self.assertEqual(self.channel.send.call_args.kwargs["view"].pending, [3])

    async def test_no_retry_button_when_everyone_got_points(self):
        self.poll.responders = [1, 2]
        await self.close()
        self.assertNotIn("view", self.channel.send.call_args.kwargs)


    async def test_retry_button_greys_out_when_it_expires(self):
        await self.close()
        retry_view = self.channel.send.call_args.kwargs["view"]
        self.assertIs(retry_view.message, self.channel.send.return_value)
        retry_view.message = MagicMock()
        retry_view.message.edit = AsyncMock()
        await retry_view.on_timeout()
        self.assertTrue(all(item.disabled for item in retry_view.children))
        retry_view.message.edit.assert_awaited_once()


class TestRetryButton(unittest.IsolatedAsyncioTestCase):
    """Test case NB-POLL-1B: Canvas fails, the teacher fixes it and retries."""

    def setUp(self):
        start = datetime.now(timezone.utc) - timedelta(minutes=10)
        self.poll = ParticipationPoll.create(
            "Pick one", 5, 2, "123", "456", creator_id=42, now=start
        )
        self.poll.responders = [1, 2]

        self.users = {42: "teacher_token", 1: "tok1", 2: "tok2"}
        self.bot = make_bot(self.users)
        self.feature = PollToCanvasGrade(self.bot)

        self.post_grade = AsyncMock()
        self.canvas_ids = AsyncMock(
            side_effect=lambda token: {"tok1": 101, "tok2": 102, "tok3": 103}[token]
        )
        for name, mock in (
            ("post_grade", self.post_grade),
            ("get_canvas_user_id", self.canvas_ids),
        ):
            p = patch.object(PollToCanvasGrade, name, mock)
            p.start()
            self.addCleanup(p.stop)

    def press(self, view, user_id):
        interaction = MagicMock()
        interaction.user.id = user_id
        interaction.response.send_message = AsyncMock()
        interaction.response.defer = AsyncMock()
        interaction.followup.send = AsyncMock()
        interaction.message.edit = AsyncMock()
        return interaction, view.retry.callback(interaction)

    async def test_only_creator_can_retry(self):
        # CWE-862: a student pressing Retry must not post any grades
        view = RetryView(self.feature, self.poll, [1, 2])
        interaction, call = self.press(view, 1)
        await call
        self.post_grade.assert_not_awaited()
        message = interaction.response.send_message.call_args
        self.assertIn("Only the person who started", message.args[0])
        self.assertTrue(message.kwargs["ephemeral"])

    async def test_canvas_down_then_retry_posts_points(self):
        # Canvas is down when the poll closes
        self.post_grade.side_effect = httpx.HTTPError("503")
        result = await self.feature.grade_responders(self.poll, [1, 2])
        self.assertEqual(result["failed"], [1, 2])

        # Canvas comes back and the teacher presses Retry
        self.post_grade.side_effect = None
        view = RetryView(self.feature, self.poll, result["failed"])
        interaction, call = self.press(view, 42)
        await call

        self.assertEqual(self.post_grade.await_count, 4)
        self.assertEqual(view.pending, [])
        self.assertTrue(all(item.disabled for item in view.children))
        reply = interaction.followup.send.call_args
        self.assertIn("Everyone has their points", reply.args[0])
        self.assertTrue(reply.kwargs["ephemeral"])

    async def test_retry_after_student_links(self):
        # student 3 wasn't linked when the poll closed, then runs /link
        view = RetryView(self.feature, self.poll, [3])
        self.users[3] = "tok3"
        _, call = self.press(view, 42)
        await call
        self.post_grade.assert_awaited_once_with("teacher_token", "123", "456", 103, 2)
        self.assertEqual(view.pending, [])

    async def test_still_failing_stays_retryable(self):
        self.post_grade.side_effect = httpx.HTTPError("503")
        view = RetryView(self.feature, self.poll, [1])
        interaction, call = self.press(view, 42)
        await call
        self.assertEqual(view.pending, [1])
        self.assertFalse(any(item.disabled for item in view.children))
        self.assertIn("Still failing", interaction.followup.send.call_args.args[0])


class TestSummary(unittest.TestCase):
    def test_long_lists_fit_in_one_message(self):
        poll = ParticipationPoll.create("q" * 300, 5, 1, "1", "2")
        poll.responders = list(range(10**17, 10**17 + 500))
        result = {
            "awarded": [],
            "skipped": poll.responders[:250],
            "failed": poll.responders[250:],
        }
        text = PollToCanvasGrade.build_summary(poll, result)
        self.assertLessEqual(len(text), 2000)
        self.assertIn("more", text)


if __name__ == "__main__":
    unittest.main()