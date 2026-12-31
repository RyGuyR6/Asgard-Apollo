import asyncio
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch
import discord
import wavelink
from bot import (build_client, mark_attempt, observe_player, queue_summary,
                 skip_current_track, create_playback_status, explicit_source_exception)
from test_attempt_identity import player, payload, echo, remote, FakePlayer


def fixture(count=5):
    p, a = player()
    tracks = [a] + [wavelink.Playable(payload(identifier=str(i))) for i in range(count - 1)]
    p._apollo_playlist_original = tracks.copy()
    p._apollo_playlist_remaining = tracks[1:]
    p.connected = True
    p.guild = NS(id=123)
    p.node = NS(status=wavelink.NodeStatus.CONNECTED, session_id='fixture',
                _websocket=NS(is_connected=lambda: True), fetch_player_info=AsyncMock(return_value=NS(state=NS(connected=True))))
    return p, tracks, mark_attempt(p, a)


def exception(p, track, message='The audio source is unavailable'):
    return wavelink.TrackExceptionEventPayload(p, echo(track), {'message': message, 'cause': '', 'severity': 'common'})


def ended(p, track, reason='loadFailed'):
    return wavelink.TrackEndEventPayload(p, echo(track), reason)


class RecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client, _ = build_client(123)
        self.mock = patch('bot.ApolloPlayer', FakePlayer)
        self.mock.start()
        self.addCleanup(self.mock.stop)

    async def test_duplicate_events_advance_once(self):
        p, tracks, current = fixture()
        await asyncio.gather(self.client.on_wavelink_track_exception(exception(p, current)),
                             self.client.on_wavelink_track_end(ended(p, current)))
        self.assertEqual(p.play.await_count, 1)
        self.assertIs(p._apollo_attempt_track, tracks[1])
        self.assertEqual(p._apollo_playlist_remaining, tracks[2:])
        self.assertEqual(len(p._apollo_source_failures), 1)
        self.assertIn('Source failures: 1', queue_summary(p))

    async def test_real_voice_failure_holds_queue(self):
        p, tracks, current = fixture()
        p.node.fetch_player_info.return_value = NS(state=NS(connected=False))
        await self.client.on_wavelink_track_end(ended(p, current))
        p.play.assert_not_awaited()
        self.assertEqual(p._apollo_playlist_remaining, tracks[1:])
        self.assertIs(p._apollo_held_track, tracks[0])

    async def test_three_failures_cap_and_manual_skip(self):
        p, tracks, current = fixture()
        for i in range(3):
            await self.client.on_wavelink_track_end(ended(p, current))
            if i < 2:
                current = p.play.await_args.args[0]
        self.assertEqual(p.play.await_count, 2)
        self.assertIs(p._apollo_held_track, tracks[2])
        self.assertEqual(p._apollo_playlist_remaining, tracks[3:])
        self.assertEqual(p._apollo_failure_streak, 3)
        await skip_current_track(p)
        self.assertIs(p._apollo_attempt_track, tracks[3])
        self.assertEqual(p._apollo_failure_streak, 3)

    async def test_same_source_not_retried_even_in_repeat_mode(self):
        p, tracks, current = fixture()
        p._apollo_playlist_remaining.insert(0, tracks[0])
        p._apollo_repeat_mode = 'playlist'
        await self.client.on_wavelink_track_end(ended(p, current))
        self.assertIs(p._apollo_attempt_track, tracks[1])
        self.assertEqual(p._apollo_playlist_remaining, tracks[2:])
        for i in range(1, 5):
            await self.client.on_wavelink_track_end(ended(p, p.play.await_args.args[0], 'finished'))
        self.assertIs(p._apollo_attempt_track, tracks[1])
        self.assertEqual(len(p._apollo_source_failures), 1)

    async def test_progress_resets_only_when_sustained(self):
        p, tracks, current = fixture()
        p._apollo_failure_streak = 2
        for i in range(3):
            observe_player(p, remote(current, i * 10000), i * 10)
        self.assertEqual(p._apollo_failure_streak, 2)
        observe_player(p, remote(current, 30000), 30)
        self.assertEqual(p._apollo_failure_streak, 0)

    async def test_skip_race_does_not_double_advance(self):
        p, tracks, current = fixture()
        gate = asyncio.Event()
        async def delayed(*args):
            await gate.wait()
            return NS(state=NS(connected=True))
        p.node.fetch_player_info.side_effect = delayed
        event = asyncio.create_task(self.client.on_wavelink_track_end(ended(p, current)))
        await asyncio.sleep(0)
        skip = asyncio.create_task(skip_current_track(p))
        await asyncio.sleep(0)
        gate.set()
        await event
        self.assertIn('already advanced', await skip)
        self.assertEqual(p.play.await_count, 1)

    async def test_ambiguous_exception_does_not_advance(self):
        p, tracks, current = fixture()
        self.assertFalse(explicit_source_exception({'message': 'voice session unavailable', 'cause': ''}))
        await self.client.on_wavelink_track_exception(exception(p,current,'voice session unavailable'))
        p.play.assert_not_awaited()
        self.assertEqual(p._apollo_playlist_remaining, tracks[1:])

    async def test_status_is_ordinary_message(self):
        ordinary = NS(edit=AsyncMock())
        interaction = NS(channel=NS(send=AsyncMock(return_value=ordinary)), followup=NS(send=AsyncMock()))
        self.assertIs(await create_playback_status(interaction, 'fixture'), ordinary)
        self.assertTrue(interaction.followup.send.await_args.kwargs['ephemeral'])

    async def test_no_webhook_retained_when_status_forbidden(self):
        error = discord.Forbidden(NS(status=403, reason='Forbidden'), 'no access')
        interaction = NS(channel=NS(send=AsyncMock(side_effect=error)), followup=NS(send=AsyncMock()))
        self.assertIsNone(await create_playback_status(interaction, 'fixture'))
        self.assertTrue(interaction.followup.send.await_args.kwargs['ephemeral'])
