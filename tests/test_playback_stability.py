import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from bot import ATTEMPT_KEY, clear_playlist, hold_playlist, mark_attempt, observe_player


def player():
    first = NS(encoded="first", title="First")
    upcoming = NS(encoded="second", title="Second")
    result = NS(_apollo_playlist_original=[first, upcoming],
                _apollo_playlist_remaining=[upcoming],
                _apollo_repeat_mode="playlist", paused=False,
                _apollo_status_message=None)
    mark_attempt(result, first)
    return result


def remote(player, position=100, connected=True, paused=False, encoded="first", is_stream=False):
    return NS(track=NS(encoded=encoded, is_stream=is_stream, extras={ATTEMPT_KEY: player._apollo_attempt}), paused=paused,
              state=NS(position=position, connected=connected))


class StabilityTests(unittest.IsolatedAsyncioTestCase):
    async def test_hold_retains_interrupted_and_upcoming(self):
        p = player()
        track = p._apollo_attempt_track
        self.assertTrue(await hold_playlist(p, "source failed"))
        self.assertIs(p._apollo_held_track, track)
        self.assertEqual(len(p._apollo_playlist_remaining), 1)
        self.assertEqual(p._apollo_repeat_mode, "playlist")
        self.assertIsNone(p._apollo_attempted_encoded)
        self.assertFalse(await hold_playlist(p, "duplicate event"))

    async def test_hold_displays_controls(self):
        p = player()
        p._apollo_status_message = NS(edit=AsyncMock())
        with patch("bot.MusicControls", return_value="controls"):
            await hold_playlist(p, "source failed")
        kwargs = p._apollo_status_message.edit.await_args.kwargs
        self.assertEqual(kwargs["view"], "controls")
        self.assertIn("1 upcoming", kwargs["content"])

    async def test_stop_clears_held_queue(self):
        p = player()
        await hold_playlist(p, "source failed")
        clear_playlist(p)
        self.assertIsNone(p._apollo_held_track)
        self.assertEqual(p._apollo_playlist_remaining, [])

    def test_missing_requires_sustained_observations(self):
        p = player()
        self.assertIsNone(observe_player(p, None, 0))
        self.assertIsNone(observe_player(p, None, 20))
        self.assertEqual(observe_player(p, None, 30), "missing")
        self.assertIsNone(observe_player(p, None, 40))

    def test_progress_resets_watchdog(self):
        p = player()
        self.assertIsNone(observe_player(p, remote(p, 100), 0))
        self.assertIsNone(observe_player(p, remote(p, 200), 30))
        self.assertEqual(observe_player(p, remote(p, 200), 60), "position")

    def test_pause_and_stream_not_stall(self):
        p = player()
        self.assertIsNone(observe_player(p, remote(p, paused=True), 0))
        self.assertIsNone(observe_player(p, remote(p, paused=True), 60))
        self.assertIsNone(observe_player(p, remote(p, is_stream=True), 0))
        self.assertIsNone(observe_player(p, remote(p, is_stream=True), 60))

    def test_new_attempt_resets_even_same_encoding(self):
        p = player()
        observe_player(p, None, 0)
        mark_attempt(p, p._apollo_attempt_track)
        self.assertIsNone(observe_player(p, None, 60))

    def test_disconnected_voice_diagnosis(self):
        p = player()
        observe_player(p, remote(p, connected=False), 0)
        self.assertEqual(observe_player(p, remote(p, connected=False), 30), "voice")
