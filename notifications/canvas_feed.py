from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from notifications.scheduler import UpcomingAssignment

CANVAS_BASE_URL = "https://canvas.ou.edu"

# planner item types that have a due date worth reminding about
REMINDABLE_TYPES = {"assignment", "quiz", "discussion_topic"}


def parse_canvas_date(value: Any) -> datetime | None:
    """Parse a Canvas ISO 8601 timestamp, returning None if it's missing or bad."""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _absolute_url(url: Any) -> str | None:
    """Planner ``html_url`` values are sometimes relative (``/courses/1/...``)."""
    if not isinstance(url, str) or not url:
        return None
    if url.startswith("/"):
        return CANVAS_BASE_URL + url
    return url


def planner_item_to_assignment(
    item: dict[str, Any], course_names: dict[int, str]
) -> UpcomingAssignment | None:
    """
    Convert one Canvas planner item into an :class:`UpcomingAssignment`.

    Returns None for items that can't be reminded about (planner notes,
    calendar events, items without a due date, etc.).

    :param item: One element of the ``/planner/items`` response.
    :param course_names: Canvas course ID -> course name.
    """
    plannable_type = item.get("plannable_type")
    if plannable_type not in REMINDABLE_TYPES:
        return None

    plannable = item.get("plannable")
    if not isinstance(plannable, dict):
        plannable = {}

    due_at = parse_canvas_date(plannable.get("due_at")) or parse_canvas_date(
        item.get("plannable_date")
    )
    if due_at is None:
        return None

    plannable_id = item.get("plannable_id")
    if plannable_id is None:
        return None

    try:
        course_id = int(item.get("course_id") or 0)
    except (TypeError, ValueError):
        course_id = 0

    course_name = (
        course_names.get(course_id) or item.get("context_name") or "Unknown Course"
    )

    # submissions is False when there's nothing to submit, otherwise a dict
    submissions = item.get("submissions")
    submitted = isinstance(submissions, dict) and bool(
        submissions.get("submitted") or submissions.get("excused")
    )

    # the user can also check items off in their Canvas planner
    override = item.get("planner_override")
    if isinstance(override, dict) and override.get("marked_complete"):
        submitted = True

    name = plannable.get("title") or plannable.get("name") or "Unnamed Assignment"

    return UpcomingAssignment(
        item_id=f"{plannable_type}-{plannable_id}",
        name=str(name),
        course_id=course_id,
        course_name=str(course_name),
        due_at=due_at,
        url=_absolute_url(item.get("html_url")),
        submitted=submitted,
    )


class CanvasFeed:
    """
    Small wrapper around the Canvas endpoints the notifier needs.

    One instance is shared by the notifier loop; it keeps a single
    ``httpx.AsyncClient`` so connections are reused across users.

    :param base_url: Canvas base URL, e.g. ``https://canvas.ou.edu``.
    :param timeout: Request timeout in seconds.
    """

    def __init__(self, base_url: str = CANVAS_BASE_URL, timeout: float = 20.0):
        self.base_url = base_url.rstrip("/")
        self._http = httpx.AsyncClient(timeout=timeout)

    async def close(self) -> None:
        await self._http.aclose()

    async def _get(self, api_key: str, path: str, params: Any = None) -> Any:
        response = await self._http.get(
            f"{self.base_url}/api/v1{path}",
            headers={"Authorization": f"Bearer {api_key}"},
            params=params,
        )
        response.raise_for_status()
        return response.json()

    async def get_courses(self, api_key: str) -> dict[int, str]:
        """Return the user's active courses as Canvas course ID -> name."""
        data = await self._get(
            api_key,
            "/courses",
            {"per_page": "100", "enrollment_state": "active"},
        )
        return {
            int(c["id"]): c.get("name") or c.get("course_code") or "Unnamed Course"
            for c in data
            if isinstance(c, dict) and "id" in c
        }

    async def get_upcoming_assignments(
        self,
        api_key: str,
        course_names: dict[int, str],
        now: datetime,
        window: timedelta,
    ) -> list[UpcomingAssignment]:
        """
        Fetch work due between ``now`` and ``now + window``.

        :param window: How far ahead to look. Should be at least the
            user's longest lead time.
        """
        data = await self._get(
            api_key,
            "/planner/items",
            {
                "start_date": now.astimezone(timezone.utc).isoformat(),
                "end_date": (now + window).astimezone(timezone.utc).isoformat(),
                "per_page": "100",
            },
        )

        results = []
        for item in data if isinstance(data, list) else []:
            if not isinstance(item, dict):
                continue
            assignment = planner_item_to_assignment(item, course_names)
            if assignment is not None:
                results.append(assignment)
        return results

    async def get_announcements(
        self, api_key: str, course_ids: list[int], since: datetime
    ) -> list[dict[str, Any]]:
        """
        Fetch announcements posted since ``since`` in the given courses.

        :return: Raw Canvas announcement objects (``id``, ``title``,
            ``message``, ``posted_at``, ``html_url``, ``context_code``),
            oldest first.
        """
        if not course_ids:
            return []

        params: list[tuple[str, str]] = [
            ("context_codes[]", f"course_{cid}") for cid in course_ids
        ]
        params += [
            ("start_date", since.astimezone(timezone.utc).isoformat()),
            ("end_date", datetime.now(timezone.utc).isoformat()),
            ("per_page", "50"),
        ]

        data = await self._get(api_key, "/announcements", params)
        announcements = (
            [a for a in data if isinstance(a, dict)] if isinstance(data, list) else []
        )

        def posted(a: dict[str, Any]) -> datetime:
            return parse_canvas_date(a.get("posted_at")) or since

        announcements.sort(key=posted)
        return announcements


def course_id_from_context(context_code: Any) -> int | None:
    """Turn ``"course_123"`` into ``123``."""
    if isinstance(context_code, str) and context_code.startswith("course_"):
        rest = context_code[len("course_") :]
        if rest.isdigit():
            return int(rest)
    return None
