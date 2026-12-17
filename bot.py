import logging
import os
import time
import discord
from discord import app_commands

VERSION = "0.1.0"
COLOR = 0x243B70

def guild_id(value):
    if not value or not value.isascii() or not value.isdecimal() or not 0 < int(value) < 2**64:
        raise ValueError("DISCORD_GUILD_ID must be a valid snowflake")
    return int(value)

def build_client(target):
    guild = discord.Object(id=target)
    started = time.monotonic()
    intents = discord.Intents.none()
    intents.guilds = True
    intents.voice_states = True

    class Apollo(discord.Client):
        async def setup_hook(self):
            await tree.sync(guild=guild)

        async def on_ready(self):
            logging.info("Apollo ready: %s", self.user)

    client = Apollo(intents=intents, allowed_mentions=discord.AllowedMentions.none(),
                    activity=discord.Game("Apollo | Music coming soon"))
    tree = app_commands.CommandTree(client)

    @tree.command(name="ping", description="Check Apollo latency", guild=guild)
    async def ping(interaction: discord.Interaction):
        await interaction.response.send_message(f"Pong! {client.latency * 1000:.0f} ms", ephemeral=True)

    @tree.command(name="version", description="Show Apollo version", guild=guild)
    async def version(interaction: discord.Interaction):
        await interaction.response.send_message(f"Apollo {VERSION}", ephemeral=True)

    @tree.command(name="health", description="Check Apollo health", guild=guild)
    async def health(interaction: discord.Interaction):
        embed = discord.Embed(title="APOLLO | Health", color=COLOR)
        embed.add_field(name="Gateway", value="Ready" if client.is_ready() else "Connecting")
        embed.add_field(name="Uptime", value=f"{int(time.monotonic()-started)} seconds")
        embed.add_field(name="Audio engine", value="Not configured (Phase 1)", inline=False)
        embed.set_footer(text=f"Asgard Apollo • {VERSION}")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    return client, tree

def main():
    token = os.environ.get("DISCORD_TOKEN", "").strip()
    if not token:
        raise SystemExit("DISCORD_TOKEN is required")
    client, _ = build_client(guild_id(os.environ.get("DISCORD_GUILD_ID")))
    client.run(token)

if __name__ == "__main__":
    main()
