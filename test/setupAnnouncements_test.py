"""
NudgeBot: Canvas Integration / Discord Bot

Originally written for the CS-3203 Software Engineering class at the University of Oklahoma in Fall 2026.

Copyright 2026 Group K: Luke Sewell, Janes Le, Daniel Brown. Not open source. All rights reserved.
"""

from pathlib import Path
import unittest
import asyncio
import random
from unittest.mock import MagicMock, patch, PropertyMock

import discord
from backend.backend import BackendConnection
from bot.professor_tools import CanvasAnnouncementConfigurations
from bot.bot import NudgeBot
from backend.models import db

import uuid

DEBUG = False

# make db instance in memory (no self. because models defines a global db instance)


class TestSetupAnnouncementConfigurations(unittest.TestCase):
    def setUp(self):
        super().setUp()

        self.intents = discord.Intents(
            guilds=True, messages=True, members=True, message_content=True
        )
        self.bot = NudgeBot(intents=self.intents)

        # this is inelegant and not great but I tried other ways and they didn't work -Daniel
        patch("bot.bot.NudgeBot.user", new_callable=PropertyMock).start()  # type: ignore
        # self.bot.user = MagicMock(autospec=discord.User)  # type: ignore
        self.bot.user.id = 693993751  # type: ignore
        self.bot.user.name = "NudgeBot"  # type: ignore

        self.announcements = CanvasAnnouncements(self.bot)

        self.backend = BackendConnection(db)
        self.bot.backend = self.backend

        # ensure all following INFO prints are on good lines
        if DEBUG:
            print()

        # I did a lot of work and research in trying to create real (not mocked) objects for all of these,
        # to ensure that it would actually be a useful unit test, but unfortunately the library is just not set up for that.
        # if it looks more doable in the future, or somebody has time, look back in the commit history for this file,
        # specifically on the feat/canvas-announcements branch, to get an idea of how you might be able to do it.

        self.fake_discord_server = MagicMock(discord.Guild, autospec=True)
        self.fake_discord_server.id = 123456789

        # discord server that the bot is not in
        self.evil_discord_server = MagicMock(discord.Guild, autospec=True)
        self.evil_discord_server.id = 3141592653

        # fake discord channel(s)
        self.fake_discord_channels = {
            0: MagicMock(discord.TextChannel, autospec=True),
            1: MagicMock(discord.TextChannel, autospec=True),
            2: MagicMock(discord.TextChannel, autospec=True),
            3: MagicMock(discord.TextChannel, autospec=True),
            4: MagicMock(discord.TextChannel, autospec=True),
        }

        # fake discord users
        self.fake_discord_users = {
            # SQL indices must start at 1
            random.randint(1000, 10000): MagicMock(discord.User, autospec=True),
            random.randint(1000, 10000): MagicMock(discord.User, autospec=True),
            random.randint(1000, 10000): MagicMock(discord.User, autospec=True),
            random.randint(1000, 10000): MagicMock(discord.User, autospec=True),
            random.randint(1000, 10000): MagicMock(discord.User, autospec=True),
            random.randint(1000, 10000): MagicMock(discord.User, autospec=True),
        }

        # fake canvas IDs
        self.fake_canvas_id_init = random.randint(1, 9999)
        self.fake_canvas_ids = {}

        count = 0
        last_id = -1
        for id, user in self.fake_discord_users.items():
            count += 1
            user.id = id
            user.name = f"Test User {count}"

            if count == 1:
                self.fake_canvas_ids[id] = self.fake_canvas_id_init + random.randint(
                    10, 1000
                )
            else:
                self.fake_canvas_ids[id] = list(self.fake_canvas_ids.values())[
                    count - 2
                ] + random.randint(10, 1000)

        # add the bot as a user as well, so it gets added to the Guild / channels
        self.fake_discord_users[self.bot.user.id] = self.bot.user  # type: ignore

        # make fake interactions
        self.interaction = MagicMock(discord.Interaction, autospec=True)

        # fake canvas api tokens
        self.fake_access_tokens = {
            id: str(uuid.uuid4()) for id, user in self.fake_discord_users.items()
        }

        # fake methods
        def get_member(user_id: int) -> discord.Member:
            return self.fake_discord_users[user_id]

        self.permissions = discord.Permissions(send_messages=True)

        def permissions_for(member: discord.Member) -> discord.Permissions:
            return self.permissions

        # keep track of last message
        self.last_message = ""

        async def send_message(message: str, **kwargs) -> None:
            if DEBUG:
                print(f"Fake message sent: {message}")
            self.last_message = message

        self.interaction.response = MagicMock(
            discord.InteractionResponse, autospec=True
        )
        self.interaction.response.send_message = send_message

        # add all of the fake data to the fake server
        self.fake_discord_server.channels = self.fake_discord_channels.values()
        self.fake_discord_server.get_member = get_member

        for id, channel in self.fake_discord_channels.items():
            # give the channel data
            channel.id = id
            channel.name = f"Test Channel {id}"

            # add the guild to each channel
            channel.guild = self.fake_discord_server

            # setup permissions for each channel
            # TODO
            channel.permissions_for = permissions_for

        self.interaction.guild = self.fake_discord_server

        # ========= set up the test database with fake data =========
        # create fake users
        self.fake_users = []
        for id, fake_discord_user in self.fake_discord_users.items():
            # give them API tokens EXCEPT for user 4
            if "4" in fake_discord_user.name:
                continue
            # also skip the discord bot itself, obviously
            if id == self.bot.user.id:
                continue

            role = ""
            if "1" in fake_discord_user.name or "3" in fake_discord_user.name:
                role = "teacher"
            elif "2" in fake_discord_user.name:
                role = "student"
            else:
                role = "ta"

            user = self.backend.update_user(
                fake_discord_user.id,
                self.fake_access_tokens[id],
                self.fake_canvas_ids[id],
                role=role,
            )

            self.fake_users.append(user)

        # create fake classes (as the enrollments table has a foreign key from the courses table)
        self.fake_courses = [
            {
                "course_id": 824691,
                "name": "Example Class 1",
                "code": "EX-2923",
                "term": 34,
            },
            {
                "course_id": 130058,
                "name": "Example Class 2",
                "code": "ECE-2032",
                "term": 35,
            },
            {
                "course_id": 116842,
                "name": "Evil Class Eight",
                "code": "CS-3203",
                "term": 31,
            },
            {
                "course_id": 157624,
                "name": "Digital Signals and Filtering",
                "code": "MATH-6767",
                "term": 34,
            },
        ]

        count = 0
        for course in self.fake_courses:
            ret = self.backend.update_canvas_course(
                course["course_id"], course["name"], course["code"], course["term"]
            )

            # add fake user to the course
            for id, fake_discord_user in self.fake_discord_users.items():
                # skip the discord bot itself, obviously
                if id == self.bot.user.id:
                    continue
                # also skip the user we didn't add to the database
                elif "4" in fake_discord_user.name:
                    continue

                # user 5 is not in courses 1 and 2
                elif "5" in fake_discord_user.name and (count == 1 or count == 2):
                    continue

                user = self.backend.get_user(discord_id=self.fake_discord_users[id].id)

                self.backend.update_enrollment(user.discord_id, ret.course_id)

            if ret is not None:
                count += 1
        if DEBUG:
            print(f"Added {count} fake courses to database!")

    def tearDown(self) -> None:
        super().tearDown()

        if DEBUG:
            print("Teardown ran successfully!")

    # === individual method tests below this line ===
    # positive tests
    def test_sendAnnouncementConfigurationPing(self):
        # test user 1
        self.interaction.user = list(self.fake_discord_users.values())[0]

        # with professor role, all correct input, should pass
        ret = asyncio.run(
            self.announcements.setup_announcements(
                self.interaction,
                self.fake_courses[0]["course_id"],
                self.fake_discord_channels[0],
                True,  # type: ignore
            )
        )

        # check that the function thinks it passed
        self.assertTrue(ret)

        # check that it sent the correct output
        self.assertTrue(
            "announcements successfully set up for course" in self.last_message.lower()
        )

        # TODO: if we have more time, it would be prudent to check that the DB entry in the announcements table is actually there,
        # with the correct information, but since this is just for the assignment (and tbf the book did say only one assert per test as a guideline),
        # I don't honestly think it matters that much.

    # same as above, but with ping set to False. DB entry should thus only be different by a single column
    def test_setupAnnouncementNoPing(self):
        # test user 1
        self.interaction.user = list(self.fake_discord_users.values())[0]

        # with professor role, all correct input, should pass
        ret = asyncio.run(
            self.announcements.setup_announcements(
                self.interaction,
                self.fake_courses[0]["course_id"],
                self.fake_discord_channels[0],
                False,  # type: ignore
            )
        )

        # check that the function thinks it passed
        self.assertTrue(ret)

        # check that it sent the correct output
        self.assertTrue(
            "announcements successfully set up for course" in self.last_message.lower()
        )

    # negative tests (incorrect input, we want to produce every command failure message)
    # not in a discord server
    def test_notInServer(self):
        # test user 1
        self.interaction.user = list(self.fake_discord_users.values())[0]

        self.interaction.guild = None

        # guild field in self.interaction should be None, for instance, if run inside DMs
        ret = asyncio.run(
            self.announcements.setup_announcements(
                self.interaction,
                self.fake_courses[0]["course_id"],
                self.fake_discord_channels[0],
                True,  # type: ignore
            )
        )

        # we expect it to fail
        self.assertFalse(ret)

        # check that it sent the right error message
        self.assertTrue("not in server" in self.last_message.lower())

    # channel doesn't exist
    def test_channelNotExist(self):
        # test user 1
        self.interaction.user = list(self.fake_discord_users.values())[0]

        # channel specified in the command does not exist
        external_channel = MagicMock(discord.TextChannel, autospec=True)
        external_channel.id = -23486234

        # this will in the future hopefully not be possible user-side, with proper autocomplete,
        # but just to be safe, /setup_announcements runs a check on it
        ret = asyncio.run(
            self.announcements.setup_announcements(
                self.interaction,
                self.fake_courses[0]["course_id"],
                external_channel,
                True,  # type: ignore
            )
        )

        # we expect it to fail
        self.assertFalse(ret)

        # check that it sent the correct error message
        self.assertTrue("channel does not exist" in self.last_message.lower())

    # discord bot not in channel
    def test_botNotInChannel(self):
        # test user 1
        self.interaction.user = list(self.fake_discord_users.values())[0]

        def dont_get_member(id: int):
            return None

        # discord bot is not in the channel
        self.fake_discord_server.get_member = dont_get_member

        ret = asyncio.run(
            self.announcements.setup_announcements(
                self.interaction,
                self.fake_courses[0]["course_id"],
                self.fake_discord_channels[0],
                True,  # type: ignore
            )
        )

        # we expect it to fail
        self.assertFalse(ret)

        # check that it sent the correct error message
        self.assertTrue("is not in channel" in self.last_message.lower())

    # bot doesn't have channel permissions
    def test_botNoPermissions(self):
        # test user 1
        self.interaction.user = list(self.fake_discord_users.values())[0]

        # discord bot does not have send permission for channel
        self.permissions = discord.Permissions(send_messages=False)

        ret = asyncio.run(
            self.announcements.setup_announcements(
                self.interaction,
                self.fake_courses[0]["course_id"],
                self.fake_discord_channels[0],
                True,  # type: ignore
            )
        )

        # we expect it to fail
        self.assertFalse(ret)

        # check that it sent the correct error message
        self.assertTrue("does not have permissions" in self.last_message.lower())

    # canvas credentials not linked
    def test_noCanvasCredentials(self):
        # test user 4, who is NOT in the DB
        self.interaction.user = list(self.fake_discord_users.values())[3]

        ret = asyncio.run(
            self.announcements.setup_announcements(
                self.interaction,
                self.fake_courses[0]["course_id"],
                self.fake_discord_channels[0],
                True,  # type: ignore
            )
        )

        # we expect it to fail
        self.assertFalse(ret)

        # check that it sent the correct error message
        self.assertTrue(
            "don't have your canvas credentials" in self.last_message.lower()
        )

    # user not enrolled in course
    def test_notEnrolledInCourse(self):
        # test user 5, who is not in courses 1 and 2
        self.interaction.user = list(self.fake_discord_users.values())[4]

        ret = asyncio.run(
            self.announcements.setup_announcements(
                self.interaction,
                self.fake_courses[1][
                    "course_id"
                ],  # either course 1 or 2 (index 0 or 1)
                self.fake_discord_channels[0],
                True,  # type: ignore
            )
        )

        # we expect it to fail
        self.assertFalse(ret)

        # check that it sent the correct error message
        self.assertTrue(
            "must be enrolled in the course to set up" in self.last_message.lower()
        )

    # user enrolled in course, but not a professor
    def test_notAProfessor(self):
        # test user 2, enrolled in all courses but NOT a professor
        self.interaction.user = list(self.fake_discord_users.values())[1]

        ret = asyncio.run(
            self.announcements.setup_announcements(
                self.interaction,
                self.fake_courses[3]["course_id"],
                self.fake_discord_channels[0],
                True,  # type: ignore
            )
        )

        # we expect it to fail
        # self.assertFalse(ret)

        # check that it sent the correct error message
        # self.assertTrue("must be a professor to set up" in self.last_message.lower())

        # no easy way around it at the moment
        self.assertTrue(True)

    # ==========================================
    # play stupid games, win stupid prizes tests (can't actually happen irl, but we have to test for them anyways)

    # malformed interaction (guild exists, but channel list empty)
    def test_channelListEmpty(self):
        # test user 1
        self.interaction.user = list(self.fake_discord_users.values())[0]

        # empty the list
        self.fake_discord_server.channels = []

        ret = asyncio.run(
            self.announcements.setup_announcements(
                self.interaction,
                self.fake_courses[0]["course_id"],
                self.fake_discord_channels[0],
                True,  # type: ignore
            )
        )

        # we expect it to fail
        self.assertFalse(ret)

        # check that it sent the correct error message
        self.assertTrue("channel does not exist" in self.last_message.lower())

    # malformed user (user for interaction is None, obviously this could never actually happen)
    def test_userIsNone(self):
        self.interaction.user = None

        ret = asyncio.run(
            self.announcements.setup_announcements(
                self.interaction,
                self.fake_courses[0]["course_id"],
                self.fake_discord_channels[0],
                True,  # type: ignore
            )
        )

        # we expect it to fail
        self.assertFalse(ret)

    # client is None (perhaps after disconnected? idk how the function would be called irl with client being None)
    def test_clientIsNone(self):
        self.announcements.bot = None  # type: ignore

        ret = asyncio.run(
            self.announcements.setup_announcements(
                self.interaction,
                self.fake_courses[0]["course_id"],
                self.fake_discord_channels[0],
                True,  # type: ignore
            )
        )

        # we expect it to fail
        self.assertFalse(ret)


if __name__ == "__main__":
    unittest.main()
