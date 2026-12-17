# Asgard Apollo
Private Discord music bot. Phase 1: gateway and diagnostics only.

## Deploy
Create a separate Discord application and bot. Disable privileged intents. Install with bot and applications.commands scopes; grant View Channels, Send Messages and Embed Links, not Administrator. On Railway deploy this repository as a separate service using its Dockerfile, one replica, no public domain. Set DISCORD_TOKEN to Apollo's own token and DISCORD_GUILD_ID to the intended server ID. Never commit secrets. Test /ping, /health and /version.

## Tests
Python 3.13: pip install -r requirements.txt; python -m unittest discover -s tests -v.

Audio playback, voice encryption compatibility, persistence and authorized music sources are deferred. No Lavalink purchase is required for Phase 1.
