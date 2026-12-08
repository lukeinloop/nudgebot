"""
NudgeBot: Canvas Integration / Discord Bot

Originally written for the CS-3203 Software Engineering class at the University of Oklahoma in Fall 2026.

Copyright 2026 Group K: Luke Sewell, Janes Le, Daniel Brown. Not open source. All rights reserved.
"""

"""
Database access and initialization utilities for NudgeBot.

This module provides the :class:`DBHandler` class which manages the
SQLite database used by NudgeBot. It is responsible for establishing
the database connection, creating the required tables, and performing
user and Canvas credential operations.
"""

import aiosqlite

import time
from dataclasses import dataclass, field
from typing import Iterable, List

from cryptography.fernet import Fernet


class DBHandler:
    """
    Manage the SQLite database.

    The :class:`DBHandler` class provides an asynchronous interface for
    connecting to and interacting with the database.

    :param db_path: Path to the database file.
    :type db_path: str
    """

    def __init__(self, db_path: str, key_path: str):
        """
        Initialize database handler.

        :param db_path: Path to the database file.
        :type db_path: str
        """
        self.db_path = db_path
        self.db: aiosqlite.Connection

        # look for existing encryption key
        self.encryption_key: bytes
        try:
            with open(key_path, "rb") as key:
                self.encryption_key = key.read()
        # if there is no existing key, make a new one
        except FileNotFoundError as e:
            print("Existing encryption key not found, generating new one...")
            with open(key_path, "wb") as key:
                new_key = Fernet.generate_key()
                key.write(new_key)

                self.encryption_key = new_key

    async def connect(self) -> None:
        """
        Establish a connection to the SQLite database.

        The connection is configured with SQLite foreign-key enforcement
        enabled.
        """
        self.db = await aiosqlite.connect(self.db_path)
        await self.db.execute("PRAGMA foreign_keys = ON")

    async def close(self) -> None:
        """
        Safely close the connection to the SQLite database.

        Make sure to call when the program ends to release resources correctly.
        """
        await self.db.close()

    async def initialize_db(self) -> None:
        """
        Initialize the database schema.

        Creates all tables required by NudgeBot if they do not already
        exist. Existing tables are not modified.

        The database contains tables for Discord users, Canvas
        credentials, courses, enrollments, assignments, reminders,
        etc.

        .. note::

           In the future we might need to consider more robust backend
           solutions with proper backups, migrations, etc.

        """

        # Discord information
        await self.db.execute(
            "CREATE TABLE IF NOT EXISTS users ("
            "user_id INTEGER PRIMARY KEY,"  # internal ID for each user
            "discord_id VARCHAR(20) UNIQUE NOT NULL,"  # discord snowflake ID
            "canvas_user_id INTEGER UNIQUE,"  # canvas user ID
            "display_name VARCHAR(100),"  # cached from Discord
            "created_at TIMESTAMP"
            ")"
        )

        # Canvas credentials
        await self.db.execute(
            "CREATE TABLE IF NOT EXISTS canvas_credentials ("
            "credential_id INTEGER PRIMARY KEY,"
            "user_id INTEGER,"
            "canvas_base_url VARCHAR(255) NOT NULL,"  # institution's canvas domain
            "auth_type VARCHAR(20) NOT NULL,"  # should be either 'personal_token' or 'oauth2' TODO can we find a way to enum this or something
            "access_token TEXT NOT NULL,"
            "refresh_token TEXT,"  # null if using personal token
            "token_expires_at TIMESTAMP,"  # null if using nonexpiring personal token
            "linked_at TIMESTAMP,"
            "FOREIGN KEY(user_id) REFERENCES users(user_id)"
            ")"
        )

        # Canvas courses
        await self.db.execute(
            "CREATE TABLE IF NOT EXISTS courses ("
            "course_id INTEGER PRIMARY KEY,"  # matches Canvas' course ID
            "course_name VARCHAR(255) NOT NULL,"
            "course_code VARCHAR(50),"
            "term VARCHAR(50),"  # ex Sp2025, Fa 2023
            "last_synced_at TIMESTAMP"
            ")"
        )

        # Enrollments, a join table linking users to courses. Need to ensure users aren't in here for duplicate courses
        await self.db.execute(
            "CREATE TABLE IF NOT EXISTS enrollments ("
            "enrollment_id INTEGER PRIMARY KEY,"
            "user_id INTEGER,"
            "course_id INTEGER,"
            "role VARCHAR(30) NOT NULL,"  # 'student' 'teacher' 'TA' etc.
            "discord_server_id VARCHAR(20),"  # which discord server this applies to
            "FOREIGN KEY(user_id) REFERENCES users(user_id),"
            "FOREIGN KEY(course_id) REFERENCES courses(course_id)"
            ")"
        )

        # Assignment cache
        await self.db.execute(
            "CREATE TABLE IF NOT EXISTS assignments ("
            "assignment_id INTEGER PRIMARY KEY,"  # matches Canvas' assignment ID
            "course_id INTEGER,"
            "title VARCHAR(255) NOT NULL,"
            "description TEXT,"  # need to limit this so it doesn't get too large?
            "due_at TIMESTAMP,"  # base due date, may be null if overridden
            "has_overrides BOOLEAN,"  # whether to check assignment_due_overrides
            "updated_at TIMESTAMP,"  # Canvas's last-modified timestamp, not the table's updated_at timestamp
            "FOREIGN KEY(course_id) REFERENCES courses(course_id)"
            ")"
        )

        # Due-date overrides
        await self.db.execute(
            "CREATE TABLE IF NOT EXISTS assignment_due_overrides ("
            "override_id INTEGER PRIMARY KEY,"
            "assignment_id INTEGER,"
            "user_id INTEGER NULLABLE,"
            "due_at TIMESTAMP NOT NULL,"
            "FOREIGN KEY(assignment_id) REFERENCES assignments(assignment_id),"
            "FOREIGN KEY(user_id) REFERENCES users(user_id)"
            ")"
        )

        # Keep track of reminders already sent
        await self.db.execute(
            "CREATE TABLE IF NOT EXISTS reminders ("
            "reminder_id INTEGER PRIMARY KEY,"
            "user_id INTEGER,"
            "assignment_id INTEGER,"
            "remind_at TIMESTAMP NOT NULL,"
            "sent BOOLEAN DEFAULT FALSE,"
            "sent_at TIMESTAMP,"  # null until actually sent
            "FOREIGN KEY(assignment_id) REFERENCES assignments(assignment_id),"
            "FOREIGN KEY(user_id) REFERENCES users(user_id)"
            ")"
        )

        # Each user's notification preferences (one row per user, created
        # the first time they use /notifications)
        await self.db.execute(
            "CREATE TABLE IF NOT EXISTS notification_settings ("
            "user_id INTEGER PRIMARY KEY,"
            "reminders_enabled BOOLEAN NOT NULL DEFAULT 0,"
            "lead_times TEXT NOT NULL DEFAULT '1440,60',"  # minutes before due, comma separated
            "announcements_enabled BOOLEAN NOT NULL DEFAULT 0,"  # DM new Canvas announcements
            "announcements_since TIMESTAMP,"  # only DM announcements posted after this
            "muted_courses TEXT NOT NULL DEFAULT '',"  # Canvas course IDs, comma separated
            "updated_at TIMESTAMP,"
            "FOREIGN KEY(user_id) REFERENCES users(user_id)"
            ")"
        )

        # Every notification already delivered, so nothing is sent twice.
        # kind is 'reminder' or 'announcement'; item_key identifies the thing
        # (for reminders it includes the due date and lead time).
        await self.db.execute(
            "CREATE TABLE IF NOT EXISTS sent_notifications ("
            "sent_id INTEGER PRIMARY KEY,"
            "user_id INTEGER NOT NULL,"
            "kind VARCHAR(20) NOT NULL,"
            "item_key VARCHAR(100) NOT NULL,"
            "sent_at TIMESTAMP,"
            "UNIQUE(user_id, kind, item_key),"
            "FOREIGN KEY(user_id) REFERENCES users(user_id)"
            ")"
        )

        await self.db.commit()

    # Checks the "users" table for the given discord user ID
    async def get_api_key(self, discord_id: int) -> str | None:
        """
        Retrieve the Canvas API token for a Discord user.

        Searches for a Canvas API key associated with the supplied
        Discord user ID.

        :param discord_id: Discord snowflake ID of the user.
        :type discord_id: int
        :return: The user's Canvas API access token, or ``None`` if no
            token is stored.
        :rtype: str | None
        """
        cursor = await self.db.execute(
            """
            SELECT * 
            FROM users u
            JOIN canvas_credentials c ON c.user_id = u.user_id
            WHERE u.discord_id = ?
            ORDER BY c.credential_id DESC
            LIMIT 1
            """,
            (discord_id,),
        )

        token = await cursor.fetchone()
        if token is not None:
            return Fernet(self.encryption_key).decrypt(token[9]).decode("UTF-8")
        return None

    async def add_api_key(
        self, discord_id: int, canvas_base_url: str, token: str
    ) -> None:
        """
        Store a Canvas API token for a Discord user.

        First looks up the internal database user ID associated
        with the given Discord ID. If the user exists, their Canvas
        credentials are inserted into the canvas_credentials table.

        :param discord_id: Discord snowflake ID of the user.
        :type discord_id: int
        :param canvas_base_url: Base URL of the user's Canvas instance.
        :type canvas_base_url: str
        :param token: Canvas personal access token.
        :type token: str
        """
        # Find the internal database user ID from the Discord ID.
        cursor = await self.db.execute(
            """
            SELECT u.user_id
            FROM users u
            WHERE u.discord_id = ?
            LIMIT 1
            """,
            (discord_id,),
        )
        result = await cursor.fetchone()

        if result is not None:
            user_id = result[0]

            await self.db.execute(
                """
                INSERT INTO canvas_credentials (
                    user_id,
                    canvas_base_url,
                    auth_type,
                    access_token,
                    linked_at
                )
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    user_id,
                    canvas_base_url,
                    "personal token",
                    Fernet(self.encryption_key).encrypt(token.encode("UTF-8")),
                    time.time(),
                ),
            )
            await self.db.commit()
        else:
            print("Error: could not user with that discord ID!")

    async def user_exists(self, discord_id: int) -> bool:
        """
        Check whether a Discord user exists in the database.

        :param discord_id: Discord snowflake ID of the user.
        :type discord_id: int
        :return: True if the user exists, otherwise False.
        :rtype: bool
        """
        cursor = await self.db.execute(
            """
            SELECT 1 
            FROM users u
            WHERE u.discord_id = ?
            LIMIT 1
            """,
            (discord_id,),
        )

        return await cursor.fetchone() is not None

    async def create_user(self, discord_id: int, display_name: str) -> int | None:
        """
        Create a new Discord user in the database.

        :param discord_id: Discord snowflake ID of the user.
        :type discord_id: int
        :param display_name: Display name associated with the Discord user.
        :type display_name: str
        :return: The ID assigned to the newly created record.
        :rtype: int
        """
        cursor = await self.db.execute(
            """
            INSERT INTO users (discord_id, display_name, created_at)
            VALUES (?, ?, ?)            
            """,
            (discord_id, display_name, time.time()),
        )
        await self.db.commit()

        return cursor.lastrowid

    # === notification settings ===

    _SETTINGS_COLUMNS = (
        "reminders_enabled",
        "lead_times",
        "announcements_enabled",
        "announcements_since",
        "muted_courses",
    )

    @staticmethod
    def _row_to_settings(row: aiosqlite.Row) -> "NotificationSettings":
        return NotificationSettings(
            user_id=int(row[0]),
            discord_id=int(row[1]),
            reminders_enabled=bool(row[2]),
            lead_times=_int_list(row[3], descending=True),
            announcements_enabled=bool(row[4]),
            announcements_since=row[5],
            muted_courses=set(_int_list(row[6])),
        )

    _SETTINGS_SELECT = """
        SELECT s.user_id, u.discord_id, s.reminders_enabled, s.lead_times,
               s.announcements_enabled, s.announcements_since, s.muted_courses
        FROM notification_settings s
        JOIN users u ON u.user_id = s.user_id
    """

    async def get_notification_settings(
        self, discord_id: int
    ) -> "NotificationSettings | None":
        """
        Get a user's notification settings.

        :param discord_id: Discord snowflake ID of the user.
        :type discord_id: int
        :return: The settings, or None if the user never set any.
        :rtype: NotificationSettings | None
        """
        cursor = await self.db.execute(
            self._SETTINGS_SELECT + " WHERE u.discord_id = ? LIMIT 1",
            (discord_id,),
        )
        row = await cursor.fetchone()
        return self._row_to_settings(row) if row is not None else None

    async def update_notification_settings(
        self,
        discord_id: int,
        *,
        reminders_enabled: bool | None = None,
        lead_times: list[int] | None = None,
        announcements_enabled: bool | None = None,
        announcements_since: float | None = None,
        muted_courses: set[int] | None = None,
    ) -> "NotificationSettings | None":
        """
        Change some of a user's notification settings.

        Only the arguments that are given are changed. The settings row is
        created with defaults the first time.

        :param discord_id: Discord snowflake ID of the user.
        :type discord_id: int
        :return: The updated settings, or None if the user doesn't exist
            (they need to /link first).
        :rtype: NotificationSettings | None
        """
        cursor = await self.db.execute(
            "SELECT user_id FROM users WHERE discord_id = ? LIMIT 1", (discord_id,)
        )
        user = await cursor.fetchone()
        if user is None:
            return None
        user_id = int(user[0])

        await self.db.execute(
            "INSERT OR IGNORE INTO notification_settings (user_id, updated_at) VALUES (?, ?)",
            (user_id, time.time()),
        )

        changes: dict[str, object] = {}
        if reminders_enabled is not None:
            changes["reminders_enabled"] = reminders_enabled
        if lead_times is not None:
            changes["lead_times"] = ",".join(str(m) for m in lead_times)
        if announcements_enabled is not None:
            changes["announcements_enabled"] = announcements_enabled
        if announcements_since is not None:
            changes["announcements_since"] = announcements_since
        if muted_courses is not None:
            changes["muted_courses"] = ",".join(str(c) for c in sorted(muted_courses))

        if changes:
            # column names come from the fixed list above, never from user input
            assert all(column in self._SETTINGS_COLUMNS for column in changes)
            assignments = ", ".join(f"{column} = ?" for column in changes)
            await self.db.execute(
                f"UPDATE notification_settings SET {assignments}, updated_at = ? WHERE user_id = ?",
                (*changes.values(), time.time(), user_id),
            )

        await self.db.commit()
        return await self.get_notification_settings(discord_id)

    async def get_active_notification_settings(self) -> List["NotificationSettings"]:
        """
        Get settings for every user with reminders or announcement DMs on.

        :rtype: List[NotificationSettings]
        """
        cursor = await self.db.execute(
            self._SETTINGS_SELECT
            + " WHERE s.reminders_enabled = 1 OR s.announcements_enabled = 1"
        )
        return [self._row_to_settings(row) for row in await cursor.fetchall()]

    async def get_sent_notification_keys(self, user_id: int, kind: str) -> set[str]:
        """
        Get the keys of notifications of one kind already sent to a user.

        :param user_id: Internal user ID.
        :type user_id: int
        :param kind: ``'reminder'`` or ``'announcement'``.
        :type kind: str
        :rtype: set[str]
        """
        cursor = await self.db.execute(
            "SELECT item_key FROM sent_notifications WHERE user_id = ? AND kind = ?",
            (user_id, kind),
        )
        return {row[0] for row in await cursor.fetchall()}

    async def mark_notifications_sent(
        self, user_id: int, kind: str, keys: Iterable[str]
    ) -> None:
        """
        Record that notifications were delivered. Keys already recorded are
        ignored.

        :param user_id: Internal user ID.
        :type user_id: int
        :param kind: ``'reminder'`` or ``'announcement'``.
        :type kind: str
        :param keys: Item keys to record.
        :type keys: Iterable[str]
        """
        now = time.time()
        await self.db.executemany(
            "INSERT OR IGNORE INTO sent_notifications (user_id, kind, item_key, sent_at) VALUES (?, ?, ?, ?)",
            [(user_id, kind, key, now) for key in keys],
        )
        await self.db.commit()

    async def prune_sent_notifications(self, older_than: float) -> None:
        """
        Delete sent-notification records older than a Unix timestamp, so
        the table doesn't grow forever. Anything older than the longest
        lead time is safe to forget.

        :param older_than: Unix timestamp.
        :type older_than: float
        """
        await self.db.execute(
            "DELETE FROM sent_notifications WHERE sent_at < ?", (older_than,)
        )
        await self.db.commit()


def _int_list(text: str | None, descending: bool = False) -> list[int]:
    """Parse a comma separated list of integers stored in the database."""
    if not text:
        return []
    values = [int(part) for part in str(text).split(",") if part.strip()]
    return sorted(values, reverse=descending)


@dataclass
class NotificationSettings:
    """
    One user's notification preferences.

    :param user_id: Internal user ID.
    :param discord_id: Discord snowflake ID, used to send DMs.
    :param reminders_enabled: Whether assignment reminders are on.
    :param lead_times: Minutes before a due date to remind, longest first.
    :param announcements_enabled: Whether new Canvas announcements are DMed.
    :param announcements_since: Unix time; only newer announcements are sent.
    :param muted_courses: Canvas course IDs the user doesn't want notifications for.
    """

    user_id: int
    discord_id: int
    reminders_enabled: bool
    lead_times: list[int]
    announcements_enabled: bool
    announcements_since: float | None
    muted_courses: set[int] = field(default_factory=set)
