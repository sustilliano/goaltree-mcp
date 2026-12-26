# [0.1.0] — Standalone development context candidate

Origin: Planetary Almanac 0.7.11.5, `development_mcp.py`, the dependency functions from `almanac/transitions/composition.py`, and the goal version mapping from `release_version.py`.

- Extract the actual goal engine, tri-state predicates, route selection/hybridization, recursive dependency expansion, operational recovery, MCP lifecycle and schema ingestion.
- Move project permissions, schema/roadmap resolution, asynchronous operation handling and application context into adapter hooks.
- Add a generic local TOML project consumer with real file-backed context and an optional release-version policy; keep the application-specific publisher outside the engine.
- Expose `roadmap_start` as the first read-only project navigation operation.
