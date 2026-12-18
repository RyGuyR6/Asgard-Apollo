# Asgard Apollo

Private Discord music bot. Phase 1 includes gateway diagnostics and basic Lavalink playback.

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

- Create a dedicated `#music` text channel for Apollo commands and playback cards.
- Join any voice channel, including a Guardian-created temporary room, then use `/play query` in `#music`; Apollo joins the voice channel you're currently in.
- `/play query`: search for or play a track URL; posts an Asgard-themed now-playing embed with artwork and persistent Pause, Resume, Skip, and Stop buttons in the text channel where it was used.
- Apollo can play in one voice channel per server at a time. To move it to another room, stop playback first, then run `/play` from the new room.
- `/skip`: stop the current track
- `/pause` and `/resume`: control playback
- `/stop`: stop playback and leave voice
- `/ping`, `/health`, `/version`: diagnostics

The FadeHost Lavalink app must be configured with its web address on port 2333. LavaSrc is configured on the Lavalink host, not in Apollo's Python dependencies. FadeHost has not tested LavaSrc; inspect its startup log if the plugin does not load.

## Tests

Python 3.13: `pip install -r requirements.txt`; `python -m unittest discover -s tests -v`.
