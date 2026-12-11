from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

import discord
from discord import Permissions, app_commands
import httpx
from typing import TYPE_CHECKING
import math
import os

if TYPE_CHECKING:
    from bot.bot import NudgeBot

from collections.abc import Mapping
from typing import Any, TypedDict


class PrioritizedAssignment(TypedDict):
    name: str
    course: str
    due_date: datetime
    url: str | None
    points: float
    grade_score: float
    urgency_score: float
    priority_score: float


class AssignmentReminders:
    def __init__(self, bot: NudgeBot):
        self.bot = bot

    def register_commands(self):
        command = self.bot.tree.command()(self.assignments)

        command.autocomplete("course")(self.assignments_course_autocomplete)

    # Assignments command to get upcoming Canvas assignments
    @app_commands.describe(
        days="Number of days ahead to show assignments",
        course="Course name to filter assignments by",
    )
    async def assignments(
        self,
        interaction: discord.Interaction,
        days: app_commands.Range[int, 1, 60] = 7,
        course: Optional[str] = None,
    ):
        """
        Retrieve and display the user's upcoming Canvas assignments.

        The user's stored Canvas API key is used to retrieve upcoming
        assignments from Canvas. Assignments are filtered by the specified
        number of days and can optionally be filtered by course.

        :param interaction: The Discord interaction that triggered the command.
        :type interaction: discord.Interaction
        :param days: Number of days ahead to show upcoming assignments.
        :type days: int
        :param course: Optional course name used to filter assignments.
        :type course: str | None
        """

        await interaction.response.defer(ephemeral=True)

        # Get the user's Canvas API key
        user = self.bot.backend.get_user(interaction.user.id)

        if not user:
            await interaction.followup.send(
                "You haven't linked your Canvas account yet. Use /link to get started.",
                ephemeral=True,
            )
            return

        api_key = user.access_token

        url = "https://canvas.ou.edu/api/v1/users/self/upcoming_events"
        headers = {"Authorization": f"Bearer {api_key}"}

        courses_url = "https://canvas.ou.edu/api/v1/courses"
        courses_params: httpx.QueryParams = httpx.QueryParams(
            {
                "per_page": "100",
                "enrollment_state": "active",
            }
        )

        try:
            async with httpx.AsyncClient() as http_client:
                # Get upcoming assignments
                response = await http_client.get(url, headers=headers)
                response.raise_for_status()
                events = response.json()

                # Get active courses
                courses_response = await http_client.get(
                    courses_url,
                    headers=headers,
                    params=courses_params,
                )
                courses_response.raise_for_status()
                courses_data = courses_response.json()

                course_names = {}

            for canvas_course in courses_data:
                course_id = canvas_course.get("id")
                course_name = canvas_course.get("name") or canvas_course.get(
                    "course_code", "Unnamed Course"
                )

                course_names[course_id] = course_name

            now = datetime.now(timezone.utc)
            end_date = now + timedelta(days=days)

            upcoming_assignments = []

            for event in events:
                if event.get("type") != "assignment":
                    continue

                assignment = event.get("assignment")

                if not assignment:
                    continue

                due_at = assignment.get("due_at")

                if not due_at:
                    continue

                due_date = datetime.fromisoformat(due_at.replace("Z", "+00:00"))

                if not (now <= due_date <= end_date):
                    continue

                course_id = assignment.get("course_id")
                course_name = course_names.get(course_id, "Unknown Course")

                # If the user selected a course, only include matching assignments
                if course and course.lower() not in course_name.lower():
                    continue

                upcoming_assignments.append((due_date, assignment, course_name))

            upcoming_assignments.sort(key=lambda item: item[0])

            if not upcoming_assignments:
                await interaction.followup.send(
                    f"No assignments due in the next {days} days.",
                    ephemeral=True,
                )
                return

            if course:
                heading = f"**Upcoming {course} assignments - next {days} days**\n"
            else:
                heading = f"**Upcoming assignments - next {days} days**\n"

            message_lines = [heading]

            for due_date, assignment, course_name in upcoming_assignments:
                name = assignment.get("name", "Unnamed Assignment")
                assignment_url = assignment.get("html_url")

                timestamp = int(due_date.timestamp())

                message_lines.append(
                    f"**{name}**\n"
                    f"Course: `{course_name}`\n"
                    f"Due: <t:{timestamp}:F> (<t:{timestamp}:R>)\n"
                    f"[Open in Canvas]({assignment_url})"
                )

            await interaction.followup.send(
                "\n\n".join(message_lines), ephemeral=True, suppress_embeds=True
            )

        except httpx.HTTPStatusError as e:
            await interaction.followup.send(
                f"Failed to retrieve assignments. "
                f"Canvas API returned error status: {e.response.status_code}",
                ephemeral=True,
            )

        except Exception as e:
            print(f"Assignments error: {e}")

            await interaction.followup.send(
                "An unexpected error occurred while retrieving assignments.",
                ephemeral=True,
            )

    # Autocomplete function for assigments command
    async def assignments_course_autocomplete(
        self,
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        """
        Provide course name suggestions for the assignments command.

        Retrieves the user's active Canvas courses and filters the course
        names based on the text currently entered by the user.

        :param interaction: The Discord interaction that triggered the autocomplete.
        :type interaction: discord.Interaction
        :param current: The current text entered in the course option.
        :type current: str
        :return: A list of matching Canvas course choices.
        :rtype: list[app_commands.Choice[str]]
        """
        user = self.bot.backend.get_user(interaction.user.id)

        if not user:
            return []

        api_key = user.access_token

        url = "https://canvas.ou.edu/api/v1/courses"
        headers = {"Authorization": f"Bearer {api_key}"}
        params: dict[str, str] = {
            "per_page": "100",
            "enrollment_state": "active",
        }

        try:
            async with httpx.AsyncClient() as http_client:
                response = await http_client.get(
                    url,
                    headers=headers,
                    params=params,
                )
                response.raise_for_status()
                courses_data = response.json()

            choices = []

            for canvas_course in courses_data:
                course_name = canvas_course.get("name") or canvas_course.get(
                    "course_code", "Unnamed Course"
                )

                if current.lower() in course_name.lower():
                    choices.append(
                        app_commands.Choice(
                            name=course_name[:100],
                            value=course_name,
                        )
                    )

            return choices[:25]

        except Exception as e:
            print(f"Course autocomplete error: {e}")
            return []


class AssignmentPriorityList:
    """
    Retrieves, filters, and ranks upcoming assignments based on
    assignment point values and deadline urgency.

    The class provides a discord command that allows users to view prioritized assignments
    within a specified number of days with an optional course filter.

    Priority scores are calculated using weighted grade importantance and deadline urgency.
    """

    GRADE_WEIGHT = 0.60

    URGENCY_WEIGHT = 0.40
    POINTS_NORMALIZATION = 100

    MAX_DAYS = 60

    def __init__(self, bot: NudgeBot):
        """
        Initialize the AssignmentPriorityList instance and register the priority_list command
        with the Discord bot.

        :param bot: The discord bot instance used to register commands and access backend.
        :type bot: NudgeBot
        """
        self.bot = bot

        self.bot.tree.command()(self.priority_list)

    # Command to create a priority list of what assignments to do first
    @app_commands.describe(
        days="Number of days ahead to show assignments",
        course="Course name to filter assignments by",
    )
    async def priority_list(
        self,
        interaction: discord.Interaction,
        days: app_commands.Range[int, 1, 60] = 7,
        course: Optional[str] = None,
    ):
        """
        Retrieve upcoming Canvas assignments and rank them by priority using createPriorityList().

        Priority is based on assignment point value and deadline urgency.

        :param interaction: The Discord interaction that triggered the command.
        :type interaction: discord.Interaction
        :param days: Number of days ahead to show upcoming assignments.
        :type days: int
        :param course: Optional course name used to filter assignments.
        :type course: str | None
        """

        # CWE-20: Validate the user-supplied course input
        # Ensure the course filter is a string and is not empty or whitespace-only
        if course is not None:
            if not isinstance(course, str) or not course.strip():
                await interaction.followup.send(
                    "Invalid course name. Please provide a valid course name.",
                    ephemeral=True,
                )
                return

            # Remove any leading and trailing whitespaces to normalize input
            course = course.strip()

            # Limit the course name length to prevent any excessively large input
            if len(course) > 100:
                await interaction.followup.send(
                    "Course name cannot exceed 100 characters.",
                    ephemeral=True,
                )
                return

        await interaction.response.defer(ephemeral=True)

        # Retrieve the user's Canvas API key by using their Discord user ID
        user = self.bot.backend.get_user(interaction.user.id)

        # If the user has not linked their Canvas account, notify them
        if not user:
            await interaction.followup.send(
                "You haven't linked your Canvas account yet. "
                "Use /link to get started.",
                ephemeral=True,
            )
            return

        api_key = user.access_token

        # canvas api endpoints
        events_url = "https://canvas.ou.edu/api/v1/users/self/upcoming_events"
        courses_url = "https://canvas.ou.edu/api/v1/courses"

        # authenticate requests to canvas with the user's api key
        headers = {"Authorization": f"Bearer {api_key}"}

        # request up to 100 active courses
        courses_params: dict[str, str | int] = {
            "per_page": 100,
            "enrollment_state": "active",
        }

        try:
            # The 20 second timeout helps prevent requests from hanging
            async with httpx.AsyncClient(timeout=20.0) as http_client:

                # Retrieve the user's upcoming Canvas events
                events_response = await http_client.get(
                    events_url,
                    headers=headers,
                )

                # raise an exception if canvas returns unsuccessful status
                events_response.raise_for_status()

                events_data = events_response.json()

                courses_response = await http_client.get(
                    courses_url,
                    headers=headers,
                    params=courses_params,
                )

                courses_response.raise_for_status()

                courses_data = courses_response.json()

                # Validate external API responses before processing.
                events = self.validate_events_response(events_data)

                course_names = self.validate_courses_response(courses_data)

            # Use UTC to compare assignment deadlines
            now = datetime.now(timezone.utc)

            prioritized_assignments = self.create_priority_list(
                events, days=days, course=course, now=now, course_names=course_names
            )

            # if no assignments pass the filters, notify user and stop
            if not prioritized_assignments:
                await interaction.followup.send(
                    f"No upcoming assignments found in the next {days} days.",
                    ephemeral=True,
                )
                return

            # create a heading that reflects if the user filtered by course
            if course:
                heading = (
                    f"**Assignment Priorities: {course}**\n"
                    f"Evaluating the next {days} days.\n"
                )
            else:
                heading = (
                    f"**Assignment Priorities**\n" f"Evaluating the next {days} days.\n"
                )

            # start building the discord message
            message_lines = [heading]

            # format each assignment as a numbered entry
            for index, assignment in enumerate(
                prioritized_assignments,
                start=1,
            ):
                # Convert the due date to a Unix timestamp.
                # Discord uses this format to display localized dates and times.
                due_date = assignment["due_date"]

                if not isinstance(due_date, datetime):
                    continue

                due_timestamp = int(due_date.timestamp())

                # Extract info needed to display each assignment
                name = assignment["name"]
                course_name = assignment["course"]
                priority = assignment["priority_score"]
                points = assignment["points"]
                assignment_url = assignment["url"]

                # Show a link if canvas provides one, otherwise display the plain name
                if assignment_url:
                    assignment_title = f"[{name}]({assignment_url})"
                else:
                    assignment_title = name

                # add the assignment's name, course, point value, priority score, and deadline to list of message lines
                message_lines.append(
                    f"**{index}. {assignment_title}**\n"
                    f"Course: `{course_name}`\n"
                    f"Points: `{points:g}`\n"
                    f"Priority: `{priority:.1f}/100`\n"
                    f"Due: <t:{due_timestamp}:F> "
                    f"(<t:{due_timestamp}:R>)"
                )

            # Combine the heading and assignment entries into one message, seperating with blank line
            message = "\n\n".join(message_lines)

            # send the priority list as an ephemeral discord message
            await interaction.followup.send(
                message,
                ephemeral=True,
                allowed_mentions=discord.AllowedMentions.none(),
            )

        # Error handling
        except httpx.HTTPStatusError as e:
            print(f"Canvas API error: {e.response.status_code} " f"{e.response.text}")

            await interaction.followup.send(
                "Failed to retrieve assignments. "
                f"Canvas returned HTTP {e.response.status_code}.",
                ephemeral=True,
            )

        except httpx.RequestError as e:
            print(f"Canvas connection error: {e}")

            await interaction.followup.send(
                "Could not connect to Canvas. Please try again later.",
                ephemeral=True,
            )

        except Exception as e:
            print(f"Priorities error: {e}")

            await interaction.followup.send(
                "An unexpected error occurred while calculating priorities.",
                ephemeral=True,
            )

    def create_priority_list(
        self,
        assignments: list[dict[str, object]],
        days: int = 7,
        course: str | None = None,
        now: datetime | None = None,
        course_names: dict[int, str] | None = None,
    ) -> list[PrioritizedAssignment]:
        """
        Validate, filter, and rank canvas assignments.

        Assignments are filtered to include only those with valid,
        upcoming deadlines with the requested time range. An optional
        course name can be provided to filter the results further.

        Each eligible assignment receives a priority score calculated
        using a weighted combination of grade importance and deadline urgency.
        Results are sorted from highest to lowest priority with deadlines uses to break
        ties.

        :param assignments: List of Canvas event dictionaries containing
                     assignment information.
        :type assignments: list[dict[str, object]]
        :param days: Number of days ahead to include assignments.
                     must be between 1 and MAX_DAYS.
        :type days: int
        :param course: Optional course name used to filter assignments.
        :type course: str | None
        :param now: Timezone-aware datetime used as the reference time
                    for calculating assignment deadlines. Defaults to
                    the current UTC time.
        :type now: datetime | None
        :param course_names: Mapping of Canvas course IDs to course names.
                            Used to identify and filter assignments by course.
        :type course_names: dict[int, str] | None

        :return: A list of validated assignment dictionaries containing
                assignment details, calculated scores, and priority rankings.
                Results are sorted from highest to lowest priority.
        :rtype: list[PrioritizedAssignment]
        """

        # CWE-20: Validate function parameters before processing arguments

        # ensure that days is an integer and reject any booleans
        # this is necessary because python treats booleans as a subclass of int
        if not isinstance(days, int) or isinstance(days, bool):
            raise ValueError("days must be an integer.")

        # Ensure that the requested range is within permitted limits (No negative values or high values)
        if not 1 <= days <= self.MAX_DAYS:
            raise ValueError(f"days must be between 1 and {self.MAX_DAYS}.")

        # Ensure that the current time is timezone aware to prevent
        # any errors when comparing dates with different timezone info
        if now is None:
            now = datetime.now(timezone.utc)

        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware.")

        # ensure the assignments parameter is a list before iterating it
        if not isinstance(assignments, list):
            raise ValueError("assignments must be a list.")

        course_names = course_names or {}

        end_date = now + timedelta(days=days)

        prioritized_assignments: list[PrioritizedAssignment] = []

        # CWE-20: Validate the external assignment data before processing it
        for event in assignments:

            # ensure each event is a dictionary before accessing its contents
            if not isinstance(event, dict):
                continue

            assignment = event.get("assignment")

            # ensure the assignment field contains a dictionary
            # ignore malformed events that do not match the expected structure
            if not isinstance(assignment, dict):
                continue

            # validate that the due date is provided as a string
            due_at = assignment.get("due_at")

            if not isinstance(due_at, str):
                continue

            # attempt to convert due date into a datetime object
            # ignore dates that do not follow the expected format
            try:
                due_date = datetime.fromisoformat(due_at.replace("Z", "+00:00"))
            except ValueError:
                continue

            # ensure the due date includes timezone information
            # this prevents and invalid comparisons between timezone-aware and
            # non timezone-aware datetime objects
            if due_date.tzinfo is None or due_date.utcoffset() is None:
                continue

            # Only include assignments within the requested time window.
            if not now <= due_date <= end_date:
                continue

            # Validate the course ID before using it to retrieve course information
            course_id = assignment.get("course_id")

            if not isinstance(course_id, int) or isinstance(course_id, bool):
                continue

            course_name = course_names.get(
                course_id,
                "Unknown Course",
            )

            # Apply the optional course filter.
            if course and course.lower() not in course_name.lower():
                continue

            # Ignore assignments that have already been submitted.
            if assignment.get("has_submitted_submissions", False):
                continue

            # Retrieve and validate assignment points.
            points = assignment.get("points_possible", 0)

            if (
                not isinstance(points, (int, float))
                or isinstance(points, bool)
                or not math.isfinite(points)
            ):
                points = 0.0

            points = max(float(points), 0.0)

            # Calculate grade importance.
            grade_score = points / (points + self.POINTS_NORMALIZATION)

            # Calculate deadline urgency.
            hours_remaining = (due_date - now).total_seconds() / 3600

            days_remaining = max(hours_remaining / 24, 0)

            urgency_score = 1 / (days_remaining + 1)

            # Calculate combined priority score.
            priority_score = 100 * (
                self.GRADE_WEIGHT * grade_score + self.URGENCY_WEIGHT * urgency_score
            )

            # Retrieve assignment information.
            name = assignment.get("name")

            if not isinstance(name, str):
                name = "Unnamed Assignment"

            assignment_url = assignment.get("html_url")

            if not isinstance(assignment_url, str):
                assignment_url = None

            prioritized_assignments.append(
                {
                    "name": name,
                    "course": course_name,
                    "due_date": due_date,
                    "url": assignment_url,
                    "points": points,
                    "grade_score": grade_score,
                    "urgency_score": urgency_score,
                    "priority_score": priority_score,
                }
            )

        # Highest priority first, earliest deadline breaks ties.
        prioritized_assignments.sort(
            key=lambda assignment: (
                -assignment["priority_score"],
                assignment["due_date"],
            )
        )

        return prioritized_assignments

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

    def validate_courses_response(
        self,
        data: object,
    ) -> dict[int, str]:
        """
        Validate Canvas courses and return course ID-to-name mappings.
        For CWE-20

        Ensures that the response is a list and does not exceed the
        maximum permitted number of courses. Invalid course entries are
        discarded, and courses without a valid name use their course
        code or a default name instead.

        Course names are limited to 100 characters to prevent excessively
        large values from entering Discord messages.

        :param data: Raw JSON response containing Canvas course information.
        :type data: object

        :return: A dictionary mapping valid Canvas course IDs to their
                corresponding course names.
        :rtype: dict[int, str]
        """

        # CWE-20: ensure the API response is a list before processing it
        if not isinstance(data, list):
            raise ValueError("Canvas courses response must be a list.")

        # limit the number of courses processed to prevent
        # large responses from consuming uncessary recourses
        if len(data) > 1000:
            raise ValueError("Canvas courses response exceeds the size limit.")

        course_names: dict[int, str] = {}

        for course in data:
            if not isinstance(course, dict):
                continue

            course_id = course.get("id")

            # Reject booleans because bool is a subclass of int in python
            if not isinstance(course_id, int) or isinstance(course_id, bool):
                continue

            if course_id <= 0:
                continue

            name = course.get("name")
            course_code = course.get("course_code")

            # Ensure course names are valid, non-empty strings
            # use the course code as a fall back when name is unavailable
            if isinstance(name, str) and name.strip():
                course_name = name.strip()
            elif isinstance(course_code, str) and course_code.strip():
                course_name = course_code.strip()
            else:
                course_name = "Unnamed Course"

            # Prevent unexpectedly large values from entering discord messages
            course_names[course_id] = course_name[:100]

        return course_names


class SubmissionStatus:
    """
    Shows whether the user's recent and upcoming assignments have been submitted.

    The class provides a discord command that checks the assignments due within a
    specified number of days before and after today, with an optional course filter.
    """

    # Discord rejects any message longer than this, so longer replies are split up
    MAX_MESSAGE_LENGTH = 2000

    # Canvas assignment types that cannot be submitted online (turned in on paper,
    # nothing to turn in, or not graded). These shouldn't show up as "missing"
    OFFLINE_SUBMISSION_TYPES = ("on_paper", "none", "not_graded")

    # Most pages of results to request from Canvas for one list. Canvas returns
    # 100 items at a time, and this stops us looping forever if it never says
    # that it is out of pages
    MAX_PAGES = 10

    def __init__(self, bot: NudgeBot):
        """
        Initialize the SubmissionStatus instance and register the submissions command
        with the Discord bot.

        :param bot: The discord bot instance used to register commands and access backend.
        :type bot: NudgeBot
        """
        self.bot = bot

        # Register /submissions on the bot's command tree
        command = self.bot.tree.command()(self.submissions)

        # Reuse the course autocomplete from the /assignments command, so typing in
        # the course option suggests the user's active Canvas courses
        command.autocomplete("course")(
            AssignmentReminders(bot).assignments_course_autocomplete
        )

    @app_commands.describe(
        days="Number of days before and after today to check",
        course="Course name to filter assignments by",
    )
    async def submissions(
        self,
        interaction: discord.Interaction,
        days: app_commands.Range[int, 1, 60] = 7,
        course: Optional[str] = None,
    ):
        """
        Show the submission status of the user's recent and upcoming assignments.

        Assignments due within the given number of days before or after today
        are checked. Each one is labeled as submitted, submitted late, or not
        submitted using submission_status(). Excused assignments and assignments
        that cannot be submitted online are labeled as such instead of missing.
        Long replies are split into several messages to fit Discord's length limit.

        :param interaction: The Discord interaction that triggered the command.
        :type interaction: discord.Interaction
        :param days: Number of days before and after today to check.
        :type days: int
        :param course: Optional course name used to filter assignments.
        :type course: str | None
        """
        # Discord only waits a few seconds for a reply, so acknowledge the command
        # now and send the real reply once Canvas has answered
        await interaction.response.defer(ephemeral=True)

        # CWE-89: The only value from the user that reaches the database is their
        # Discord ID, used to look up their Canvas token. Make sure it is a real
        # ID before the backend uses it. The course filter never reaches the
        # database, it is only compared to course names in memory.
        if not self.is_valid_discord_id(interaction.user.id):
            await interaction.followup.send(
                "Could not identify your Discord account.",
                ephemeral=True,
            )
            return

        # Retrieve the user's Canvas API key by using their Discord user ID
        user = self.bot.backend.get_user(interaction.user.id)

        # If the user has not linked their Canvas account, notify them
        if not user:
            await interaction.followup.send(
                "You haven't linked your Canvas account yet. Use /link to get started.",
                ephemeral=True,
            )
            return

        api_key = user.access_token

        # authenticate requests to canvas with the user's api key
        headers = {"Authorization": f"Bearer {api_key}"}

        # request up to 100 of the user's active courses per page
        courses_params: dict[str, str] = {
            "per_page": "100",
            "enrollment_state": "active",
        }

        # request up to 100 assignments per page, and include the user's own
        # submission for each one so we can tell if it was turned in
        assignment_params: dict[str, str] = {
            "per_page": "100",
            "include[]": "submission",
        }

        # Everything that talks to Canvas is inside the try, so any failure ends up
        # with a reply to the user instead of no reply at all
        try:
            # CANVAS_URL is the base address of the school's Canvas, from the .env file
            courses_url = f"{os.environ['CANVAS_URL']}/api/v1/courses"

            # Only assignments due between start_date and end_date are shown, which
            # is the requested number of days before and after right now (in UTC)
            now = datetime.now(timezone.utc)
            start_date = now - timedelta(days=days)
            end_date = now + timedelta(days=days)

            # Each result is (due date, assignment name, course name, status label,
            # link to the assignment in Canvas)
            results: list[tuple[datetime, str, str, str, str]] = []

            async with httpx.AsyncClient() as http_client:
                # Retrieve all of the user's active courses, following Canvas's pages
                courses = await self.get_all_pages(
                    http_client, courses_url, headers, courses_params
                )

                for canvas_course in courses:
                    # Use the course code if the course doesn't have a name
                    course_name = canvas_course.get("name") or canvas_course.get(
                        "course_code", "Unnamed Course"
                    )

                    # If the user selected a course, only check matching courses
                    if course and course.lower() not in course_name.lower():
                        continue

                    # Retrieve all of this course's assignments, including the
                    # user's own submission for each one
                    assignments = await self.get_all_pages(
                        http_client,
                        f"{courses_url}/{canvas_course.get('id')}/assignments",
                        headers,
                        assignment_params,
                    )

                    for assignment in assignments:
                        # Skip assignments without a due date, as there is no
                        # deadline to compare a submission to
                        due_at = assignment.get("due_at")

                        if not due_at:
                            continue

                        # Canvas gives dates in UTC ending in "Z", which
                        # fromisoformat needs written as "+00:00" instead
                        due_date = datetime.fromisoformat(due_at.replace("Z", "+00:00"))

                        # Skip assignments due outside of the requested range
                        if not (start_date <= due_date <= end_date):
                            continue

                        # Canvas includes the user's own submission, but it can
                        # be missing, and submitted_at is empty until they turn
                        # something in
                        submission = assignment.get("submission") or {}
                        submitted_at = submission.get("submitted_at")
                        submission_types = assignment.get("submission_types") or []

                        submitted_date: Optional[datetime] = None
                        if submitted_at:
                            submitted_date = datetime.fromisoformat(
                                submitted_at.replace("Z", "+00:00")
                            )

                        # Compare the dates to find out if it was on time, late,
                        # or never submitted
                        status = self.submission_status(
                            {"due": due_date, "submitted_at": submitted_date}
                        )

                        # Turn the status into the label shown to the user. The
                        # first one that fits is used, so the order matters

                        # Turned in on or before the due date
                        if status == "submitted":
                            label = "Submitted"
                        # Turned in after the due date
                        elif status == "late":
                            label = "Submitted late"
                        # Nothing turned in, but the teacher excused it
                        elif submission.get("excused"):
                            label = "Excused"
                        # Nothing turned in, but it can't be turned in on Canvas
                        elif submission_types and all(
                            t in self.OFFLINE_SUBMISSION_TYPES for t in submission_types
                        ):
                            label = "No online submission"
                        # Nothing turned in and the due date has passed
                        elif due_date < now:
                            label = "Missing (past due)"
                        # Nothing turned in, but there is still time
                        else:
                            label = "Not submitted yet"

                        results.append(
                            (
                                due_date,
                                assignment.get("name", "Unnamed Assignment"),
                                course_name,
                                label,
                                assignment.get("html_url"),
                            )
                        )

            # Soonest due date first
            results.sort(key=lambda item: item[0])

            # If nothing passes the filters, notify the user and stop
            if not results:
                await interaction.followup.send(
                    f"No assignments due within {days} days of today.",
                    ephemeral=True,
                )
                return

            # start building the discord message, one entry per assignment
            message_lines = [
                f"**Submission status - {days} days before and after today**\n"
            ]

            for due_date, name, course_name, label, assignment_url in results:
                # Convert the due date to a Unix timestamp. Discord uses this
                # format to show the date and time in each user's own timezone
                timestamp = int(due_date.timestamp())

                # Canvas doesn't always provide a link
                link = f"\n[Open in Canvas]({assignment_url})" if assignment_url else ""

                message_lines.append(
                    f"**{name}**\n"
                    f"Course: `{course_name}`\n"
                    f"Due: <t:{timestamp}:F> (<t:{timestamp}:R>)\n"
                    f"Status: **{label}**" + link
                )

            # Send in several messages if the list is too long for one, as an
            # ephemeral discord message that only the user can see
            for message in self.split_message(message_lines):
                await interaction.followup.send(message, ephemeral=True)

        # Error handling

        # Canvas answered with an error, such as 401 when the access token expired
        except httpx.HTTPStatusError as e:
            await interaction.followup.send(
                f"Failed to retrieve submissions. "
                f"Canvas API returned error status: {e.response.status_code}",
                ephemeral=True,
            )

        # Anything else, such as CANVAS_URL not being set or Canvas sending data
        # in a format we didn't expect
        except Exception as e:
            print(f"Submissions error: {e}")

            await interaction.followup.send(
                "An unexpected error occurred while retrieving submissions.",
                ephemeral=True,
            )

    async def get_all_pages(
        self,
        http_client: httpx.AsyncClient,
        url: str,
        headers: dict[str, str],
        params: dict[str, str],
    ) -> list[Any]:
        """
        Get every page of a Canvas list, not just the first one.

        Canvas only returns one page at a time and gives the address of the next
        page in the Link header, so keep following it until there isn't one.
        At most MAX_PAGES pages are requested.

        :param http_client: The HTTP client used to make the requests.
        :type http_client: httpx.AsyncClient
        :param url: The Canvas API address of the list.
        :type url: str
        :param headers: Headers sent with each request, including authorization.
        :type headers: dict[str, str]
        :param params: Query parameters for the first request.
        :type params: dict[str, str]
        :raises httpx.HTTPStatusError: If Canvas returns an error status.
        :return: The items from all of the pages, in order.
        :rtype: list[Any]
        """
        # everything collected from the pages so far
        items: list[Any] = []

        # the first request uses the query parameters we were given
        next_params: dict[str, str] | None = params

        # Stop after MAX_PAGES, in case Canvas never says it is out of pages
        for _ in range(self.MAX_PAGES):
            response = await http_client.get(url, headers=headers, params=next_params)

            # raise an exception if canvas returns an unsuccessful status
            response.raise_for_status()

            # each page is a list, so add its items to the ones we already have
            items.extend(response.json())

            # Canvas puts the address of the next page in the Link header, and
            # httpx reads it into response.links. The last page doesn't have one
            next_url = response.links.get("next", {}).get("url")

            # no next page, so we have everything
            if not next_url:
                break

            # The address of the next page already includes the query parameters
            url = next_url
            next_params = None

        return items

    def split_message(self, blocks: list[str]) -> list[str]:
        """
        Combine message blocks into messages that fit within Discord's length limit.

        Blocks are separated by a blank line and are never split in the middle.

        :param blocks: The pieces of the reply, such as the heading and each assignment.
        :type blocks: list[str]
        :return: The messages to send, in order.
        :rtype: list[str]
        """
        # messages that are full and ready to send
        messages: list[str] = []

        # the message currently being filled up
        current = ""

        for block in blocks:
            # what the current message would look like with this block added to
            # it, with a blank line in between (the first block has nothing before it)
            candidate = f"{current}\n\n{block}" if current else block

            # Start a new message if this block would push the current one over
            if current and len(candidate) > self.MAX_MESSAGE_LENGTH:
                messages.append(current)
                current = block
            else:
                current = candidate

        # the last message is never full enough to be sent inside the loop
        messages.append(current)

        return messages

    @staticmethod
    def is_valid_discord_id(discord_id: object) -> bool:
        """
        Check that a value is a valid Discord ID before it is used in a database lookup.
        For CWE-89

        Discord IDs are positive integers that fit in 64 bits. Anything else,
        such as text containing SQL, is rejected. The database layer also sends
        values as query parameters, so this is an extra layer of protection.

        :param discord_id: The value to check.
        :type discord_id: object
        :return: True if the value is a valid Discord ID, False otherwise.
        :rtype: bool
        """
        # Reject booleans because bool is a subclass of int in python
        if not isinstance(discord_id, int) or isinstance(discord_id, bool):
            return False

        # Discord IDs are positive and fit in a signed 64-bit number (2**63 - 1 is
        # the largest), which is also the biggest value the database can store
        return 0 < discord_id < 2**63

    @staticmethod
    def submission_status(assignment: Mapping[str, Any] | None) -> str:
        """
        Get the submission status of an assignment.

        A submission made exactly at the deadline counts as on time.

        :param assignment: A dict with a "due" datetime and a "submitted_at" datetime (None if nothing was submitted).
        :type assignment: Mapping[str, Any] | None
        :raises ValueError: If the assignment is None or missing/has invalid dates.
        :return: "submitted", "late", or "not_submitted".
        :rtype: str
        """
        # make sure we were given a dict (or something like one) with both dates
        if not isinstance(assignment, Mapping):
            raise ValueError("assignment must be a dict with 'due' and 'submitted_at'")

        if "due" not in assignment or "submitted_at" not in assignment:
            raise ValueError("assignment is missing 'due' or 'submitted_at'")

        due = assignment["due"]
        submitted_at = assignment["submitted_at"]

        # the due date has to be a real date, but the submission date can be empty
        if not isinstance(due, datetime):
            raise ValueError("'due' must be a datetime")

        # nothing was turned in, so there is no date to compare
        if submitted_at is None:
            return "not_submitted"

        if not isinstance(submitted_at, datetime):
            raise ValueError("'submitted_at' must be a datetime or None")

        # python can't compare a date that has a timezone with one that doesn't,
        # so check first and give a clear error instead of a confusing crash
        if (due.tzinfo is None) != (submitted_at.tzinfo is None):
            raise ValueError(
                "'due' and 'submitted_at' must both have a timezone or both not"
            )

        # on or before the due date is on time, anything after it is late
        if submitted_at <= due:
            return "submitted"
        return "late"
