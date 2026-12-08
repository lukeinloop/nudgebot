import unittest
from unittest.mock import AsyncMock, MagicMock, patch
from requests.exceptions import HTTPError
import httpx

from bot.bot import courses, client

class TestCourses(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        # Mock Discord interaction
        self.interaction = MagicMock()
        self.interaction.user.id = 123456789

        # Mock Discord's asynchronous interaction methods
        self.interaction.response.defer = AsyncMock()
        self.interaction.followup.send = AsyncMock()
        
        self.fake_courses = [
            MagicMock(name="CS 3203", code="CS3203"),
            MagicMock(name="CS 3613", code="CS3613"),
        ]

        self.mock_backend = MagicMock()
        self.mock_backend.get_courses_by_user.return_value = self.fake_courses

        self.original_backend = getattr(client, "backend", None)
        client.backend = self.mock_backend

    async def run_courses(self, course_data, api_error=None):
        # Mock the Canvas API response
        mock_response = MagicMock()
        mock_response.json.return_value = course_data

        if api_error is not None:
            request = httpx.Request(
                "GET", "https://canvas.ou.edu/api/v1/courses"
            )
            response = httpx.Response(
                api_error, request=request
            )
            mock_response.raise_for_status.side_effect = (
                httpx.HTTPStatusError(
                    "Canvas API error",
                    request=request,
                    response=response
                )
            )

        # Mock the HTTP client
        mock_http = AsyncMock()
        mock_http.get.return_value = mock_response

        mock_context = MagicMock()
        mock_context.__aenter__ = AsyncMock(
            return_value=mock_http
        )
        mock_context.__aexit__ = AsyncMock(
            return_value=None
        )

        # Run the actual /courses command
        with patch.object(
            client, "db", self.mock_db, create=True
        ), patch(
            "bot.bot.httpx.AsyncClient",
            return_value=mock_context
        ):
            await courses.callback(self.interaction)

        return mock_http

    # Test 1: Successfully retrieve courses
    async def test_get_courses(self):
        await courses.callback(self.interaction)

        self.mock_backend.get_courses_by_user.assert_called_once_with(
            self.interaction.user.id
        )

        self.interaction.followup.send.assert_called_once()

        message = self.interaction.followup.send.call_args.args[0]

        self.assertIn("CS 3203", message)
        self.assertIn("CS3203", message)

    # Test 2: No active courses
    async def test_no_courses(self):
        self.mock_backend.get_courses_by_user.return_value = []

        await courses.callback(self.interaction)

        self.interaction.followup.send.assert_called_once_with(
            "No active courses found.",
            ephemeral=True
        )

    # Test 3: User has not linked Canvas
    async def test_unlinked_user(self):
        self.mock_backend.get_courses_by_user.return_value = []

        await courses.callback(self.interaction)

        self.interaction.followup.send.assert_called_once_with(
            "No active courses found.",
            ephemeral=True
        )

    # Test 4: Canvas API returns an error
    async def test_canvas_api_error(self):
        self.mock_backend.get_courses_by_user.side_effect = HTTPError(
            "401 Unauthorized"
        )

        with self.assertRaises(HTTPError):
            await courses.callback(self.interaction)

    def tearDown(self):
        if self.original_backend is None:
            delattr(client, "backend")
        else:
            client.backend = self.original_backend



if __name__ == "__main__":
    unittest.main()
