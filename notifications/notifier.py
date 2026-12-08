import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol

from notifications.canvas_feed import course_id_from_context, parse_canvas_date
from notifications.scheduler import (
    UpcomingAssignment,
    format_announcement,
    format_reminder,
    select_due_reminders,
)

log = logging.getLogger("nudgebot.notifications")

# DM a user: (discord_id, text) -> True if it was delivered
SendDM = Callable[[int, str], Awaitable[bool]]
# post in a channel: (channel_id, text, ping_everyone) -> True if it was delivered
SendChannel = Callable[[int, str, bool], Awaitable[bool]]

# how far back to re-check for announcements, in case one shows up in
# Canvas a little after its posted_at time (dedup keys stop repeats)
ANNOUNCEMENT_OVERLAP = timedelta(days=1)

# forget sent-notification records after this long (must be longer than
# the max lead time and the announcement overlap)
SENT_RETENTION = timedelta(days=30)


class Feed(Protocol):
    """What the notifier needs from Canvas (see :class:`CanvasFeed`)."""

    async def get_courses(self, api_key: str) -> dict[int, str]: ...

    async def get_upcoming_assignments(
        self,
        api_key: str,
        course_names: dict[int, str],
        now: datetime,
        window: timedelta,
    ) -> list[UpcomingAssignment]: ...

    async def get_announcements(
        self, api_key: str, course_ids: list[int], since: datetime
    ) -> list[dict[str, Any]]: ...


class Notifier:
    """
    Checks Canvas and sends whatever notifications are due.

    :param db: The bot's :class:`database.backend.DBHandler`.
    :param feed: Canvas access, normally a :class:`CanvasFeed`.
    :param send_dm: Function that DMs a Discord user.
    :param send_channel: Function that posts in a Discord channel.
    :param clock: Returns the current time; tests replace it.
    """

    def __init__(
        self,
        db: Any,
        feed: Feed,
        send_dm: SendDM,
        send_channel: SendChannel,
        clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ):
        self.db = db
        self.feed = feed
        self.send_dm = send_dm
        self.send_channel = send_channel
        self.clock = clock

    async def run_once(self) -> None:
        """
        Do one full pass. Errors for one user or channel are logged and
        skipped so they can't stop everyone else's notifications.
        """
        for settings in await self.db.get_active_notification_settings():
            try:
                await self.notify_user(settings)
            except Exception:
                log.exception("Notifications failed for user %s", settings.discord_id)

        try:
            await self.post_channel_announcements()
        except Exception:
            log.exception("Channel announcements failed")

        await self.db.prune_sent_notifications(
            (self.clock() - SENT_RETENTION).timestamp()
        )

    async def notify_user(self, settings: Any) -> None:
        """Send one user any reminders and announcement DMs that are due."""
        api_key = await self.db.get_api_key(settings.discord_id)
        if not api_key:
            return

        now = self.clock()
        courses = await self.feed.get_courses(api_key)

        if settings.reminders_enabled and settings.lead_times:
            delivered = await self._send_reminders(settings, api_key, courses, now)
            if not delivered:
                return  # DMs are closed; don't try announcements either

        if settings.announcements_enabled:
            await self._send_announcement_dms(settings, api_key, courses, now)

    async def _send_reminders(
        self, settings: Any, api_key: str, courses: dict[int, str], now: datetime
    ) -> bool:
        """
        :return: False if a DM couldn't be delivered (user blocked DMs).
        """
        # look a bit past the longest lead time
        window = timedelta(minutes=max(settings.lead_times)) + timedelta(hours=1)
        assignments = await self.feed.get_upcoming_assignments(
            api_key, courses, now, window
        )
        already_sent = await self.db.get_sent_notification_keys(
            settings.user_id, "reminder"
        )

        for reminder in select_due_reminders(
            assignments,
            settings.lead_times,
            now,
            already_sent,
            settings.muted_courses,
        ):
            if not await self.send_dm(settings.discord_id, format_reminder(reminder)):
                return False
            await self.db.mark_notifications_sent(
                settings.user_id, "reminder", reminder.keys
            )
        return True

    async def _send_announcement_dms(
        self, settings: Any, api_key: str, courses: dict[int, str], now: datetime
    ) -> None:
        if settings.announcements_since is not None:
            since = datetime.fromtimestamp(settings.announcements_since, timezone.utc)
        else:
            since = now

        course_ids = [cid for cid in courses if cid not in settings.muted_courses]
        announcements = await self.feed.get_announcements(api_key, course_ids, since)
        already_sent = await self.db.get_sent_notification_keys(
            settings.user_id, "announcement"
        )

        for announcement in announcements:
            key = str(announcement.get("id"))
            if key in already_sent:
                continue

            posted = parse_canvas_date(announcement.get("posted_at"))
            if posted is not None and posted < since:
                continue

            course_id = course_id_from_context(announcement.get("context_code"))
            text = format_announcement(
                title=str(announcement.get("title") or "New announcement"),
                course_name=courses.get(course_id or 0, "Canvas"),
                message=announcement.get("message"),
                url=announcement.get("html_url"),
            )
            if not await self.send_dm(settings.discord_id, text):
                return
            await self.db.mark_notifications_sent(
                settings.user_id, "announcement", [key]
            )

        # move the window forward, keeping some overlap for late arrivals
        new_since = (now - ANNOUNCEMENT_OVERLAP).timestamp()
        if (
            settings.announcements_since is None
            or new_since > settings.announcements_since
        ):
            await self.db.update_notification_settings(
                settings.discord_id, announcements_since=new_since
            )

    async def post_channel_announcements(self) -> None:
        """
        Post new announcements in channels set up with /setup_announcements.

        The professor who set up the channel is the one whose Canvas token
        is used to read the course.
        """
        # older versions of the bot have no /setup_announcements; nothing to post
        get_announcements = getattr(self.db, "get_announcements", None)
        if get_announcements is None:
            return

        course_cache: dict[str, dict[int, str]] = {}

        for row in await get_announcements():
            (
                announcement_id,
                course_id,
                _guild_id,
                channel_id,
                ping,
                last_checked,
                discord_id,
            ) = row
            try:
                api_key = await self.db.get_api_key(int(discord_id))
                if not api_key:
                    continue

                if api_key not in course_cache:
                    course_cache[api_key] = await self.feed.get_courses(api_key)
                course_name = course_cache[api_key].get(
                    int(course_id), f"Course {course_id}"
                )

                since = datetime.fromtimestamp(float(last_checked or 0), timezone.utc)
                newest = since

                for announcement in await self.feed.get_announcements(
                    api_key, [int(course_id)], since
                ):
                    posted = parse_canvas_date(announcement.get("posted_at"))
                    if posted is None or posted <= since:
                        continue

                    text = format_announcement(
                        title=str(announcement.get("title") or "New announcement"),
                        course_name=course_name,
                        message=announcement.get("message"),
                        url=announcement.get("html_url"),
                        ping_everyone=bool(ping),
                    )
                    if not await self.send_channel(int(channel_id), text, bool(ping)):
                        break
                    newest = max(newest, posted)

                if newest > since:
                    await self.db.update_announcement_checked(
                        int(announcement_id), newest.timestamp()
                    )
            except Exception:
                log.exception("Announcements failed for channel %s", channel_id)
