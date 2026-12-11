"""
NudgeBot: Canvas Integration / Discord Bot

Originally written for the CS-3203 Software Engineering class at the University of Oklahoma in Fall 2026.

Copyright 2026 Group K: Luke Sewell, Janes Le, Daniel Brown. Not open source. All rights reserved.
"""

"""
Unit tests for the Canvas API calls made by /poll. httpx is mocked, so no
real Canvas requests are made and no real token is needed.
"""

import os
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import httpx

from bot.professor_tools import CANVAS_TIMEOUT, PollToCanvasGrade, canvas_base_url

CANVAS = "https://canvas.ou.edu"
CLIENT_PATH = "bot.professor_tools.httpx.AsyncClient"


def mock_http_client(response):
    """Fake httpx.AsyncClient that returns the given response."""
    mock_http = AsyncMock()
    mock_http.put.return_value = response
    mock_http.get.return_value = response

    mock_context = MagicMock()
    mock_context.__aenter__ = AsyncMock(return_value=mock_http)
    mock_context.__aexit__ = AsyncMock(return_value=None)
    return mock_http, mock_context


def json_response(data):
    response = MagicMock()
    response.json.return_value = data
    return response


def error_response(status):
    """Fake response whose raise_for_status raises like a real Canvas error."""
    request = httpx.Request("PUT", CANVAS)
    response = MagicMock()
    response.raise_for_status.side_effect = httpx.HTTPStatusError(
        "Canvas API error",
        request=request,
        response=httpx.Response(status, request=request),
    )
    return response


class CanvasTestCase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"CANVAS_URL": CANVAS})
        env.start()
        self.addCleanup(env.stop)


class TestCanvasUrl(unittest.TestCase):
    def test_uses_env_and_strips_slash(self):
        with patch.dict(os.environ, {"CANVAS_URL": "https://example.instructure.com/"}):
            self.assertEqual(canvas_base_url(), "https://example.instructure.com")

    def test_defaults_to_ou(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(canvas_base_url(), CANVAS)

    def test_plain_http_rejected(self):
        # the token is sent in a header, so it must never go over http
        with patch.dict(os.environ, {"CANVAS_URL": "http://canvas.ou.edu"}):
            with self.assertRaises(ValueError):
                canvas_base_url()


class TestPostGrade(CanvasTestCase):
    async def test_sends_correct_request(self):
        mock_http, mock_context = mock_http_client(MagicMock())

        with patch(CLIENT_PATH, return_value=mock_context) as client_class:
            await PollToCanvasGrade.post_grade("fake_token", "123", "456", 999, 2.5)

        mock_http.put.assert_awaited_once_with(
            f"{CANVAS}/api/v1/courses/123/assignments/456/submissions/999",
            headers={"Authorization": "Bearer fake_token"},
            data={"submission[posted_grade]": "2.5"},
        )
        # requests always have a timeout so a slow Canvas can't hang the bot
        client_class.assert_called_once_with(timeout=CANVAS_TIMEOUT)

    async def test_whole_number_points(self):
        mock_http, mock_context = mock_http_client(MagicMock())

        with patch(CLIENT_PATH, return_value=mock_context):
            await PollToCanvasGrade.post_grade("fake_token", "123", "456", 999, 2.0)

        self.assertEqual(
            mock_http.put.call_args.kwargs["data"], {"submission[posted_grade]": "2"}
        )

    async def test_canvas_error_raises(self):
        _, mock_context = mock_http_client(error_response(403))

        with patch(CLIENT_PATH, return_value=mock_context):
            with self.assertRaises(httpx.HTTPStatusError):
                await PollToCanvasGrade.post_grade(
                    "student_token", "123", "456", 999, 2
                )

    async def test_bad_ids_never_reach_canvas(self):
        mock_http, mock_context = mock_http_client(MagicMock())

        with patch(CLIENT_PATH, return_value=mock_context):
            for course, assignment, student in [
                ("../users", "456", 999),
                ("123", "456/../1", 999),
                ("123", "456", "999?as_user_id=1"),
            ]:
                with self.assertRaises(ValueError):
                    await PollToCanvasGrade.post_grade(
                        "fake_token", course, assignment, student, 2
                    )

        mock_http.put.assert_not_awaited()

    async def test_http_canvas_url_never_gets_the_token(self):
        mock_http, mock_context = mock_http_client(MagicMock())

        with patch.dict(os.environ, {"CANVAS_URL": "http://canvas.ou.edu"}):
            with patch(CLIENT_PATH, return_value=mock_context):
                with self.assertRaises(ValueError):
                    await PollToCanvasGrade.post_grade("fake_token", "1", "2", 3, 1)

        mock_http.put.assert_not_awaited()


class TestGetCanvasUserId(CanvasTestCase):
    async def test_returns_id(self):
        mock_http, mock_context = mock_http_client(
            json_response({"id": 321, "name": "Test Student"})
        )

        with patch(CLIENT_PATH, return_value=mock_context):
            user_id = await PollToCanvasGrade.get_canvas_user_id("fake_token")
            self.assertEqual(user_id, 321)

        mock_http.get.assert_awaited_once_with(
            f"{CANVAS}/api/v1/users/self",
            headers={"Authorization": "Bearer fake_token"},
        )

    async def test_bad_token_raises(self):
        _, mock_context = mock_http_client(error_response(401))

        with patch(CLIENT_PATH, return_value=mock_context):
            with self.assertRaises(httpx.HTTPStatusError):
                await PollToCanvasGrade.get_canvas_user_id("bad_token")

    async def test_missing_id_raises(self):
        _, mock_context = mock_http_client(json_response({"name": "no id"}))

        with patch(CLIENT_PATH, return_value=mock_context):
            with self.assertRaises(ValueError):
                await PollToCanvasGrade.get_canvas_user_id("fake_token")


class TestCanGrade(CanvasTestCase):
    async def test_teacher_can_grade(self):
        response = json_response({"manage_grades": True})
        mock_http, mock_context = mock_http_client(response)

        with patch(CLIENT_PATH, return_value=mock_context):
            self.assertTrue(await PollToCanvasGrade.can_grade("teacher_token", "123"))

        mock_http.get.assert_awaited_once_with(
            f"{CANVAS}/api/v1/courses/123/permissions",
            headers={"Authorization": "Bearer teacher_token"},
            params={"permissions[]": "manage_grades"},
        )

    async def test_text_true_accepted(self):
        # Canvas's docs show permission values as text in their example
        _, mock_context = mock_http_client(json_response({"manage_grades": "true"}))
        with patch(CLIENT_PATH, return_value=mock_context):
            self.assertTrue(await PollToCanvasGrade.can_grade("teacher_token", "123"))

    async def test_student_cannot_grade(self):
        for data in (
            {"manage_grades": False},
            {"manage_grades": "false"},
            {"manage_grades": 1},
            {"manage_grades": None},
            {},
        ):
            with self.subTest(data=data):
                _, mock_context = mock_http_client(json_response(data))
                with patch(CLIENT_PATH, return_value=mock_context):
                    self.assertFalse(
                        await PollToCanvasGrade.can_grade("student_token", "123")
                    )


class TestGetAssignmentName(CanvasTestCase):
    async def test_returns_name(self):
        response = json_response({"name": "Participation 1"})
        mock_http, mock_context = mock_http_client(response)

        with patch(CLIENT_PATH, return_value=mock_context):
            name = await PollToCanvasGrade.get_assignment_name("tok", "123", "456")

        self.assertEqual(name, "Participation 1")
        mock_http.get.assert_awaited_once_with(
            f"{CANVAS}/api/v1/courses/123/assignments/456",
            headers={"Authorization": "Bearer tok"},
        )

    async def test_assignment_not_in_course_raises(self):
        _, mock_context = mock_http_client(error_response(404))

        with patch(CLIENT_PATH, return_value=mock_context):
            with self.assertRaises(httpx.HTTPStatusError):
                await PollToCanvasGrade.get_assignment_name("tok", "123", "999")


if __name__ == "__main__":
    unittest.main()
