import unittest
from types import SimpleNamespace
from unittest.mock import patch

from bot import clear_playlist, cycle_repeat, prepare_next_track, queue_summary, shuffle_remaining


class QueueControlTests(unittest.TestCase):
    def setUp(self):
        self.a, self.b, self.c = [SimpleNamespace(title=name) for name in ("Alpha", "Beta", "Gamma")]
        self.player = SimpleNamespace(
            current=self.a, _apollo_playlist_remaining=[self.b, self.c],
            _apollo_playlist_original=[self.a, self.b, self.c],
            _apollo_repeat_mode="off",
        )

    def test_shuffle_leaves_current_and_original_unchanged(self):
        with patch("bot.random.shuffle", side_effect=lambda tracks: tracks.reverse()):
            self.assertIn("2 upcoming", shuffle_remaining(self.player))
        self.assertEqual(self.player._apollo_playlist_remaining, [self.c, self.b])
        self.assertIs(self.player.current, self.a)
        self.assertEqual(self.player._apollo_playlist_original, [self.a, self.b, self.c])

    def test_shuffle_with_one_remaining_is_noop(self):
        self.player._apollo_playlist_remaining = [self.b]
        self.assertIn("Not enough", shuffle_remaining(self.player))
        self.assertEqual(self.player._apollo_playlist_remaining, [self.b])

    def test_repeat_cycles(self):
        for mode in ("track", "playlist", "off"):
            cycle_repeat(self.player)
            self.assertEqual(self.player._apollo_repeat_mode, mode)

    def test_single_song_repeat_has_two_states(self):
        self.player._apollo_playlist_original = []
        cycle_repeat(self.player)
        self.assertEqual(self.player._apollo_repeat_mode, "track")
        cycle_repeat(self.player)
        self.assertEqual(self.player._apollo_repeat_mode, "off")

    def test_repeat_track_only_on_finish(self):
        self.player._apollo_repeat_mode = "track"
        prepare_next_track(self.player, self.a, "stopped")
        self.assertEqual(self.player._apollo_playlist_remaining, [self.b, self.c])
        prepare_next_track(self.player, self.a, "finished")
        self.assertEqual(self.player._apollo_playlist_remaining, [self.a, self.b, self.c])

    def test_playlist_repeat_refills_only_at_end(self):
        self.player._apollo_repeat_mode = "playlist"
        prepare_next_track(self.player, self.a, "finished")
        self.assertEqual(self.player._apollo_playlist_remaining, [self.b, self.c])
        self.player._apollo_playlist_remaining = []
        prepare_next_track(self.player, self.c, "finished")
        self.assertEqual(self.player._apollo_playlist_remaining, [self.a, self.b, self.c])
        self.assertIsNot(self.player._apollo_playlist_remaining, self.player._apollo_playlist_original)

    def test_failure_never_refills_queue(self):
        self.player._apollo_repeat_mode = "playlist"
        self.player._apollo_playlist_remaining = []
        prepare_next_track(self.player, self.c, "loadfailed")
        self.assertEqual(self.player._apollo_playlist_remaining, [])

    def test_queue_preview_and_limit(self):
        self.player._apollo_playlist_remaining = [self.b] * 13
        self.assertIn("Upcoming: 13", queue_summary(self.player))
        self.assertIn("… and 3 more", queue_summary(self.player))
        self.assertIn("Now playing: Alpha", queue_summary(self.player))

    def test_clear_playlist_disables_repeat_and_pending_tracks(self):
        self.player._apollo_repeat_mode = "playlist"
        clear_playlist(self.player)
        self.assertEqual(self.player._apollo_playlist_remaining, [])
        self.assertEqual(self.player._apollo_playlist_original, [])
        self.assertEqual(self.player._apollo_repeat_mode, "off")
        self.assertIsNone(self.player._apollo_attempted_encoded)
