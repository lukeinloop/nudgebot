"""
NudgeBot: Canvas Integration / Discord Bot

Originally written for the CS-3203 Software Engineering class at the University of Oklahoma in Fall 2026.

Copyright 2026 Group K: Luke Sewell, Janes Le, Daniel Brown. Not open source. All rights reserved.
"""

"""
Unit tests for the /poll data model (ParticipationPoll) and its input checks.
"""

import unittest
from datetime import datetime, timedelta, timezone

from bot.professor_tools import (
    MAX_QUESTION_LENGTH,
    ParticipationPoll,
    format_mentions,
    validate_canvas_id,
)

START = datetime(2026, 10, 30, 12, 0, tzinfo=timezone.utc)


def make_poll(minutes=10, points=2):
    return ParticipationPoll.create(
        "Pick one", minutes, points, "123", "456", creator_id=42, now=START
    )


class TestPollCreate(unittest.TestCase):
    def test_closes_after_minutes(self):
        poll = make_poll(minutes=10)
        self.assertEqual(poll.closes_at, START + timedelta(minutes=10))

    def test_fields_are_cleaned_up(self):
        poll = ParticipationPoll.create(
            "  Pick one  ", 5, 2, " 123 ", 456, creator_id=7, now=START
        )
        self.assertEqual(poll.question, "Pick one")
        self.assertEqual(poll.course_id, "123")
        self.assertEqual(poll.assignment_id, "456")
        self.assertEqual(poll.creator_id, 7)
        self.assertEqual(poll.responders, [])

    def test_points_rounded_to_two_decimals(self):
        poll = ParticipationPoll.create("q", 5, 1.23456, "1", "2", now=START)
        self.assertEqual(poll.points, 1.23)

    def test_bad_inputs_rejected(self):
        bad_inputs = [
            ("  ", 5, 1, "1", "2"),  # empty question
            ("x" * (MAX_QUESTION_LENGTH + 1), 5, 1, "1", "2"),  # question too long
            ("q", 0, 1, "1", "2"),  # zero minutes
            ("q", 500, 1, "1", "2"),  # too long
            ("q", True, 1, "1", "2"),  # bool is not a number of minutes
            ("q", 5, 0, "1", "2"),  # zero points
            ("q", 5, -1, "1", "2"),  # negative points
            ("q", 5, 5000, "1", "2"),  # too many points
            ("q", 5, "two", "1", "2"),  # points not a number
            ("q", 5, 1, "", "2"),  # missing course
            ("q", 5, 1, "1", " "),  # missing assignment
        ]
        for args in bad_inputs:
            with self.subTest(args=args):
                with self.assertRaises(ValueError):
                    ParticipationPoll.create(*args, now=START)

    def test_ids_that_could_change_the_canvas_url_rejected(self):
        # these would change which Canvas endpoint the bot calls
        for bad_id in ("../users/self", "123/../456", "123?x=1", "12 3", "-5", "0"):
            with self.subTest(bad_id=bad_id):
                with self.assertRaises(ValueError):
                    ParticipationPoll.create("q", 5, 1, bad_id, "2", now=START)
                with self.assertRaises(ValueError):
                    ParticipationPoll.create("q", 5, 1, "1", bad_id, now=START)


class TestValidateCanvasId(unittest.TestCase):
    def test_accepts_numbers(self):
        self.assertEqual(validate_canvas_id("00123", "id"), "123")
        self.assertEqual(validate_canvas_id(456, "id"), "456")

    def test_rejects_non_numbers(self):
        for bad in (None, True, 1.5, "", "abc", "١٢٣", "1e5", [1]):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    validate_canvas_id(bad, "id")


class TestPollTiming(unittest.TestCase):
    def test_closes_exactly_at_deadline(self):
        poll = make_poll(minutes=10)
        self.assertFalse(poll.is_closed(START + timedelta(minutes=9, seconds=59)))
        self.assertTrue(poll.is_closed(START + timedelta(minutes=10)))

    def test_seconds_left(self):
        poll = make_poll(minutes=1)
        self.assertEqual(poll.seconds_left(START), 60)
        self.assertEqual(poll.seconds_left(START + timedelta(hours=1)), 0)


class TestPollResponses(unittest.TestCase):
    def test_each_user_counted_once(self):
        poll = make_poll()
        self.assertEqual(poll.add_response(1, START), "recorded")
        self.assertEqual(poll.add_response(1, START), "duplicate")
        self.assertEqual(poll.add_response(2, START), "recorded")
        self.assertEqual(poll.responders, [1, 2])

    def test_late_response_ignored(self):
        poll = make_poll(minutes=1)
        self.assertEqual(poll.add_response(1, START + timedelta(minutes=2)), "closed")
        self.assertEqual(poll.responders, [])

    def test_to_dict(self):
        poll = make_poll(minutes=1, points=3)
        poll.add_response(7, START)
        self.assertEqual(
            poll.to_dict(START), {"closed": False, "points": 3, "responders": [7]}
        )
        self.assertTrue(poll.to_dict(START + timedelta(minutes=5))["closed"])


class TestFormatMentions(unittest.TestCase):
    def test_short_list(self):
        self.assertEqual(format_mentions([1, 2]), "<@1>, <@2>")

    def test_long_list_is_cut_off(self):
        text = format_mentions(list(range(100)), limit=3)
        self.assertEqual(text, "<@0>, <@1>, <@2> and 97 more")


if __name__ == "__main__":
    unittest.main()
