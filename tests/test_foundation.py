import unittest
from bot import build_client, guild_id

class FoundationTests(unittest.TestCase):
    def test_guild_id(self):
        self.assertEqual(guild_id("123456789"), 123456789)
        for value in (None, "", "0", "-1", "abc", str(2**64)):
            with self.assertRaises(ValueError):
                guild_id(value)

    def test_commands_and_intents(self):
        import discord
        client, tree = build_client(123456789)
        self.assertEqual(
            {c.name for c in tree.get_commands(guild=discord.Object(id=123456789))},
            {"ping", "health", "version", "play", "skip", "pause", "resume", "stop", "music-panel"},
        )
        self.assertFalse(client.intents.message_content)
        self.assertFalse(client.intents.members)
        self.assertTrue(client.intents.voice_states)
