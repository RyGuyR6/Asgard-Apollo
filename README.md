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

The FadeHost Lavalink app must be configured with its web address on port 2333. Spotify support requires the LavaSrc plugin on the Lavalink app, with its Spotify source enabled and Spotify client credentials configured there. Configure a mirror provider such as YouTube for audio: Spotify supplies playlist/track metadata, while the mirror provider supplies playable audio. Apollo itself does not need Spotify credentials or a Spotify login. Keep the Spotify client secret in FadeHost's Environment settings, never in this repository or Railway's Apollo variables. Confirm the Lavalink startup log reports LavaSrc and the Spotify source before testing. Spotify-generated mixes may also require LavaSrc's anonymous token endpoint configuration.

## Tests

Python 3.13: `pip install -r requirements.txt`; `python -m unittest discover -s tests -v`.
