# Changelog

All notable changes to this fork are listed here. Versions follow [Semantic Versioning](https://semver.org/).
Images are published as `ghcr.io/foah/jelly-watch-wise`.

## [1.0.0] - 2026-12-05

First release of this fork of [Joker-KP/jelly-watch-wise](https://github.com/Joker-KP/jelly-watch-wise).

### Fixed

- Keep the lock state when the watch time cannot be read (Playback Reporting or JellyStat unreachable,
  HTTP error, timeout), instead of counting 0 minutes and unlocking the account.
- Support Jellyfin 10.11 and 12: user ids are compared with or without dashes, the modern
  `Authorization` header is sent, every request has a timeout. Jellyfin API errors and SQL errors
  reported by Playback Reporting also keep the lock state.
- Never leave an empty folders backup behind, which stopped the service at the next start.
- Pin NiceGUI below 3, which broke the web page.
- Default the image time zone to UTC instead of `Europe/Warsaw`; set it with `TZ`.
- Keep shell scripts in LF so the image starts when it is built on Windows.

### Added

- Image built for `linux/amd64` and `linux/arm64` and published to `ghcr.io/foah/jelly-watch-wise`.
