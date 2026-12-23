import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import wavelink
from bot import recover_lavalink_transport


class ReconnectTests(unittest.IsolatedAsyncioTestCase):
    def node(self, status, socket_open=False, missing=False):
        socket = None if missing else SimpleNamespace(
            is_connected=Mock(return_value=socket_open), connect=AsyncMock()
        )
        return SimpleNamespace(
            status=status, _websocket=socket, _connect=AsyncMock(),
            players={1: object()}, session_id="retained", close=AsyncMock()
        )

    async def test_stale_socket_reconnects_without_disconnecting_players(self):
        node = self.node(wavelink.NodeStatus.CONNECTED)
        before = node.players.copy()
        self.assertTrue(await recover_lavalink_transport(node))
        node._websocket.connect.assert_awaited_once()
        node.close.assert_not_awaited()
        self.assertEqual(node.players, before)
        self.assertEqual(node.session_id, "retained")

    async def test_connected_open_socket_untouched(self):
        node = self.node(wavelink.NodeStatus.CONNECTED, socket_open=True)
        self.assertFalse(await recover_lavalink_transport(node))
        node._websocket.connect.assert_not_awaited()
        node.close.assert_not_awaited()

    async def test_in_progress_connect_untouched(self):
        node = self.node(wavelink.NodeStatus.CONNECTING)
        self.assertFalse(await recover_lavalink_transport(node))
        node._websocket.connect.assert_not_awaited()
        node.close.assert_not_awaited()

    async def test_disconnected_node_uses_pool_reconnect(self):
        node = self.node(wavelink.NodeStatus.DISCONNECTED, missing=True)
        with patch.object(wavelink.Pool, "reconnect", AsyncMock()) as reconnect:
            self.assertTrue(await recover_lavalink_transport(node))
            reconnect.assert_awaited_once()
        node.close.assert_not_awaited()

    async def test_missing_transport_recreates_without_close(self):
        node = self.node(wavelink.NodeStatus.CONNECTED, missing=True)
        self.assertTrue(await recover_lavalink_transport(node))
        node._connect.assert_awaited_once_with(client=None)
        node.close.assert_not_awaited()
