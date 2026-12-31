import copy
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

import wavelink
from bot import (
    ATTEMPT_KEY, build_client, mark_attempt, matches_attempt, observe_player,
    start_candidate_queue, start_next_playlist_track,
)


def payload(encoding="position-zero", identifier="synthetic", extras=None, position=0):
    return {
        "encoded": encoding,
        "info": {"identifier": identifier, "isSeekable": True, "author": "test",
                 "length": 120000, "isStream": False, "position": position,
                 "title": "Synthetic fixture", "sourceName": "test"},
        "pluginInfo": {}, "userData": extras or {},
    }


def echo(track, position=0, **kwargs):
    return wavelink.Playable(payload(
        encoding="position-" + str(position), identifier=kwargs.get("identifier", track.identifier),
        extras=kwargs.get("extras", dict(track.extras)), position=position,
    ))


def remote(track, position, connected=True, paused=False):
    # Real Wavelink deserialization of Lavalink REST payload.
    raw = copy.deepcopy(track.raw_data)
    raw["userData"] = dict(track.extras)
    return wavelink.PlayerResponsePayload({
        "guildId": "123", "track": raw, "volume": 100, "paused": paused,
        "state": {"time": position, "position": position, "connected": connected, "ping": 10},
        "voice": {}, "filters": {},
    })


class FakePlayer(NS):
    pass


def player():
    track = wavelink.Playable(payload(extras={"existing": "retained"}))
    return FakePlayer(paused=False, current=track, _previous=track, _original=track, _apollo_playlist_original=[track],
                      _apollo_playlist_remaining=[], _apollo_repeat_mode="off",
                      _apollo_status_message=None, play=AsyncMock()), track


class AttemptIdentityTests(unittest.IsolatedAsyncioTestCase):
    def test_progress_changes_encoded_bytes_not_identity(self):
        p, original = player()
        outbound = mark_attempt(p, original)
        self.assertEqual(dict(original.extras), {"existing": "retained"})
        self.assertEqual(dict(outbound.extras)["existing"], "retained")
        for n in range(5):
            t = echo(outbound, position=n*10000)
            self.assertTrue(matches_attempt(p, t))
            self.assertIsNone(observe_player(p, remote(t, n*10000), n*10))
        self.assertNotEqual(echo(outbound, 20).encoded, original.encoded)

    def test_missing_token_stale_token_and_wrong_identity_hold(self):
        for kind in ("missing", "stale", "wrong"):
            p, original = player()
            first = mark_attempt(p, original)
            latest = mark_attempt(p, original)
            t = (echo(latest, 10, extras={}) if kind == "missing" else
                 echo(first, 10) if kind == "stale" else
                 echo(latest, 10, identifier="different"))
            self.assertFalse(matches_attempt(p, t))
            self.assertIsNone(observe_player(p, remote(t, 100), 0))
            self.assertEqual(observe_player(p, remote(t, 200), 30), "mismatch")

    def test_voice_failure_with_current_token_still_diagnosed(self):
        p, original = player()
        t = echo(mark_attempt(p, original), 10)
        self.assertIsNone(observe_player(p, remote(t, 10, connected=False), 0))
        self.assertEqual(observe_player(p, remote(t, 10, connected=False), 30), "voice")

    async def test_play_paths_send_new_token_without_mutating_queue(self):
        p, original = player()
        self.assertTrue(await start_candidate_queue(p, [original], None, "test"))
        sent = p.play.await_args.args[0]
        self.assertTrue(matches_attempt(p, sent))
        p._apollo_playlist_remaining = [original]
        self.assertTrue(await start_next_playlist_track(p))
        second = p.play.await_args.args[0]
        self.assertNotEqual(dict(sent.extras)[ATTEMPT_KEY], dict(second.extras)[ATTEMPT_KEY])
        self.assertFalse(matches_attempt(p, sent))
        self.assertTrue(matches_attempt(p, second))
        self.assertNotIn(ATTEMPT_KEY, dict(original.extras))

    async def test_actual_wavelink_play_serializes_attempt_token(self):
        p, original = player()
        outbound = mark_attempt(p, original)
        wire = AsyncMock()
        mock_player = NS(guild=NS(id=123), _volume=100, _current=None, _original=None,
                         _previous=None, _paused=False, _filters=lambda: {}, queue=wavelink.Queue(),
                         node=NS(_update_player=wire))
        await wavelink.Player.play(mock_player, outbound)
        self.assertEqual(wire.await_args.kwargs["data"]["track"]["userData"],
                         dict(outbound.extras))
        self.assertEqual(wire.await_args.kwargs["data"]["track"]["encoded"], original.encoded)

    async def test_actual_track_end_callback_ignores_stale_same_track_and_advances_once(self):
        c, _ = build_client(123)
        p, original = player()
        first = mark_attempt(p, original)
        current = mark_attempt(p, original)
        p._apollo_repeat_mode = "track"
        with patch("bot.ApolloPlayer", FakePlayer):
            await c.on_wavelink_track_end(wavelink.TrackEndEventPayload(
                player=p, track=echo(first, 120000), reason="finished"))
            p.play.assert_not_awaited()
            await c.on_wavelink_track_end(wavelink.TrackEndEventPayload(
                player=p, track=echo(current, 120000), reason="finished"))
            p.play.assert_awaited_once()
            sent = p.play.await_args.args[0]
            self.assertEqual(sent.encoded, original.encoded)
            self.assertNotEqual(dict(sent.extras)[ATTEMPT_KEY], dict(current.extras)[ATTEMPT_KEY])
            await c.on_wavelink_track_end(wavelink.TrackEndEventPayload(
                player=p, track=echo(current, 120000), reason="finished"))
            self.assertEqual(p.play.await_count, 1)

    async def test_actual_load_failure_callback_retains_queue(self):
        c, _ = build_client(123)
        p, original = player()
        p._apollo_playlist_remaining = [original]
        current = mark_attempt(p, original)
        with patch("bot.ApolloPlayer", FakePlayer):
            await c.on_wavelink_track_end(wavelink.TrackEndEventPayload(
                player=p, track=echo(current, 10), reason="loadFailed"))
        self.assertIs(p._apollo_held_track, original)
        self.assertEqual(p._apollo_playlist_remaining, [original])
        p.play.assert_not_awaited()
