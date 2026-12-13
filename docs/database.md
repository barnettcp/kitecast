# `database.py`

**Purpose:** All SQLite interaction lives here. Provides async functions for initialising the schema, seeding reference data, inserting session records, and querying sessions for the bot's slash commands. No other module talks to the database directly.

Uses [aiosqlite](https://aiosqlite.omnilib.dev/) — a thin async wrapper around the standard `sqlite3` library — so all queries are compatible with discord.py's async event loop.

---

## Schema

### `sessions` Table

Stores every logged kiteboarding session. The schema avoids SQLite-specific types so it can be migrated to Postgres/Supabase without changes.

| Column | Type | Required | Description |
|---|---|---|---|
| `id` | INTEGER PRIMARY KEY | Yes | Auto-increment session ID |
| `discord_user_id` | TEXT | Yes | Discord snowflake ID — stable even if the username changes |
| `discord_username` | TEXT | Yes | Display name at time of logging |
| `location_id` | TEXT | Yes | Stable ID referencing `locations.id` |
| `session_date` | TEXT | Yes | ISO 8601 date: `YYYY-MM-DD` |
| `session_time` | TEXT | No | Session start time, e.g. `14:30` |
| `duration_minutes` | INTEGER | No | Estimated session length in minutes |
| `kite_size_m` | REAL | No | Kite size in square metres, e.g. `12.0` |
| `board_type` | TEXT | No | One of: `twin_tip`, `directional`, `foil` |
| `wind_speed_estimate` | TEXT | No | Knot range reported by the rider: `10-15`, `15-20`, `20-25`, `25+` |
| `wind_direction` | TEXT | No | Cardinal direction: `N`, `NE`, `E`, `SE`, `S`, `SW`, `W`, `NW` |
| `tide_state` | TEXT | No | One of: `incoming`, `outgoing`, `high`, `low`, `slack` |
| `beginner_friendly` | TEXT | No | One of: `yes`, `with_supervision`, `no` |
| `conditions_rating` | INTEGER | No | 1 (poor) to 5 (excellent) |
| `notes` | TEXT | No | Free-text observations |
| `logged_at` | TEXT | Yes | UTC timestamp of when the record was inserted (`YYYY-MM-DD HH:MM:SS`) |
| `wind_speed_actual` | REAL | No | **Phase 2:** filled from Open-Meteo API (knots) |
| `wind_direction_actual` | TEXT | No | **Phase 2:** filled from Open-Meteo API |
| `tide_height_m` | REAL | No | **Phase 2:** filled from NOAA Tides API (metres) |

> The three Phase 2 columns are nullable in Phase 1. They exist now so Phase 2 enrichment can populate them with `UPDATE` statements — no schema migration required.

---

### `locations` Table

Approved kite spots. A fresh database is seeded from `LOCATIONS_PATH`; later
changes are applied explicitly with the `sync-locations` maintenance command.

| Column | Type | Required | Description |
|---|---|---|---|
| `id` | TEXT PRIMARY KEY | Yes | Immutable location ID from the JSON configuration |
| `name` | TEXT UNIQUE | Yes | Display name shown in the `/logsession` dropdown |
| `state` | TEXT | Yes | Two-letter state code, currently `WA` |
| `region` | TEXT | Yes | Public region label such as Puget Sound, North, Peninsula, or Coast |
| `skill_level` | TEXT | Yes | Location suitability: `beginner`, `independent`, or `advanced` |
| `water_type` | TEXT | Yes | `salt` or `fresh` |
| `active` | INTEGER | Yes | `1` for selectable locations and `0` for retained inactive locations |
| `latitude` | REAL | Yes | Used for future Open-Meteo enrichment |
| `longitude` | REAL | Yes | Used for future Open-Meteo enrichment |

The committed `.locations.example.json` contains synthetic data and documents the
current version 2 schema. Community-specific values belong in the ignored
`.locations.json`.

---

## Functions

### `init_db()`

| | |
|---|---|
| **Signature** | `async init_db() -> None` |
| **Called from** | `bot.py` → `KiteBot.on_ready()` |

Creates the `sessions` and `locations` tables if they do not already exist,
validates their shape, and loads `LOCATIONS_PATH` only when the locations table
is empty. Existing databases are not reconciled during normal startup. An
incompatible legacy schema raises an explicit rebuild error rather than
attempting to guess location IDs.

---

### `insert_session(data)`

| | |
|---|---|
| **Signature** | `async insert_session(data: dict) -> int` |
| **Called from** | `cogs/session.py` → `SessionModal.on_submit()` |

Inserts one row into the `sessions` table. The stable `location_id` is required
and must reference an existing row in `locations`. Phase 2 enrichment columns
(`wind_speed_actual`, `wind_direction_actual`, `tide_height_m`) are omitted —
they default to `NULL` and will be populated later via `UPDATE`.

**Returns:** The auto-assigned integer `id` of the new row.

---

### `fetch_user_sessions(discord_user_id, limit=5)`

| | |
|---|---|
| **Signature** | `async fetch_user_sessions(discord_user_id: str, limit: int = 5) -> list[dict]` |
| **Called from** | `cogs/session.py` → `SessionCog.mysessions()` |

Returns up to `limit` sessions for the given user, ordered by `session_date DESC`, then `logged_at DESC`. Returns an empty list if the user has no sessions.

**Parameters:**

| Name | Type | Default | Description |
|---|---|---|---|
| `discord_user_id` | `str` | required | Discord snowflake ID as a string |
| `limit` | `int` | `5` | Maximum rows to return |

---

### `fetch_leaderboard(limit=5)`

| | |
|---|---|
| **Signature** | `async fetch_leaderboard(limit: int = 5) -> list[dict]` |
| **Called from** | `cogs/session.py` → `SessionCog.leaderboard()` |

Returns the top sessions in the current calendar month, filtered using SQLite's `strftime('%Y-%m', session_date) = strftime('%Y-%m', 'now')`. Ordered by `conditions_rating DESC`, with `logged_at DESC` as a tiebreaker. Returns an empty list if no sessions have been logged this month.

**Parameters:**

| Name | Type | Default | Description |
|---|---|---|---|
| `limit` | `int` | `5` | Maximum rows to return |

---

### `fetch_locations()`

| | |
|---|---|
| **Signature** | `async fetch_locations() -> list[dict]` |
| **Called from** | `cogs/session.py` → `SessionCog.logsession()` |

By default, returns active rows from the `locations` table, ordered
alphabetically by name. Pass `active_only=False` for operator/admin workflows
that must include retired locations.

### `sync_locations()`

| | |
|---|---|
| **Signature** | `async sync_locations(*, dry_run: bool = False) -> LocationSyncResult` |
| **CLI** | `python -m database sync-locations [--dry-run]` |

Explicitly reconciles JSON records by immutable location ID. New IDs are added;
known IDs may have metadata and active state updated. IDs missing from the JSON
are retained and reported rather than deleted. Conflicting names are rejected.
Use `--dry-run` first to review the plan without changing the database.

---

## Supabase / Postgres Migration

The schema is intentionally written to be portable. When ready to migrate:

1. Export: `sqlite3 data/kitebot.db .dump > dump.sql`
2. Replace `aiosqlite` with `asyncpg` in this file
3. Update `DB_PATH` in `.env` to a Postgres connection string
4. No schema changes needed
