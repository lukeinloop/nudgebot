import asyncio
import unittest
from unittest.mock import AsyncMock, MagicMock

import discord
from discord import app_commands

from bot.bot import build_help_text, client, help_command


def fake_command(name, description, admin=False):
    command = MagicMock(spec=app_commands.Command)
    command.name = name
    command.description = description
    command.default_permissions = (
        discord.Permissions(manage_guild=True) if admin else None
    )
    return command


class TestHelpCommand(unittest.TestCase):
    def setUp(self):
        self.commands = client.tree.get_commands()
        self.text = build_help_text(self.commands)

    def test_lists_every_command(self):
        for command in self.commands:
            self.assertIn(f"`/{command.name}`", self.text)

    def test_includes_help_itself(self):
        self.assertIn("`/help`", self.text)

    def test_shows_descriptions(self):
        for command in self.commands:
            self.assertIn(command.description, self.text)

    def test_alphabetical_order(self):
        text = build_help_text(
            [
                fake_command("priority_list", "Rank assignments."),
                fake_command("assignments", "List assignments."),
                fake_command("link", "Link Canvas."),
            ]
        )
        names = [
            line.split("`")[1] for line in text.splitlines() if line.startswith("`/")
        ]
        self.assertEqual(names, ["/assignments", "/link", "/priority_list"])

    def test_admin_commands_are_marked(self):
        text = build_help_text(
            [
                fake_command("poll", "Start a poll.", admin=True),
                fake_command("assignments", "List assignments."),
            ]
        )
        lines = text.splitlines()
        self.assertIn("admins only", next(l for l in lines if l.startswith("`/poll`")))
        self.assertNotIn(
            "admins only", next(l for l in lines if l.startswith("`/assignments`"))
        )

    def test_context_menus_are_skipped(self):
        menu = MagicMock(spec=app_commands.ContextMenu)
        menu.name = "Report message"
        text = build_help_text([menu, fake_command("help", "List commands.")])
        self.assertNotIn("Report message", text)

    def test_ends_with_link_tip(self):
        self.assertTrue(self.text.endswith("connect your Canvas account."))

    def test_fits_in_one_discord_message(self):
        self.assertLessEqual(len(self.text), 2000)

    def test_reply_is_private(self):
        interaction = MagicMock()
        interaction.response.send_message = AsyncMock()

        asyncio.run(help_command.callback(interaction))

        args, kwargs = interaction.response.send_message.call_args
        self.assertEqual(args[0], self.text)
        self.assertTrue(kwargs["ephemeral"])


if __name__ == "__main__":
    unittest.main()
