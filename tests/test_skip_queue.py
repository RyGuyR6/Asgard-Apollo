import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch
from bot import skip_current_track

def make_player(held=False, remaining=True, mode="off"):
    current=NS(encoded="a", title="A")
    upcoming=NS(encoded="b", title="B")
    return NS(current=None if held else current,
              _apollo_attempt_track=None if held else current,
              _apollo_held_track=current if held else None,
              _apollo_playlist_remaining=[upcoming] if remaining else [],
              _apollo_playlist_original=[current, upcoming],
              _apollo_repeat_mode=mode,
              _apollo_status_message=None,
              skip=AsyncMock())

class SkipTests(unittest.IsolatedAsyncioTestCase):
    async def test_advances_without_stop_event(self):
        p=make_player()
        with patch("bot.start_next_playlist_track", AsyncMock(return_value=True)) as advance:
            msg=await skip_current_track(p)
            advance.assert_awaited_once_with(p)
        p.skip.assert_not_awaited()
        self.assertIn("next queued item", msg)

    async def test_held_track_can_be_skipped(self):
        p=make_player(held=True)
        async def advance(player):
            player._apollo_held_track=None
            return True
        with patch("bot.start_next_playlist_track", AsyncMock(side_effect=advance)) as fn:
            msg=await skip_current_track(p)
            fn.assert_awaited_once_with(p)
        self.assertIn("next queued item", msg)

    async def test_repeat_track_does_not_reinsert_skipped_item(self):
        p=make_player(mode="track")
        with patch("bot.start_next_playlist_track", AsyncMock(return_value=True)):
            await skip_current_track(p)
        self.assertEqual([t.encoded for t in p._apollo_playlist_remaining], ["b"])

    async def test_repeat_playlist_wraps(self):
        p=make_player(remaining=False, mode="playlist")
        with patch("bot.start_next_playlist_track", AsyncMock(return_value=True)) as advance:
            await skip_current_track(p)
            advance.assert_awaited_once_with(p)
        self.assertEqual([t.encoded for t in p._apollo_playlist_remaining], ["a","b"])

    async def test_end_of_queue_stops(self):
        p=make_player(remaining=False)
        msg=await skip_current_track(p)
        p.skip.assert_awaited_once_with(force=True)
        self.assertEqual(p._apollo_playlist_original, [])
        self.assertIn("empty", msg)

    async def test_next_failure_not_claimed_as_success(self):
        p=make_player()
        async def fail(player):
            player._apollo_held_track=player._apollo_playlist_remaining[0]
            return True
        with patch("bot.start_next_playlist_track", AsyncMock(side_effect=fail)):
            msg=await skip_current_track(p)
        self.assertIn("unavailable", msg)
        self.assertIsNotNone(p._apollo_held_track)

    async def test_simultaneous_click_ignored(self):
        p=make_player()
        p._apollo_skip_busy=True
        with patch("bot.start_next_playlist_track", AsyncMock()) as advance:
            self.assertIn("already", await skip_current_track(p))
            advance.assert_not_awaited()
