import asyncio
import copy
import logging
import os
import random
import time
import uuid
from urllib.parse import urlsplit

import discord
import wavelink
from discord import app_commands

VERSION = "0.3.4"
COLOR = 0x243B70

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("asgard.apollo")


def guild_id(value):
    if not value or not value.isascii() or not value.isdecimal() or not 0 < int(value) < 2**64:
        raise ValueError("DISCORD_GUILD_ID must be a valid snowflake")
    return int(value)


def env_bool(name, default=False):
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def lavalink_uri():
    host = os.environ.get("LAVALINK_HOST", "").strip()
    if not host:
        raise SystemExit("LAVALINK_HOST is required")
    host = host.removeprefix("https://").removeprefix("http://").rstrip("/")
    port = os.getenv("LAVALINK_PORT", "443").strip()
    scheme = "https" if env_bool("LAVALINK_SECURE", True) else "http"
    return f"{scheme}://{host}:{port}"



def now_playing_embed(track, requester=None):
    embed = discord.Embed(
        title="🎶 THE LONGHOUSE | NOW PLAYING",
        description=f"**[{track.title}]({track.uri})**\n{getattr(track, 'author', 'Unknown artist')}",
        color=0x7C3AED,
    )
    artwork = getattr(track, "artwork", None) or getattr(track, "artwork_url", None)
    if artwork:
        embed.set_thumbnail(url=artwork)
    length = getattr(track, "length", None)
    if length:
        seconds = int(length // 1000)
        embed.add_field(name="Duration", value=f"{seconds // 60}:{seconds % 60:02d}", inline=True)
    if requester:
        embed.add_field(name="Requested by", value=requester.display_name, inline=True)
    embed.set_footer(text="ASGARD APOLLO • MUSIC OF THE REALMS")
    return embed


def music_panel_embed(avatar_url=None):
    embed = discord.Embed(
        title="🔱 THE LONGHOUSE | MUSIC CONTROLS",
        description="Join any voice room—including a temporary room—then press **Play** and enter a song, search, or Spotify playlist link.",
        color=0x7C3AED,
    )
    embed.add_field(
        name="🎧 Playback",
        value="Apollo joins the voice channel you're in. Use the buttons below to pause, resume, skip, shuffle, repeat, view the queue, or stop.",
        inline=False,
    )
    if avatar_url:
        embed.set_thumbnail(url=avatar_url)
    embed.set_footer(text="ASGARD APOLLO • MUSIC OF THE REALMS")
    return embed


async def start_candidate_queue(player, candidates, status_message, first_label):
    """Try each candidate until Lavalink accepts one or the queue is exhausted."""
    queue = list(candidates)
    first = True
    while queue:
        track = queue.pop(0)
        attempt_track = mark_attempt(player, track)
        player._apollo_fallback_tracks = queue
        if status_message is not None:
            label = first_label if first else "⚠️ That upload failed. Trying"
            try:
                await status_message.edit(
                    content=f"{label} **{track.title}**…",
                    embed=None,
                    view=None,
                )
            except discord.HTTPException:
                log.exception("Could not update candidate playback status")
        first = False
        try:
            await player.play(attempt_track)
            return True
        except Exception:
            # Lavalink can reject the REST play request before emitting a
            # track-exception event. Keep trying the remaining search results.
            log.exception("Lavalink immediately rejected candidate: title=%s", track.title)
    return False


async def start_soundcloud_fallback(player):
    if not getattr(player, "_apollo_can_try_soundcloud", False):
        return False
    if getattr(player, "_apollo_soundcloud_tried", False):
        return False

    player._apollo_soundcloud_tried = True
    query = getattr(player, "_apollo_search_query", "")
    try:
        tracks = await wavelink.Playable.search(
            query,
            source=wavelink.TrackSource.SoundCloud,
        )
    except Exception:
        log.exception("SoundCloud fallback search failed")
        return False

    if not tracks:
        return False

    log.info("Trying SoundCloud fallback: title=%s", tracks[0].title)
    return await start_candidate_queue(
        player,
        list(tracks[:6]),
        getattr(player, "_apollo_status_message", None),
        "⚠️ YouTube results were unavailable. Trying SoundCloud:",
    )


async def finish_failed_playback(player):
    message = getattr(player, "_apollo_status_message", None)
    if message is None:
        return
    if getattr(player, "_apollo_soundcloud_tried", False):
        content = "❌ YouTube and SoundCloud couldn't play a match. Try another search or link."
    else:
        content = "❌ Apollo couldn't play the available matches. Try another link or check the Lavalink source setup."
    try:
        await message.edit(content=content, embed=None, view=None)
    except discord.HTTPException:
        log.exception("Could not update final playback failure status")


class PlayModal(discord.ui.Modal, title="Play music in the Longhouse"):
    query = discord.ui.TextInput(
        label="Song, playlist, or Spotify track links",
        placeholder="Search or paste links (one track per line for a manual playlist)",
        style=discord.TextStyle.paragraph,
        max_length=4000,
    )

    async def on_submit(self, interaction: discord.Interaction):
        await play_query(interaction, str(self.query))


def shuffle_remaining(player):
    """Shuffle only pending playlist tracks, never the current track."""
    remaining = getattr(player, "_apollo_playlist_remaining", [])
    if len(remaining) < 2:
        return "Not enough upcoming songs to shuffle."
    random.shuffle(remaining)
    return f"🔀 Shuffled {len(remaining)} upcoming songs. The current song continues."


def cycle_repeat(player):
    """Cycle repeat modes; single-track requests do not offer playlist repeat."""
    if not player.current:
        return "Nothing is playing."
    modes = ("off", "track", "playlist") if getattr(player, "_apollo_playlist_original", []) else ("off", "track")
    mode = getattr(player, "_apollo_repeat_mode", "off")
    mode = modes[(modes.index(mode) + 1) % len(modes)] if mode in modes else "off"
    player._apollo_repeat_mode = mode
    return {"off": "🔁 Repeat off.", "track": "🔂 Repeating the current song.", "playlist": "🔁 Repeating the entire playlist."}[mode]


def queue_summary(player):
    current = player.current
    remaining = getattr(player, "_apollo_playlist_remaining", [])
    mode = getattr(player, "_apollo_repeat_mode", "off")
    def name(track):
        return discord.utils.escape_markdown(str(track.title).replace("\n", " ")[:85])
    held = getattr(player, "_apollo_held_track", None)
    lines = ["**🎶 Apollo Queue**", f"Now playing: {name(current) if current else 'Nothing'}",
             f"Repeat: {mode.title()}", f"Upcoming: {len(remaining)}"]
    if held is not None:
        lines.append(f"Interrupted: {name(held)} (retained)")
    failures = getattr(player, "_apollo_source_failures", [])
    if failures:
        lines.append(f"Source failures: {len(failures)} (recent: " + ", ".join(name(track)[:45] for track, _ in failures[-3:]) + ")")
    for index, track in enumerate(remaining[:10], 1):
        lines.append(f"{index}. {name(track)}")
    if len(remaining) > 10:
        lines.append(f"… and {len(remaining) - 10} more")
    return "\n".join(lines)


def clear_playlist(player):
    player._apollo_playlist_remaining = []
    player._apollo_playlist_original = []
    player._apollo_repeat_mode = "off"
    player._apollo_fallback_tracks = []
    player._apollo_attempted_encoded = None
    player._apollo_attempt = None
    player._apollo_attempt_track = None
    player._apollo_held_track = None
    player._apollo_watch_sample = None
    reset_source_failures(player)


ATTEMPT_KEY = "apollo_play_attempt"
MAX_SOURCE_FAILURES = 3


def playback_lock(player):
    if getattr(player, "_apollo_playback_lock", None) is None:
        player._apollo_playback_lock = asyncio.Lock()
    return player._apollo_playback_lock


def source_identity(track):
    return (getattr(track, "source", None), getattr(track, "identifier", None) or getattr(track, "encoded", None) or id(track))


def reset_source_failures(player):
    player._apollo_source_failures = []
    player._apollo_failed_sources = set()
    player._apollo_failure_streak = 0
    player._apollo_stable_sample = None


def complete_attempt(player):
    player._apollo_attempt = None
    player._apollo_attempted_encoded = None
    player._apollo_attempt_track = None
    player._apollo_watch_sample = None
    player._apollo_stable_sample = None


async def voice_session_healthy(player):
    """Before auto-skipping, require fresh voice/transport evidence, not just an event."""
    try:
        node = player.node
        if not player.connected or node.status is not wavelink.NodeStatus.CONNECTED:
            return False
        if not node.session_id or not node._websocket or not node._websocket.is_connected():
            return False
        remote = await asyncio.wait_for(node.fetch_player_info(player.guild.id), timeout=5)
        return remote is not None and bool(remote.state.connected) and bool(player.connected) and node.status is wavelink.NodeStatus.CONNECTED and node._websocket.is_connected()
    except Exception:
        return False


def explicit_source_exception(exception):
    """Classify explicit source/load errors conservatively; ambiguous faults hold."""
    detail = " ".join(str(exception.get(field) or "") for field in ("message", "cause")).casefold()
    if any(term in detail for term in ("voice session", "voice connection", "websocket", "transport", "node disconnected", "connection reset", "timed out", "timeout", "player not found", "session not found", "disconnected", "voice channel")):
        return False
    return any(term in detail for term in ("unavailable", "not available", "not playable", "not found", "could not load", "failed to load", "sign in", "sign-in", "authentication", "access denied", "decod", "unsupported format", "private video", "removed video"))


async def handle_source_failure(player, reason):
    """Caller owns playback lock. Never re-resolve, replay or substitute a failed item."""
    if not getattr(player, "_apollo_playlist_original", []):
        return False
    original = getattr(player, "_apollo_attempt_track", None)
    if original is None:
        return True
    if not await voice_session_healthy(player):
        return await hold_playlist(player, "Lavalink player or voice session is unavailable")
    # The event has been consumed under lock before another callback can act.
    failures = getattr(player, "_apollo_source_failures", [])
    failures.append((original, reason))
    player._apollo_source_failures = failures
    failed_sources = getattr(player, "_apollo_failed_sources", set())
    failed_sources.add(source_identity(original))
    player._apollo_failed_sources = failed_sources
    player._apollo_failure_streak = getattr(player, "_apollo_failure_streak", 0) + 1
    log.warning("Queued source failure: streak=%s failed=%s remaining=%s", player._apollo_failure_streak, len(failures), len(getattr(player, "_apollo_playlist_remaining", [])))
    if player._apollo_failure_streak >= MAX_SOURCE_FAILURES:
        return await hold_playlist(player, "Three consecutive source failures; automatic advance paused")
    remaining = getattr(player, "_apollo_playlist_remaining", [])
    # Preserve remaining queue if all entries are known failures. No repeat wrap.
    if not any(source_identity(track) not in failed_sources for track in remaining):
        return await hold_playlist(player, "No next unfailed queued item")
    complete_attempt(player)
    return await start_next_playlist_track(player)


async def create_playback_status(interaction, content):
    """The long-lived card is a normal bot-authored message, not a webhook."""
    try:
        message = await interaction.channel.send(content, allowed_mentions=discord.AllowedMentions.none())
    except (discord.HTTPException, AttributeError):
        # If normal messages are unavailable, acknowledge once and don't retain an
        # interaction webhook (which expires in 15 minutes).
        await interaction.followup.send(content + " Use /skip or /stop to control playback.", ephemeral=True)
        return None
    try:
        await interaction.followup.send("Playback status posted in this channel.", ephemeral=True)
    except discord.HTTPException:
        log.warning("Play acknowledgement unavailable; ordinary playback card retained")
    return message



def mark_attempt(player, track):
    """Send a new identity in Lavalink userData, without mutating queued tracks.

    LavaPlayer encodes playback position into track.encoded, so the bytes
    returned during playback/end events are not a stable track identity.
    """
    attempt = uuid.uuid4().hex
    outbound = copy.copy(track)
    outbound.extras = {**dict(getattr(track, "extras", {})), ATTEMPT_KEY: attempt}
    player._apollo_attempted_encoded = track.encoded
    player._apollo_attempt = attempt
    player._apollo_attempt_track = track
    player._apollo_held_track = None
    player._apollo_watch_sample = None
    player._apollo_stable_sample = None
    return outbound


def matches_attempt(player, track):
    """Only the current server-echoed attempt may affect playback/queue state."""
    attempt = getattr(player, "_apollo_attempt", None)
    if not isinstance(attempt, str) or not attempt or track is None:
        return False
    try:
        token = dict(getattr(track, "extras", {})).get(ATTEMPT_KEY)
    except (TypeError, ValueError):
        return False
    if token != attempt:
        return False
    original = getattr(player, "_apollo_attempt_track", None)
    if original is None:
        return False
    # Exact source identity must agree when available. Never infer identity
    # from a title, duration, or position, or accept an absent attempt token.
    for field in ("identifier", "source"):
        expected = getattr(original, field, None)
        if expected is not None and getattr(track, field, None) != expected:
            return False
    return True


async def hold_playlist(player, reason):
    """Keep the interrupted item and pending queue intact; do not restart failed sources."""
    track = getattr(player, "_apollo_attempt_track", None)
    if track is None or not getattr(player, "_apollo_playlist_original", []):
        return False
    player._apollo_held_track = track
    player._apollo_attempted_encoded = None
    player._apollo_attempt = None
    player._apollo_attempt_track = None
    player._apollo_watch_sample = None
    remaining = len(getattr(player, "_apollo_playlist_remaining", []))
    log.warning("Playlist held: reason=%s remaining=%s", reason, remaining)
    message = getattr(player, "_apollo_status_message", None)
    if message is not None:
        try:
            await message.edit(content=f"⚠️ Playback interrupted: {reason}. "
                               f"The interrupted track and {remaining} upcoming tracks are retained in memory. "
                               "Use Skip to move past the interrupted item, Queue to inspect, or Stop to clear.", embed=None, view=MusicControls())
        except discord.HTTPException:
            log.exception("Could not publish playlist interruption")
    return True


def observe_player(player, remote, now):
    """Return a diagnosis only after 30 seconds of unchanged remote state."""
    attempt = getattr(player, "_apollo_attempt", None)
    if attempt is None or getattr(player, "paused", False):
        player._apollo_watch_sample = None
        player._apollo_stable_sample = None
        return None
    if remote is None or remote.track is None:
        sample = ("missing", None)
    elif not matches_attempt(player, remote.track):
        sample = ("mismatch", None)
    elif not remote.state.connected:
        sample = ("voice", None)
    elif remote.paused or getattr(remote.track, "is_stream", False):
        player._apollo_watch_sample = None
        player._apollo_stable_sample = None
        return None
    else:
        sample = ("position", remote.state.position)
    prior = getattr(player, "_apollo_watch_sample", None)
    if sample[0] == "position":
        stable = getattr(player, "_apollo_stable_sample", None)
        pos = sample[1]
        if stable is None or stable[0] != attempt or pos <= stable[2]:
            player._apollo_stable_sample = (attempt, now, pos, pos)
        else:
            player._apollo_stable_sample = (*stable[:2], pos, stable[3])
            if now - stable[1] >= 30 and pos - stable[3] >= 25000:
                player._apollo_failure_streak = 0
    else:
        player._apollo_stable_sample = None
    if prior is None or prior[:2] != (attempt, sample):
        player._apollo_watch_sample = (attempt, sample, now, False)
        return None
    if now - prior[2] < 30 or prior[3]:
        return None
    player._apollo_watch_sample = (attempt, sample, prior[2], True)
    return sample[0]


def prepare_next_track(player, ended_track, reason):
    """Apply repeat only to a natural finish or explicit skip, never failed audio."""
    remaining = getattr(player, "_apollo_playlist_remaining", [])
    mode = getattr(player, "_apollo_repeat_mode", "off")
    if reason not in {"finished", "stopped"}:
        return
    if reason == "finished" and mode == "track":
        remaining.insert(0, ended_track)
    elif not remaining and mode == "playlist":
        failed = getattr(player, "_apollo_failed_sources", set())
        remaining.extend(track for track in getattr(player, "_apollo_playlist_original", []) if source_identity(track) not in failed)
    player._apollo_playlist_remaining = remaining


class MusicControls(discord.ui.View):
    """Persistent controls attached to Apollo now-playing messages."""

    def __init__(self):
        super().__init__(timeout=None)

    async def _control(self, interaction: discord.Interaction, action: str):
        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        player = guild.voice_client if guild else None
        if not isinstance(player, wavelink.Player):
            return await interaction.followup.send("Apollo isn't connected to a voice channel.", ephemeral=True)

        member = interaction.user
        member_voice = getattr(member, "voice", None)
        if not member_voice or member_voice.channel != player.channel:
            return await interaction.followup.send("Join Apollo's voice channel to use these controls.", ephemeral=True)

        try:
            if action == "pause":
                await player.pause(True)
                message = "⏸️ Playback paused."
            elif action == "resume":
                if getattr(player, "_apollo_held_track", None) is not None:
                    return await interaction.followup.send("Playback is interrupted, not paused. The queue is retained; use Queue to inspect it.", ephemeral=True)
                await player.pause(False)
                message = "▶️ Playback resumed."
            elif action == "skip":
                message = await skip_current_track(player)
            elif action == "shuffle":
                message = shuffle_remaining(player)
            elif action == "repeat":
                message = cycle_repeat(player)
            elif action == "queue":
                message = queue_summary(player)
            elif action == "stop":
                async with playback_lock(player):
                    clear_playlist(player)
                    await player.disconnect()
                message = "⏹️ Playback stopped; Apollo left voice."
            else:
                return await interaction.followup.send("Unknown music control.", ephemeral=True)
            await interaction.followup.send(message, ephemeral=True)
        except Exception:
            log.exception("Music control failed: action=%s guild=%s", action, guild.id)
            await interaction.followup.send("Apollo couldn't apply that control. Check the bot logs.", ephemeral=True)

    @discord.ui.button(label="Play", emoji="🎶", style=discord.ButtonStyle.primary, custom_id="apollo:music:play", row=0)
    async def play_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(PlayModal())

    @discord.ui.button(label="Pause", emoji="⏸️", style=discord.ButtonStyle.secondary, custom_id="apollo:music:pause", row=0)
    async def pause_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._control(interaction, "pause")

    @discord.ui.button(label="Resume", emoji="▶️", style=discord.ButtonStyle.success, custom_id="apollo:music:resume", row=0)
    async def resume_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._control(interaction, "resume")

    @discord.ui.button(label="Skip", emoji="⏭️", style=discord.ButtonStyle.primary, custom_id="apollo:music:skip", row=1)
    async def skip_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._control(interaction, "skip")

    @discord.ui.button(label="Shuffle", emoji="🔀", style=discord.ButtonStyle.primary, custom_id="apollo:music:shuffle", row=1)
    async def shuffle_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._control(interaction, "shuffle")

    @discord.ui.button(label="Repeat", emoji="🔁", style=discord.ButtonStyle.secondary, custom_id="apollo:music:repeat", row=1)
    async def repeat_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._control(interaction, "repeat")

    @discord.ui.button(label="Queue", emoji="📋", style=discord.ButtonStyle.secondary, custom_id="apollo:music:queue", row=2)
    async def queue_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._control(interaction, "queue")

    @discord.ui.button(label="Stop", emoji="⏹️", style=discord.ButtonStyle.danger, custom_id="apollo:music:stop", row=2)
    async def stop_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._control(interaction, "stop")


async def start_next_playlist_track(player):
    """Start the next playlist item, retaining the queue on a failure."""
    remaining = getattr(player, "_apollo_playlist_remaining", [])
    status_message = getattr(player, "_apollo_status_message", None)
    while remaining:
        track = remaining.pop(0)
        if source_identity(track) in getattr(player, "_apollo_failed_sources", set()):
            continue  # Never retry an already-failed source in the same request.
        attempt_track = mark_attempt(player, track)
        player._apollo_fallback_tracks = []
        if status_message is not None:
            try:
                await status_message.edit(content=f"⏳ Starting **{track.title}**…", embed=None, view=None)
            except discord.HTTPException:
                log.exception("Could not update playlist playback status")
        try:
            await player.play(attempt_track)
            log.info("Started queued playlist track: title=%s remaining=%s", track.title, len(remaining))
            return True
        except Exception:
            log.exception("Lavalink immediately rejected playlist track: title=%s", track.title)
            # A held queue is handled, not exhausted. Do not consume more tracks.
            return await hold_playlist(player, "Lavalink rejected the playback request")
    return False


async def skip_current_track(player):
    """Advance the existing queue on an explicit skip, not on a stopped event."""
    if getattr(player, "_apollo_skip_busy", False):
        return "A skip is already in progress."
    held = getattr(player, "_apollo_held_track", None)
    current = getattr(player, "_apollo_attempt_track", None) or player.current
    if held is None and current is None:
        return "Nothing is playing."
    player._apollo_skip_busy = True
    expected = getattr(player, "_apollo_attempt", None)
    try:
        async with playback_lock(player):
            if expected != getattr(player, "_apollo_attempt", None) or held is not getattr(player, "_apollo_held_track", None):
                return "Playback already advanced."
            return await _skip_locked(player, held, current)
    finally:
        player._apollo_skip_busy = False


async def _skip_locked(player, held, current):
    # Repeat-track must not replay a manually skipped item. Playlist repeat
    # may wrap the queue on an explicit skip, except after source failures.
    if held is None:
        prepare_next_track(player, current, "stopped")
    remaining = getattr(player, "_apollo_playlist_remaining", [])
    log.info("Explicit skip: held=%s remaining=%s", held is not None, len(remaining))
    if remaining and any(source_identity(track) not in getattr(player, "_apollo_failed_sources", set()) for track in remaining):
        # Replacing a track avoids the stop/end event race. The normal
        # queue helper handles the replacement and source errors.
        await start_next_playlist_track(player)
        if getattr(player, "_apollo_held_track", None) is not None:
            return "⚠️ Skipped, but the next item is unavailable. The queue is retained."
        return "⏭️ Skipped. Loading the next queued item."
    if remaining:
        return "No unfailed next item. The queue is retained; use Stop to clear."
    # No next item: stop the existing track and clear the queue only after
    # the stop request succeeds. Ignore the stopped event in the handler.
    await player.skip(force=True)
    clear_playlist(player)
    message = getattr(player, "_apollo_status_message", None)
    if message is not None:
        try:
            await message.edit(content="⏭️ Skipped. Queue is empty.", embed=None, view=MusicControls())
        except discord.HTTPException:
            log.exception("Could not update empty queue status")
    return "⏭️ Skipped. Queue is empty."


def spotify_url_kind(query):
    """Recognize Spotify links without inspecting or logging share tokens."""
    try:
        url = urlsplit(query.strip())
    except ValueError:
        return None, None
    if url.scheme not in {"https", "http"} or url.hostname != "open.spotify.com":
        return None, None
    parts = url.path.strip("/").split("/")
    if len(parts) == 2 and parts[0] in {"track", "album", "playlist"}:
        return parts[0], parts[1]
    return None, None


async def resolve_play_request(query):
    """Return (playlist_name, tracks, skipped_count) for one or many links."""
    lines = [line.strip() for line in query.splitlines() if line.strip()]
    if len(lines) > 1:
        if len(lines) > 100 or any(spotify_url_kind(line)[0] != "track" for line in lines):
            raise ValueError("For a manual playlist, paste up to 100 individual Spotify track links, one per line.")
        resolved = []
        for line in lines:
            try:
                result = await wavelink.Playable.search(line)
                if result and not isinstance(result, wavelink.Playlist):
                    resolved.append(result[0])
                else:
                    log.warning("Manual playlist item returned no track")
            except wavelink.LavalinkLoadException:
                log.warning("Manual playlist item failed to load")
        return "Manual Spotify playlist", resolved, len(lines) - len(resolved)
    result = await wavelink.Playable.search(query.strip())
    if isinstance(result, wavelink.Playlist):
        return result.name, list(result.tracks), 0
    return None, list(result or []), 0


async def play_query(interaction: discord.Interaction, query: str):
    guild = interaction.guild
    member = interaction.user
    voice = getattr(member, "voice", None)
    if not guild or not isinstance(member, discord.Member):
        return await interaction.response.send_message("Use this in a server.", ephemeral=True)
    if voice is None or voice.channel is None:
        return await interaction.response.send_message("Join the voice channel you want Apollo to use, then try again.", ephemeral=True)

    await interaction.response.defer(ephemeral=True)
    try:
        kind, spotify_id = spotify_url_kind(query)
        log.info("Play request received: guild=%s kind=%s", guild.id, kind or "search/link")
        try:
            playlist_name, playlist_tracks, skipped = await resolve_play_request(query)
        except ValueError as exc:
            await interaction.followup.send(str(exc))
            return
        except wavelink.LavalinkLoadException:
            if kind == "playlist":
                log.exception("Spotify playlist lookup failed: guild=%s", guild.id)
                if spotify_id.startswith("37i9dQZ"):
                    message = "Spotify restricts access to its generated playlists. Try an accessible user playlist or paste individual Spotify track links, one per line."
                else:
                    message = "Spotify playlist lookup failed. Try individual Spotify track links, one per line."
                await interaction.followup.send(message)
                return
            raise
        is_playlist = playlist_name is not None
        returned_count = len(playlist_tracks)
        log.info(
            "Play request resolved: guild=%s playlist=%s tracks=%s skipped=%s",
            guild.id, playlist_name, returned_count, skipped,
        )
        if not playlist_tracks:
            if is_playlist or kind == "playlist":
                await interaction.followup.send(
                    "Lavalink returned no playable songs for this playlist. "
                    "Spotify/LavaSrc may have returned an empty track list. "
                    "Try pasting individual Spotify track links, one per line."
                )
            else:
                await interaction.followup.send("I couldn't find playable tracks. Check the link and Lavalink source setup.")
            return
        if is_playlist:
            playlist_tracks = playlist_tracks[:100]
        log.info("Connecting or reusing voice: guild=%s channel=%s", guild.id, voice.channel.id)
        player = guild.voice_client
        if player is None:
            player = await voice.channel.connect(cls=ApolloPlayer)
        elif player.channel != voice.channel:
            await player.move_to(voice.channel)
        async with playback_lock(player):
            reset_source_failures(player)
            track = playlist_tracks[0]
            player._apollo_playlist_remaining = playlist_tracks[1:] if is_playlist else []
            player._apollo_playlist_original = list(playlist_tracks) if is_playlist else []
            player._apollo_repeat_mode = "off"
            player._apollo_fallback_tracks = [] if is_playlist else list(playlist_tracks[1:6])
            # Invalidate earlier events before awaiting the new status message.
            mark_attempt(player, track)
            player._apollo_requester = member
            player._apollo_search_query = query
            player._apollo_can_try_soundcloud = not is_playlist and not query.strip().lower().startswith(("http://", "https://"))
            player._apollo_soundcloud_tried = False
            if is_playlist:
                truncation_note = " (first 100 tracks)" if returned_count > len(playlist_tracks) else ""
                if skipped:
                    truncation_note += f" ({skipped} unavailable links skipped)"
                status_text = f"⏳ Starting playlist **{playlist_name}** — {len(playlist_tracks)} tracks{truncation_note}…"
            else:
                status_text = f"⏳ Trying **{track.title}**…"
            status_message = await create_playback_status(interaction, status_text)
            player._apollo_status_message = status_message
            if is_playlist:
                log.info("Starting playlist queue: guild=%s tracks=%s remaining=%s", guild.id, len(playlist_tracks), len(player._apollo_playlist_remaining))
            started = await start_candidate_queue(
                player,
                [track] if is_playlist else playlist_tracks[:6],
                status_message,
                "⏳ Trying",
            )
            if not started and is_playlist:
                started = await hold_playlist(player, "Lavalink rejected the playback request")
            if not started and not is_playlist:
                started = await start_soundcloud_fallback(player)
            if not started:
                clear_playlist(player)
                await finish_failed_playback(player)
    except Exception:
        log.exception("Play request failed")
        message = "Playback failed. Check the Lavalink connection and source plugins in the logs."
        if "status_message" in locals() and status_message is not None:
            try:
                await status_message.edit(content=message, embed=None, view=None)
            except discord.HTTPException:
                log.exception("Could not publish play-request failure status")
        else:
            await interaction.followup.send(message)


class ApolloPlayer(wavelink.Player):
    """Wavelink player with safe voice-handshake diagnostics."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._apollo_saw_voice_state = False
        self._apollo_saw_voice_server = False

    async def connect(self, *args, **kwargs):
        self._apollo_saw_voice_state = False
        self._apollo_saw_voice_server = False
        try:
            await super().connect(*args, **kwargs)
        except wavelink.ChannelTimeoutException:
            log.error(
                "Voice handshake timed out: voice_state_received=%s voice_server_received=%s "
                "lavalink_status=%s channel_id=%s",
                self._apollo_saw_voice_state,
                self._apollo_saw_voice_server,
                self.node.status,
                getattr(self.channel, "id", None),
            )
            raise
        else:
            log.info("Voice handshake completed for channel_id=%s", getattr(self.channel, "id", None))

    async def on_voice_state_update(self, data, /):
        self._apollo_saw_voice_state = True
        log.info("Discord voice-state update received: channel_id=%s", data.get("channel_id"))
        await super().on_voice_state_update(data)

    async def on_voice_server_update(self, data, /):
        self._apollo_saw_voice_server = True
        log.info(
            "Discord voice-server update received: endpoint_present=%s token_present=%s",
            bool(data.get("endpoint")),
            bool(data.get("token")),
        )
        await super().on_voice_server_update(data)

    async def _dispatch_voice_update(self):
        """Log safe Lavalink error details when Discord voice data is rejected."""
        assert self.guild is not None
        voice = self._voice_state["voice"]
        session_id = voice.get("session_id")
        token = voice.get("token")
        endpoint = voice.get("endpoint")
        channel_id = self._voice_state.get("channel_id")

        if not session_id or not token or not endpoint:
            log.error(
                "Voice update incomplete: session_present=%s token_present=%s "
                "endpoint_present=%s channel_id=%s",
                bool(session_id),
                bool(token),
                bool(endpoint),
                channel_id,
            )
            return

        request = {
            "voice": {
                "sessionId": session_id,
                "token": token,
                "endpoint": endpoint,
                "channelId": channel_id,
            }
        }
        try:
            await self.node._update_player(self.guild.id, data=request)
        except wavelink.LavalinkException as exc:
            # Do not log the request payload: it contains Discord's short-lived voice token.
            log.error(
                "Lavalink rejected Discord voice update: status=%s error=%s path=%s",
                exc.status,
                exc.error,
                exc.path,
            )
            await self.disconnect()
        else:
            self._connected = True
            self._connection_event.set()

async def recover_lavalink_transport(node):
    """Reconnect a stale transport without closing the node or its active players."""
    websocket = getattr(node, "_websocket", None)
    socket_open = websocket is not None and websocket.is_connected()
    if node.status is wavelink.NodeStatus.CONNECTING:
        return False
    if node.status is wavelink.NodeStatus.CONNECTED and socket_open:
        return False

    log.warning(
        "Lavalink transport is stale: status=%s websocket_open=%s players=%s session_present=%s; reconnecting",
        node.status, socket_open, len(node.players), bool(node.session_id),
    )
    if node.status is wavelink.NodeStatus.DISCONNECTED:
        await wavelink.Pool.reconnect()
    elif websocket is not None:
        # Wavelink's Websocket.connect sends the retained Session-Id header.
        # Node.close instead disconnects all players and clears the session ID.
        await websocket.connect()
    else:
        # A missing transport can be recreated without destroying player state.
        await node._connect(client=None)
    return True


def build_client(target):
    guild = discord.Object(id=target)
    started = time.monotonic()
    intents = discord.Intents.none()
    intents.guilds = True
    intents.voice_states = True

    class Apollo(discord.Client):
        async def setup_hook(self):
            password = os.environ.get("LAVALINK_PASSWORD", "").strip()
            if not password:
                raise RuntimeError("LAVALINK_PASSWORD is required")
            node = wavelink.Node(
                uri=lavalink_uri(),
                password=password,
                identifier="fadehost",
                heartbeat=10.0,
                resume_timeout=180,
            )
            await wavelink.Pool.connect(nodes=[node], client=self)
            self._lavalink_watchdog_task = asyncio.create_task(self._watch_lavalink_node(node))
            log.info("Connecting to Lavalink at %s", lavalink_uri())
            await tree.sync(guild=guild)
            self.add_view(MusicControls())

        async def on_ready(self):
            log.info("Apollo ready as %s", self.user)

        async def on_wavelink_node_ready(self, payload: wavelink.NodeReadyEventPayload):
            log.info("Lavalink node ready: %s resumed=%s players=%s", payload.node.identifier, payload.resumed, len(payload.node.players))

        async def _watch_lavalink_node(self, node: wavelink.Node):
            """Recover if the Lavalink socket dies without updating Wavelink's status."""
            while not self.is_closed():
                await asyncio.sleep(10)
                try:
                    reconnecting = await recover_lavalink_transport(node)
                    if reconnecting or node.status is not wavelink.NodeStatus.CONNECTED:
                        continue
                    for guild_id, player in list(node.players.items()):
                        if not isinstance(player, ApolloPlayer) or getattr(player, "_apollo_attempt", None) is None:
                            continue
                        try:
                            attempt = player._apollo_attempt
                            remote = await asyncio.wait_for(node.fetch_player_info(guild_id), timeout=5)
                            async with playback_lock(player):
                                if attempt != getattr(player, "_apollo_attempt", None):
                                    continue
                                diagnosis = observe_player(player, remote, time.monotonic())
                                if diagnosis:
                                    log.warning("Playback watchdog: guild=%s diagnosis=%s", guild_id, diagnosis)
                                    if diagnosis in {"missing", "mismatch", "voice"}:
                                        await hold_playlist(player, "Lavalink player or voice session is unavailable")
                                    else:
                                        # An unchanged position can be temporary buffering. Warn, not restart.
                                        message = getattr(player, "_apollo_status_message", None)
                                        if message is not None:
                                            await message.edit(content="⚠️ Lavalink playback appears stalled. The queue is intact.", view=MusicControls())
                        except Exception:
                            log.exception("Playback watchdog check failed: guild=%s", guild_id)
                except Exception:
                    log.exception("Lavalink watchdog reconnect failed")

        async def on_wavelink_track_start(self, payload: wavelink.TrackStartEventPayload):
            player = payload.player
            if not isinstance(player, ApolloPlayer):
                return
            async with playback_lock(player):
                if not matches_attempt(player, payload.track):
                    return
                message = getattr(player, "_apollo_status_message", None)
                if message is None:
                    return
                try:
                    await message.edit(content=None, embed=now_playing_embed(payload.track, getattr(player, "_apollo_requester", None)), view=MusicControls())
                except discord.HTTPException:
                    log.exception("Could not update the now-playing card")

        async def on_wavelink_track_exception(self, payload: wavelink.TrackExceptionEventPayload):
            player = payload.player
            if not isinstance(player, ApolloPlayer):
                return
            async with playback_lock(player):
                if not matches_attempt(player, payload.track):
                    return
                if explicit_source_exception(payload.exception):
                    if await handle_source_failure(player, "The audio source failed"):
                        return
                if await hold_playlist(player, "The audio source failed or playback became unavailable"):
                    return
                # No automatic search, provider substitution, or replay on a playback failure.
                complete_attempt(player)
                await finish_failed_playback(player)

        async def on_wavelink_track_stuck(self, payload: wavelink.TrackStuckEventPayload):
            player = payload.player
            if isinstance(player, ApolloPlayer):
                async with playback_lock(player):
                    if matches_attempt(player, payload.track):
                        await hold_playlist(player, "Lavalink reported a stuck track")

        async def on_wavelink_track_end(self, payload: wavelink.TrackEndEventPayload):
            player = payload.player
            if not isinstance(player, ApolloPlayer):
                return
            async with playback_lock(player):
                reason = payload.reason.lower()
                if not matches_attempt(player, payload.track):
                    return
                if reason == "loadfailed":
                    if not await handle_source_failure(player, "The audio source could not load"):
                        complete_attempt(player)
                        await finish_failed_playback(player)
                    return
                if reason != "finished":
                    return
                player._apollo_failure_streak = 0
                prepare_next_track(player, player._apollo_attempt_track, reason)
                complete_attempt(player)
                if await start_next_playlist_track(player):
                    return
                # Retain the failure ledger for Queue after natural exhaustion.
                failures = getattr(player, "_apollo_source_failures", [])
                clear_playlist(player)
                player._apollo_source_failures = failures

    client = Apollo(
        intents=intents,
        allowed_mentions=discord.AllowedMentions.none(),
        activity=discord.Game("Apollo | Ready to play"),
    )
    tree = app_commands.CommandTree(client)

    @tree.command(name="ping", description="Check Apollo latency", guild=guild)
    async def ping(interaction: discord.Interaction):
        await interaction.response.send_message(
            f"Pong! {client.latency * 1000:.0f} ms", ephemeral=True
        )

    @tree.command(name="version", description="Show Apollo version", guild=guild)
    async def version(interaction: discord.Interaction):
        await interaction.response.send_message(f"Apollo {VERSION}", ephemeral=True)

    @tree.command(name="health", description="Check Apollo and Lavalink health", guild=guild)
    async def health(interaction: discord.Interaction):
        node = wavelink.Pool.get_node()
        embed = discord.Embed(title="APOLLO | Health", color=COLOR)
        embed.add_field(name="Discord gateway", value="Ready" if client.is_ready() else "Connecting")
        embed.add_field(name="Lavalink", value="Connected" if node.status == wavelink.NodeStatus.CONNECTED else str(node.status))
        embed.add_field(name="Uptime", value=f"{int(time.monotonic() - started)} seconds")
        embed.set_footer(text=f"Asgard Apollo • {VERSION}")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @tree.command(name="music-panel", description="Post the Longhouse music controls in this channel", guild=guild)
    @app_commands.checks.has_permissions(manage_guild=True)
    async def music_panel(interaction: discord.Interaction):
        avatar = client.user.display_avatar.url if client.user else None
        await interaction.response.send_message(
            embed=music_panel_embed(avatar),
            view=MusicControls(),
        )

    @tree.command(name="play", description="Play music or a Spotify playlist", guild=guild)
    @app_commands.describe(query="A song search or YouTube/Spotify track, album, or playlist link")
    async def play(interaction: discord.Interaction, query: str):
        await play_query(interaction, query)

    @tree.command(name="skip", description="Skip the current track", guild=guild)
    async def skip(interaction: discord.Interaction):
        player = interaction.guild.voice_client if interaction.guild else None
        if not isinstance(player, wavelink.Player):
            await interaction.response.send_message("Nothing is playing.", ephemeral=True)
            return
        member_voice = getattr(interaction.user, "voice", None)
        if not member_voice or member_voice.channel != player.channel:
            await interaction.response.send_message("Join Apollo’s voice channel to use these controls.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        try:
            message = await skip_current_track(player)
        except Exception:
            log.exception("Slash skip failed")
            message = "Apollo could not skip. Your queue has not been intentionally cleared."
        await interaction.followup.send(message, ephemeral=True)

    @tree.command(name="pause", description="Pause playback", guild=guild)
    async def pause(interaction: discord.Interaction):
        player = interaction.guild.voice_client if interaction.guild else None
        if not isinstance(player, wavelink.Player) or not player.current:
            await interaction.response.send_message("Nothing is playing.", ephemeral=True)
            return
        await player.pause(True)
        await interaction.response.send_message("⏸️ Paused.")

    @tree.command(name="resume", description="Resume playback", guild=guild)
    async def resume(interaction: discord.Interaction):
        player = interaction.guild.voice_client if interaction.guild else None
        if getattr(player, "_apollo_held_track", None) is not None:
            await interaction.response.send_message("Playback is interrupted, not paused. The queue is retained.", ephemeral=True)
            return
        if not isinstance(player, wavelink.Player) or not player.current:
            await interaction.response.send_message("Nothing is playing.", ephemeral=True)
            return
        await player.pause(False)
        await interaction.response.send_message("▶️ Resumed.")

    @tree.command(name="stop", description="Stop playback and leave voice", guild=guild)
    async def stop(interaction: discord.Interaction):
        player = interaction.guild.voice_client if interaction.guild else None
        if not isinstance(player, wavelink.Player):
            await interaction.response.send_message("I'm not in a voice channel.", ephemeral=True)
            return
        async with playback_lock(player):
            clear_playlist(player)
            await player.disconnect()
        await interaction.response.send_message("⏹️ Stopped and disconnected.")

    return client, tree


def main():
    token = os.environ.get("DISCORD_TOKEN", "").strip()
    if not token:
        raise SystemExit("DISCORD_TOKEN is required")
    client, _ = build_client(guild_id(os.environ.get("DISCORD_GUILD_ID")))
    client.run(token)


if __name__ == "__main__":
    main()
