import unittest
from unittest.mock import AsyncMock, patch

import wavelink
from bot import resolve_play_request, spotify_url_kind


class FakePlaylist:
    def __init__(self, name, tracks):
        self.name = name
        self.tracks = tracks

    def __bool__(self):
        return bool(self.tracks)


class PlaylistTests(unittest.IsolatedAsyncioTestCase):
    async def test_empty_playlist_preserves_name(self):
        with patch("bot.wavelink.Playlist", FakePlaylist), patch.object(
            wavelink.Playable, "search", AsyncMock(return_value=FakePlaylist("Empty", []))
        ):
            self.assertEqual(await resolve_play_request("https://open.spotify.com/playlist/example"), ("Empty", [], 0))

    async def test_nonempty_playlist_preserves_order(self):
        tracks = [object(), object()]
        with patch("bot.wavelink.Playlist", FakePlaylist), patch.object(
            wavelink.Playable, "search", AsyncMock(return_value=FakePlaylist("Album", tracks))
        ):
            self.assertEqual(await resolve_play_request("album"), ("Album", tracks, 0))

    async def test_single_search_candidates_preserved(self):
        tracks = [object(), object()]
        with patch.object(wavelink.Playable, "search", AsyncMock(return_value=tracks)):
            self.assertEqual(await resolve_play_request("song"), (None, tracks, 0))

    async def test_manual_playlist_skips_missing_and_preserves_order(self):
        t1, t2 = object(), object()
        urls = [f"https://open.spotify.com/track/{i}" for i in range(3)]
        search = AsyncMock(side_effect=[[t1], [], [t2]])
        with patch.object(wavelink.Playable, "search", search):
            self.assertEqual(await resolve_play_request("\n".join(urls)), ("Manual Spotify playlist", [t1, t2], 1))
        self.assertEqual([call.args[0] for call in search.await_args_list], urls)

    async def test_manual_playlist_rejects_non_track_links(self):
        with patch.object(wavelink.Playable, "search", AsyncMock()) as search:
            with self.assertRaises(ValueError):
                await resolve_play_request("https://open.spotify.com/track/a\nhttps://open.spotify.com/playlist/b")
            search.assert_not_awaited()

    def test_spotify_url_kind(self):
        self.assertEqual(spotify_url_kind("https://open.spotify.com/playlist/abc?si=xyz"), ("playlist", "abc"))
        self.assertEqual(spotify_url_kind("https://example.com/playlist/abc"), (None, None))
