# Asgard Apollo

Private Discord music bot for Lavalink playback, YouTube search, and Spotify link/playlist playback.

## Deploy on Railway

Deploy this repository as a service inside your existing Railway project. Use one replica and no public domain. Configure these Railway variables:

- `DISCORD_TOKEN`: Apollo's bot token
- `DISCORD_GUILD_ID`: the target Discord server ID
- `LAVALINK_HOST`: your FadeHost HTTPS hostname, without a scheme (for example, `yourname.fadehost.app`)
- `LAVALINK_PORT`: `443`
- `LAVALINK_PASSWORD`: the password from FadeHost's Environment page
- `LAVALINK_SECURE`: `true`

Apollo uses Wavelink 3.5.1 or later, a Lavalink client listed as DAVE-compatible. The bot connects to FadeHost over HTTPS/TLS. Keep all credentials in Railway Variables; never commit them to GitHub.

## Commands

- Create a dedicated `#music` text channel under The Longhouse.
- Run `/music-panel` in `#music` to post the persistent music card and controls (requires Manage Server).
- Join any voice channel, including a Guardian-created temporary room, then press the panel's **Play** button or use `/play`. Search for a song or paste a YouTube/Spotify track, album, or playlist URL. Spotify playlist tracks are queued and played in order (up to 100 per request).
- The now-playing embed includes track artwork and persistent Play, Pause, Resume, Skip, and Stop buttons.
- Apollo can play in one voice channel per server at a time.
- `/skip`: stop the current track
- `/pause` and `/resume`: control playback
- `/stop`: stop playback and leave voice
- `/ping`, `/health`, `/version`: diagnostics

The FadeHost Lavalink app must be configured with its web address on port 2333. Spotify support requires LavaSrc on that Lavalink app. Add LavaSrc 4.8.3 using an unused plugin index (the examples below use index 1, after the YouTube plugin at index 0):

```text
LAVALINK_PLUGINS_1_DEPENDENCY=com.github.topi314.lavasrc:lavasrc-plugin:4.8.3
LAVALINK_PLUGINS_1_REPOSITORY=https://maven.lavalink.dev/releases
PLUGINS_LAVASRC_SOURCES_SPOTIFY=true
PLUGINS_LAVASRC_SPOTIFY_CLIENT_ID=<Spotify app client ID>
PLUGINS_LAVASRC_SPOTIFY_CLIENT_SECRET=<Spotify app client secret>
PLUGINS_LAVASRC_PROVIDERS_0=ytsearch:"%ISRC%"
PLUGINS_LAVASRC_PROVIDERS_1=ytsearch:%QUERY%
```

Create a Spotify developer app to get the client ID and secret, and add these variables only to FadeHost's Environment page. Spotify supplies track/playlist metadata; YouTube is the mirror source that supplies playable audio. Apollo itself does not need a Spotify login or Spotify credentials. Confirm Lavalink's startup log reports LavaSrc and Spotify before testing. Spotify-generated mixes may additionally need LavaSrc's custom anonymous-token endpoint.

## Tests

Python 3.13: `pip install -r requirements.txt`; `python -m unittest discover -s tests -v`.

### Playback interruption and queue safety

Apollo correlates each new playback attempt with a unique Lavalink track user-data token. The track encoding is not a stable identifier because Lavalink serializes the current playback position. A matching token and source identity permit valid progress and natural finish; missing or different tokens still hold the queue after the watchdog interval rather than replay or discard entries. Explicit source-unavailable exceptions and `loadFailed` events auto-advance only the active playlist attempt, after checking a live Lavalink transport and fresh connected voice state. The bot never retries, re-resolves, or substitutes the unavailable source during recovery. Repeated entries for the same failed source are excluded from later playlist advancement/repeat. Queue shows a count and recent failure names; failure history is retained for inspection through natural exhaustion. After three consecutive source failures, or when there is no unfailed next item, Apollo holds the interrupted item and queue. A manual Skip can move past a hold; the consecutive-failure counter resets only on natural completion or at least 30 seconds of verified forward playback (or a new explicit Play request). Ambiguous exceptions, immediate REST rejection, stuck tracks, and missing/disconnected voice or transport remain guarded holds. Duplicate end/exception events and manual skips are serialized by attempt identity.

Playback cards are ordinary bot-authored channel messages, so subsequent edits do not depend on an interaction webhook token that expires after 15 minutes. If the channel cannot accept a normal message, Apollo sends a one-time interaction acknowledgment and maintains playback without attempting later webhook edits. Use the music panel or slash commands to control the queue.

The queue is process-memory only. Queue shows the interrupted song and a preview of up to ten upcoming tracks; it does not export the complete queue. A service restart or deployment loses the current queue, so wait until it is no longer needed or obtain the owner's explicit agreement before restarting. Re-enter the playlist URL after a restart to build a new queue.
