import argparse
import os
from dataclasses import dataclass

import aiosqlite

from config import DB_PATH, LOCATIONS_PATH
from locations import Location, LocationConfigError, load_locations


class DatabaseSchemaError(RuntimeError):
    """Raised when an existing database cannot be upgraded safely."""


class LocationSyncError(RuntimeError):
    """Raised when a location configuration cannot be synchronized safely."""


class LocationNotActiveError(ValueError):
    """Raised when a session references a missing or inactive location."""


@dataclass(frozen=True)
class LocationSyncResult:
    """Summary of an explicit location synchronization."""

    added: tuple[str, ...]
    updated: tuple[str, ...]
    unchanged: tuple[str, ...]
    missing_from_config: tuple[str, ...]
    dry_run: bool


async def init_db() -> None:
    """Initialise the SQLite database.

    Creates the ``sessions`` and ``locations`` tables if they do not already
    exist, and seeds the ``locations`` table with the approved spot list on
    the first run (detected by an empty table).  Safe to call on every
    startup — all DDL statements use ``CREATE TABLE IF NOT EXISTS``.

    The ``data/`` directory is created automatically if it does not exist.
    """
    db_dir = os.path.dirname(DB_PATH)
    if db_dir:
        os.makedirs(db_dir, exist_ok=True)

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("PRAGMA foreign_keys = ON")
        await _validate_schema(db)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS sessions (
                id                    INTEGER PRIMARY KEY,
                discord_user_id       TEXT    NOT NULL,
                discord_username      TEXT    NOT NULL,
                location_id           TEXT    NOT NULL REFERENCES locations(id),
                session_date          TEXT    NOT NULL,
                session_time          TEXT,
                duration_minutes      INTEGER,
                kite_size_m           REAL,
                board_type            TEXT,
                wind_speed_estimate   TEXT,
                wind_direction        TEXT,
                tide_state            TEXT,
                beginner_friendly     TEXT,
                conditions_rating     INTEGER,
                notes                 TEXT,
                logged_at             TEXT    NOT NULL,
                wind_speed_actual     REAL,
                wind_direction_actual TEXT,
                tide_height_m         REAL
            )
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS locations (
                id              TEXT PRIMARY KEY,
                name            TEXT    NOT NULL UNIQUE,
                state           TEXT    NOT NULL,
                region          TEXT    NOT NULL,
                skill_level     TEXT    NOT NULL,
                water_type      TEXT    NOT NULL,
                active          INTEGER NOT NULL DEFAULT 1,
                latitude        REAL    NOT NULL,
                longitude       REAL    NOT NULL
            )
        """)

        await _validate_schema(db)

        async with db.execute("SELECT COUNT(*) FROM locations") as cursor:
            (count,) = await cursor.fetchone()

        if count == 0:
            configured_locations = load_locations(LOCATIONS_PATH)
            await _insert_locations(db, configured_locations)

        await db.commit()


async def insert_session(data: dict) -> int:
    """Insert a new session record and return its auto-assigned ID.

    Args:
        data: A dictionary whose keys match the Phase 1 column names of the
            ``sessions`` table.  The Phase 2 enrichment columns
            (``wind_speed_actual``, ``wind_direction_actual``,
            ``tide_height_m``) are intentionally omitted here and default to
            NULL; they are populated later via UPDATE.

    Returns:
        The ``rowid`` / ``id`` of the newly inserted row.
    """
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("PRAGMA foreign_keys = ON")
        async with db.execute(
            "SELECT active FROM locations WHERE id = ?",
            (data["location_id"],),
        ) as cursor:
            location = await cursor.fetchone()
        if location is None or not location[0]:
            raise LocationNotActiveError(
                f"Location {data['location_id']!r} is not available for new sessions"
            )
        cursor = await db.execute(
            """
            INSERT INTO sessions (
                discord_user_id, discord_username, location_id, session_date,
                session_time, duration_minutes, kite_size_m, board_type,
                wind_speed_estimate, wind_direction, tide_state,
                beginner_friendly, conditions_rating, notes, logged_at
            ) VALUES (
                :discord_user_id, :discord_username, :location_id, :session_date,
                :session_time, :duration_minutes, :kite_size_m, :board_type,
                :wind_speed_estimate, :wind_direction, :tide_state,
                :beginner_friendly, :conditions_rating, :notes, :logged_at
            )
            """,
            data,
        )
        await db.commit()
        return cursor.lastrowid


async def fetch_user_sessions(discord_user_id: str, limit: int = 5) -> list[dict]:
    """Return the most recent sessions logged by a specific user.

    Results are ordered by ``session_date`` descending, then by
    ``logged_at`` descending as a tiebreaker, so the most recent session
    always appears first.

    Args:
        discord_user_id: The Discord snowflake ID (as a string) of the user.
        limit: Maximum number of rows to return.  Defaults to 5.

    Returns:
        A list of session rows as plain dictionaries, newest first.
        Returns an empty list if the user has no sessions.
    """
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            """
            SELECT sessions.*, locations.name AS location
            FROM sessions
            JOIN locations ON locations.id = sessions.location_id
            WHERE sessions.discord_user_id = ?
            ORDER BY sessions.session_date DESC, sessions.logged_at DESC
            LIMIT ?
            """,
            (discord_user_id, limit),
        ) as cursor:
            rows = await cursor.fetchall()
    return [dict(r) for r in rows]


async def fetch_leaderboard(limit: int = 5) -> list[dict]:
    """Return the top-rated sessions in the current calendar month.

    Filters to sessions whose ``session_date`` falls in the current
    ``YYYY-MM`` period, then orders by ``conditions_rating`` descending
    with ``logged_at`` as a tiebreaker.

    Args:
        limit: Maximum number of rows to return.  Defaults to 5.

    Returns:
        A list of session rows as plain dictionaries, highest-rated first.
        Returns an empty list if no sessions have been logged this month.
    """
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            """
            SELECT sessions.*, locations.name AS location
            FROM sessions
            JOIN locations ON locations.id = sessions.location_id
            WHERE strftime('%Y-%m', sessions.session_date) = strftime('%Y-%m', 'now')
            ORDER BY sessions.conditions_rating DESC, sessions.logged_at DESC
            LIMIT ?
            """,
            (limit,),
        ) as cursor:
            rows = await cursor.fetchall()
    return [dict(r) for r in rows]


async def fetch_locations(*, active_only: bool = True) -> list[dict]:
    """Return all approved kite spots from the ``locations`` table.

    Results are ordered alphabetically by name, which is also the order
    they appear in the ``/logsession`` location dropdown.

    Returns:
        A list of location rows as plain dictionaries.
    """
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        query = "SELECT * FROM locations"
        parameters: tuple = ()
        if active_only:
            query += " WHERE active = 1"
        query += " ORDER BY name"
        async with db.execute(query, parameters) as cursor:
            rows = await cursor.fetchall()
    return [dict(r) for r in rows]


async def sync_locations(*, dry_run: bool = False) -> LocationSyncResult:
    """Explicitly reconcile database locations with the configured JSON.

    Existing locations are matched by immutable ID. Records absent from the
    configuration are retained and reported; they are never deleted by sync.
    """
    configured = load_locations(LOCATIONS_PATH)
    configured_by_id = {location.id: location for location in configured}
    configured_names = {location.name: location.id for location in configured}

    if len(configured_names) != len(configured):
        raise LocationSyncError("Configured location names must be unique")

    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        await db.execute("PRAGMA foreign_keys = ON")
        await _validate_schema(db)
        async with db.execute("SELECT * FROM locations") as cursor:
            existing_rows = await cursor.fetchall()

        existing = {row["id"]: dict(row) for row in existing_rows}
        added: list[str] = []
        updated: list[str] = []
        unchanged: list[str] = []

        for location in configured:
            conflicting_id = next(
                (
                    row["id"]
                    for row in existing_rows
                    if row["name"] == location.name and row["id"] != location.id
                ),
                None,
            )
            if conflicting_id is not None:
                raise LocationSyncError(
                    f"Location name {location.name!r} is already assigned to "
                    f"ID {conflicting_id!r}; it cannot be assigned to "
                    f"{location.id!r}"
                )

            current = existing.get(location.id)
            if current is None:
                added.append(location.id)
                if not dry_run:
                    await _insert_location(db, location)
                continue

            if _location_values(current) == _location_values(location.as_dict()):
                unchanged.append(location.id)
                continue

            updated.append(location.id)
            if not dry_run:
                await db.execute(
                    """
                    UPDATE locations
                    SET name = :name,
                        region = :region,
                        state = :state,
                        skill_level = :skill_level,
                        water_type = :water_type,
                        active = :active,
                        latitude = :latitude,
                        longitude = :longitude
                    WHERE id = :id
                    """,
                    location.as_dict(),
                )

        missing = tuple(
            sorted(location_id for location_id in existing if location_id not in configured_by_id)
        )
        if not dry_run:
            await db.commit()

    return LocationSyncResult(
        added=tuple(added),
        updated=tuple(updated),
        unchanged=tuple(unchanged),
        missing_from_config=missing,
        dry_run=dry_run,
    )


async def _validate_schema(db: aiosqlite.Connection) -> None:
    required = {
        "locations": {
            "id",
            "name",
            "state",
            "region",
            "skill_level",
            "water_type",
            "active",
            "latitude",
            "longitude",
        },
        "sessions": {
            "id",
            "discord_user_id",
            "discord_username",
            "location_id",
            "session_date",
        },
    }
    for table, expected in required.items():
        async with db.execute(f"PRAGMA table_info({table})") as cursor:
            columns = {row[1] for row in await cursor.fetchall()}
        if columns and not expected.issubset(columns):
            raise DatabaseSchemaError(
                f"Database schema for {table!r} is from an older pilot. "
                f"Recreate {DB_PATH!r} to use stable location IDs."
            )


async def _insert_locations(
    db: aiosqlite.Connection, configured_locations: list[Location]
) -> None:
    for location in configured_locations:
        await _insert_location(db, location)


async def _insert_location(db: aiosqlite.Connection, location: Location) -> None:
    await db.execute(
        """
        INSERT INTO locations (
            id, name, state, region, skill_level, water_type, active,
            latitude, longitude
        ) VALUES (
            :id, :name, :state, :region, :skill_level, :water_type, :active,
            :latitude, :longitude
        )
        """,
        location.as_dict(),
    )


def _location_values(value: dict) -> tuple:
    return (
        value["name"],
        value["state"],
        value["region"],
        value["skill_level"],
        value["water_type"],
        bool(value["active"]),
        value["latitude"],
        value["longitude"],
    )


def main() -> None:
    """Run database maintenance commands."""
    import asyncio

    parser = argparse.ArgumentParser(description="KiteCast database maintenance")
    parser.add_argument(
        "command",
        choices=("sync-locations",),
        help="Maintenance command to run",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report changes without applying them",
    )
    args = parser.parse_args()

    try:
        result = asyncio.run(sync_locations(dry_run=args.dry_run))
    except (LocationConfigError, DatabaseSchemaError, LocationSyncError) as exc:
        parser.error(str(exc))

    action = "Would add" if result.dry_run else "Added"
    print(f"{action}: {', '.join(result.added) or 'none'}")
    action = "Would update" if result.dry_run else "Updated"
    print(f"{action}: {', '.join(result.updated) or 'none'}")
    print(f"Unchanged: {', '.join(result.unchanged) or 'none'}")
    print(
        "Missing from configuration (retained): "
        f"{', '.join(result.missing_from_config) or 'none'}"
    )


if __name__ == "__main__":
    main()
