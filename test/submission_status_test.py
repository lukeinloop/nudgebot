import os

import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import discord
import httpx
from bot.bot import NudgeBot
from bot.student_tools import SubmissionStatus


# These test the small functions that don't need a bot or Canvas, submission_status()
# (compares the dates) and is_valid_discord_id()
class TestSubmissionStatus(unittest.TestCase):
    def setUp(self):
        self.deadline = datetime.now(timezone.utc)

    # Submitted 2 hours before the deadline
    def test_valid_submitted(self):
        assignment = {
            "due": self.deadline,
            "submitted_at": self.deadline - timedelta(hours=2),
        }
        self.assertEqual(SubmissionStatus.submission_status(assignment), "submitted")

    # No submission date means nothing was turned in
    def test_valid_not_submitted(self):
        assignment = {"due": self.deadline, "submitted_at": None}
        self.assertEqual(
            SubmissionStatus.submission_status(assignment), "not_submitted"
        )

    # No assignment at all
    def test_invalid_null_assignment(self):
        with self.assertRaises(ValueError):
            SubmissionStatus.submission_status(None)

    # The assignment is missing the "submitted_at" field
    def test_invalid_missing_fields(self):
        with self.assertRaises(ValueError):
            SubmissionStatus.submission_status({"due": self.deadline})

    # Submitting at the exact moment of the deadline still counts as on time
    def test_boundary_exactly_at_deadline(self):
        assignment = {"due": self.deadline, "submitted_at": self.deadline}
        self.assertEqual(SubmissionStatus.submission_status(assignment), "submitted")

    # One second after the deadline is late
    def test_edge_just_after_deadline(self):
        assignment = {
            "due": self.deadline,
            "submitted_at": self.deadline + timedelta(seconds=1),
        }
        self.assertEqual(SubmissionStatus.submission_status(assignment), "late")

    def test_invalid_mixed_timezones(self):
        # Comparing a timezone-aware date with a naive one would crash in python
        assignment = {
            "due": self.deadline,
            "submitted_at": datetime.now() - timedelta(hours=2),
        }
        with self.assertRaises(ValueError):
            SubmissionStatus.submission_status(assignment)

    # CWE-89: Only real Discord IDs are allowed to reach the database lookup
    def test_discord_id_validation(self):
        # The smallest and largest IDs that fit in 64 bits
        self.assertTrue(SubmissionStatus.is_valid_discord_id(1))
        self.assertTrue(SubmissionStatus.is_valid_discord_id(2**63 - 1))

        # One past the largest, zero and negative numbers
        self.assertFalse(SubmissionStatus.is_valid_discord_id(2**63))
        self.assertFalse(SubmissionStatus.is_valid_discord_id(0))
        self.assertFalse(SubmissionStatus.is_valid_discord_id(-5))

        # Booleans count as integers in python, so they have to be rejected explicitly
        self.assertFalse(SubmissionStatus.is_valid_discord_id(True))

        # Other types
        self.assertFalse(SubmissionStatus.is_valid_discord_id(None))
        self.assertFalse(SubmissionStatus.is_valid_discord_id(12.0))
        self.assertFalse(SubmissionStatus.is_valid_discord_id("1 OR 1=1"))


class TestSubmissionsCommand(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        # A fresh bot for each test, since the command registers itself on it
        self.bot = NudgeBot(intents=discord.Intents.default())
        self.submission_status = SubmissionStatus(self.bot)

        # Mock Discord interaction
        self.interaction = MagicMock()
        self.interaction.user.id = 123456789
        self.interaction.response.defer = AsyncMock()
        self.interaction.followup.send = AsyncMock()

        # Mock Canvas database with a linked Canvas account. The command asks the
        # backend for the user with get_user(), so that is all that needs mocking
        self.mock_db = MagicMock()
        mock_user = MagicMock()
        mock_user.access_token = "fake_canvas_token"

        self.mock_db.get_user = MagicMock(return_value=mock_user)

        # Reference times, relative to now so the tests never expire
        self.now = datetime.now(timezone.utc)
        self.tomorrow = self.now + timedelta(days=1)
        self.yesterday = self.now - timedelta(days=1)

        # Fake Canvas courses
        self.fake_courses = [
            {"id": 101, "name": "Software Engineering"},
            {"id": 102, "name": "Digital Design"},
        ]

    def make_assignment(
        self,
        name,
        due_at,
        submitted_at=None,
        excused=False,
        submission_types=("online_upload",),
    ):
        # Create a Canvas assignment for testing
        # This has to mimic an assignment fetched with include[]=submission
        return {
            "name": name,
            "due_at": due_at.isoformat(),
            "html_url": "https://canvas.ou.edu/test",
            "submission_types": list(submission_types),
            "submission": {
                "submitted_at": (
                    submitted_at.isoformat() if submitted_at is not None else None
                ),
                "excused": excused,
            },
        }

    async def run_submissions(
        self, assignments_by_course, days=7, course=None, api_error=None, next_url=None
    ):
        # Mock active courses response
        mock_courses_response = MagicMock()
        mock_courses_response.json.return_value = self.fake_courses
        mock_courses_response.links = {}

        if api_error is not None:
            request = httpx.Request("GET", "https://canvas.ou.edu/api/v1/courses")
            response = httpx.Response(api_error, request=request)
            mock_courses_response.raise_for_status.side_effect = httpx.HTTPStatusError(
                "Canvas API error", request=request, response=response
            )

        # Mock one assignments response for each course that is fetched
        mock_assignments_responses = []
        for assignments in assignments_by_course:
            mock_assignments_response = MagicMock()
            mock_assignments_response.json.return_value = assignments
            mock_assignments_response.links = {}
            mock_assignments_responses.append(mock_assignments_response)

        # Canvas says where the next page is in the first assignments response
        if next_url is not None:
            mock_assignments_responses[0].links = {"next": {"url": next_url}}

        # Mock HTTP client. Each get() returns the next response in this list, in the
        # order the command makes its requests: the courses first, then the
        # assignments of each course
        mock_http = AsyncMock()
        mock_http.get.side_effect = [mock_courses_response, *mock_assignments_responses]

        # Mock async context manager
        mock_http_context = MagicMock()
        mock_http_context.__aenter__ = AsyncMock(return_value=mock_http)
        mock_http_context.__aexit__ = AsyncMock(return_value=None)

        # Run the actual submissions command
        with patch.object(self.bot, "backend", self.mock_db, create=True), patch.dict(
            os.environ, {"CANVAS_URL": "https://canvas.thisistheunittest.com"}
        ), patch("bot.student_tools.httpx.AsyncClient", return_value=mock_http_context):
            await self.submission_status.submissions(
                self.interaction, days=days, course=course
            )

        return mock_http

    # Test 1: Valid submission retrieval with every status
    async def test_get_submissions(self):
        # The first list is the Software Engineering assignments, the second is
        # Digital Design. There is one assignment for each possible status
        mock_http = await self.run_submissions(
            [
                [
                    # Submitted before it was due
                    self.make_assignment(
                        "Homework 1",
                        self.tomorrow,
                        submitted_at=self.now - timedelta(hours=2),
                    ),
                    # Submitted after it was due
                    self.make_assignment(
                        "Homework 2",
                        self.now - timedelta(days=2),
                        submitted_at=self.yesterday,
                    ),
                    # Past due and nothing submitted
                    self.make_assignment("Homework 3", self.yesterday),
                    # Past due and nothing submitted, but excused
                    self.make_assignment("Homework 4", self.yesterday, excused=True),
                    # Past due and nothing submitted, but turned in on paper
                    self.make_assignment(
                        "Reading Quiz", self.yesterday, submission_types=["on_paper"]
                    ),
                ],
                # Not due yet and nothing submitted
                [self.make_assignment("Project 1", self.tomorrow)],
            ]
        )

        # Verify the courses call plus one assignments call per course
        self.assertEqual(mock_http.get.await_count, 3)

        # Verify Canvas is reached through the CANVAS_URL environment variable
        self.assertEqual(
            mock_http.get.await_args_list[0].args[0],
            "https://canvas.thisistheunittest.com/api/v1/courses",
        )

        # Verify assignment names and courses are displayed
        self.interaction.followup.send.assert_awaited_once()
        message = self.interaction.followup.send.await_args.args[0]

        self.assertIn("Homework 1", message)
        self.assertIn("Homework 2", message)
        self.assertIn("Homework 3", message)
        self.assertIn("Project 1", message)
        self.assertIn("Software Engineering", message)
        self.assertIn("Digital Design", message)

        # Verify each assignment gets the right status
        expected_statuses = {
            "Homework 1": "Submitted",
            "Homework 2": "Submitted late",
            "Homework 3": "Missing (past due)",
            "Homework 4": "Excused",
            "Reading Quiz": "No online submission",
            "Project 1": "Not submitted yet",
        }

        for name, status in expected_statuses.items():
            block = next(block for block in message.split("\n\n") if name in block)
            self.assertIn(f"Status: **{status}**", block)

    # Test 2: Filter submissions by course
    async def test_course_filter(self):
        mock_http = await self.run_submissions(
            [[self.make_assignment("Homework 1", self.tomorrow)]],
            course="Software Engineering",
        )

        # Only the courses call and the matching course are requested
        self.assertEqual(mock_http.get.await_count, 2)

        message = self.interaction.followup.send.await_args.args[0]

        # Only Software Engineering assignments
        self.assertIn("Homework 1", message)
        self.assertIn("Software Engineering", message)
        self.assertNotIn("Digital Design", message)

    # Test 3: Boundary - Assignments outside the date range
    async def test_assignment_outside_date_range(self):
        await self.run_submissions(
            [
                [
                    self.make_assignment(
                        "Future Homework", self.now + timedelta(days=30)
                    ),
                    self.make_assignment("Old Homework", self.now - timedelta(days=30)),
                ],
                [],
            ],
            days=7,
        )

        self.interaction.followup.send.assert_awaited_once_with(
            "No assignments due within 7 days of today.", ephemeral=True
        )

    # Test 4: Edge - Canvas returns no submission object
    async def test_missing_submission(self):
        assignment = self.make_assignment("Homework 1", self.tomorrow)
        assignment["submission"] = None

        await self.run_submissions([[assignment], []])

        message = self.interaction.followup.send.await_args.args[0]

        self.assertIn("Homework 1", message)
        self.assertIn("Status: **Not submitted yet**", message)

    # Test 5: Edge - A long list is split to fit Discord's message limit
    async def test_long_reply_is_split(self):
        assignments = [
            self.make_assignment(f"Homework {i}", self.tomorrow) for i in range(15)
        ]

        await self.run_submissions([assignments, []])

        messages = [
            call.args[0] for call in self.interaction.followup.send.await_args_list
        ]

        # More than one message, none over the limit, and nothing left out
        self.assertGreater(len(messages), 1)
        for message in messages:
            self.assertLessEqual(len(message), 2000)

        for i in range(15):
            self.assertIn(f"Homework {i}", "\n\n".join(messages))

    # Test 6: Edge - Canvas returns a course's assignments over several pages
    async def test_multiple_pages(self):
        next_url = (
            "https://canvas.thisistheunittest.com/api/v1/courses/101/assignments?page=2"
        )

        # Two pages for the one course that matches the filter
        mock_http = await self.run_submissions(
            [
                [self.make_assignment("Homework 1", self.tomorrow)],
                [self.make_assignment("Homework 2", self.tomorrow)],
            ],
            course="Software Engineering",
            next_url=next_url,
        )

        # The courses call, then both pages of the course's assignments
        self.assertEqual(mock_http.get.await_count, 3)

        # The second page is requested from the address Canvas gave, as is
        second_page = mock_http.get.await_args_list[2]
        self.assertEqual(second_page.args[0], next_url)
        self.assertIsNone(second_page.kwargs["params"])

        # Assignments from both pages are displayed
        message = self.interaction.followup.send.await_args.args[0]

        self.assertIn("Homework 1", message)
        self.assertIn("Homework 2", message)

    # Test 7: User without linked Canvas
    async def test_unlinked_user(self):
        self.mock_db.get_user = MagicMock(return_value=None)

        with patch.object(self.bot, "backend", self.mock_db, create=True):
            await self.submission_status.submissions(
                self.interaction, days=7, course=None
            )

        self.interaction.followup.send.assert_awaited_once_with(
            "You haven't linked your Canvas account yet. " "Use /link to get started.",
            ephemeral=True,
        )

    # Test 8: CWE-89 - An invalid Discord ID never reaches the database
    async def test_invalid_user_id(self):
        # Not a real Discord ID, it is SQL
        self.interaction.user.id = "1; DROP TABLE user; --"

        mock_http = await self.run_submissions([])

        # The database was never asked about this user and Canvas was never called
        self.mock_db.get_user.assert_not_called()
        mock_http.get.assert_not_awaited()

        self.interaction.followup.send.assert_awaited_once_with(
            "Could not identify your Discord account.", ephemeral=True
        )

    # Test 9: Canvas API returns an error
    async def test_canvas_api_error(self):
        await self.run_submissions([], api_error=401)

        self.interaction.followup.send.assert_awaited_once_with(
            "Failed to retrieve submissions. " "Canvas API returned error status: 401",
            ephemeral=True,
        )

    # Test 10: Boundary - A list that never ends stops at the page limit
    async def test_page_limit(self):
        # Every page says there is another one after it
        mock_response = MagicMock()
        mock_response.json.return_value = []
        mock_response.links = {"next": {"url": "https://canvas.thisistheunittest.com"}}

        mock_http = AsyncMock()
        mock_http.get.return_value = mock_response

        await self.submission_status.get_all_pages(
            mock_http, "https://canvas.thisistheunittest.com", {}, {}
        )

        self.assertEqual(mock_http.get.await_count, SubmissionStatus.MAX_PAGES)

    # Test 11: Edge - CANVAS_URL is not set, so the user still gets a reply
    async def test_missing_canvas_url(self):
        # patch.dict puts the environment variables back when the block is over,
        # so removing CANVAS_URL here doesn't affect any other test
        with patch.object(self.bot, "backend", self.mock_db, create=True), patch.dict(
            os.environ
        ):
            os.environ.pop("CANVAS_URL", None)

            await self.submission_status.submissions(
                self.interaction, days=7, course=None
            )

        self.interaction.followup.send.assert_awaited_once_with(
            "An unexpected error occurred while retrieving submissions.",
            ephemeral=True,
        )


if __name__ == "__main__":
    unittest.main()
