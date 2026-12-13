"""Load and validate community location configuration."""

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

SUPPORTED_LOCATION_SCHEMA_VERSION = 2
MAX_DISCORD_SELECT_OPTIONS = 25
SKILL_LEVELS = {"beginner", "independent", "advanced"}
WATER_TYPES = {"salt", "fresh"}

_ROOT_FIELDS = {"version", "locations"}
_LOCATION_FIELDS = {
    "id",
    "name",
    "latitude",
    "longitude",
    "state",
    "region",
    "skill_level",
    "water_type",
    "active",
}


class LocationConfigError(ValueError):
    """Raised when the configured location file is invalid."""


@dataclass(frozen=True)
class Location:
    """A validated location from the community configuration."""

    id: str
    name: str
    latitude: float
    longitude: float
    state: str
    region: str
    skill_level: str
    water_type: str
    active: bool

    def as_dict(self) -> dict[str, Any]:
        """Return a plain dictionary suitable for database operations."""
        return asdict(self)


def load_locations(path: str | Path, *, active_only: bool = False) -> list[Location]:
    """Load and validate locations from a versioned JSON file.

    Args:
        path: Path to the community location configuration.
        active_only: Return only locations whose ``active`` value is true.

    Raises:
        LocationConfigError: If the file cannot be read or its contents are
            not a valid supported location configuration.
    """
    config_path = Path(path)
    try:
        raw = config_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise LocationConfigError(
            f"Cannot read locations file '{config_path}': {exc}"
        ) from exc

    try:
        document = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise LocationConfigError(
            f"Invalid JSON in locations file '{config_path}' at "
            f"line {exc.lineno}, column {exc.colno}: {exc.msg}"
        ) from exc

    if not isinstance(document, dict):
        raise LocationConfigError("Locations configuration must be a JSON object")

    _reject_unknown_fields(document, _ROOT_FIELDS, "configuration root")

    version = _required(document, "version", "configuration root")
    if version != SUPPORTED_LOCATION_SCHEMA_VERSION:
        raise LocationConfigError(
            f"Unsupported locations schema version {version!r}; "
            f"expected {SUPPORTED_LOCATION_SCHEMA_VERSION}"
        )

    records = _required(document, "locations", "configuration root")
    if not isinstance(records, list):
        raise LocationConfigError("Field 'locations' must be an array")
    if not records:
        raise LocationConfigError("Field 'locations' must contain at least one location")

    locations = [
        _parse_location(record, index) for index, record in enumerate(records)
    ]
    _validate_unique(locations, "id")
    _validate_unique(locations, "name")

    active_count = sum(location.active for location in locations)
    if active_count > MAX_DISCORD_SELECT_OPTIONS:
        raise LocationConfigError(
            f"Found {active_count} active locations; Discord supports at most "
            f"{MAX_DISCORD_SELECT_OPTIONS} options in one select menu"
        )

    if active_only:
        return [location for location in locations if location.active]
    return locations


def _parse_location(record: Any, index: int) -> Location:
    context = f"locations[{index}]"
    if not isinstance(record, dict):
        raise LocationConfigError(f"{context} must be an object")

    _reject_unknown_fields(record, _LOCATION_FIELDS, context)

    location_id = _required_text(record, "id", context)
    name = _required_text(record, "name", context)
    state = _required_text(record, "state", context).upper()
    if len(state) != 2 or not state.isalpha():
        raise LocationConfigError(f"{context}.state must be a two-letter code")
    region = _required_text(record, "region", context)
    skill_level = _required_text(record, "skill_level", context).lower()
    if skill_level not in SKILL_LEVELS:
        raise LocationConfigError(
            f"{context}.skill_level must be one of: "
            f"{', '.join(sorted(SKILL_LEVELS))}"
        )
    water_type = _required_text(record, "water_type", context).lower()
    if water_type not in WATER_TYPES:
        raise LocationConfigError(
            f"{context}.water_type must be one of: "
            f"{', '.join(sorted(WATER_TYPES))}"
        )

    active = _required(record, "active", context)
    if not isinstance(active, bool):
        raise LocationConfigError(f"{context}.active must be a boolean")

    latitude = _required_coordinate(record, "latitude", -90, 90, context)
    longitude = _required_coordinate(record, "longitude", -180, 180, context)

    return Location(
        id=location_id,
        name=name,
        latitude=latitude,
        longitude=longitude,
        state=state,
        region=region,
        skill_level=skill_level,
        water_type=water_type,
        active=active,
    )


def _reject_unknown_fields(
    value: dict[str, Any], allowed: set[str], context: str
) -> None:
    unknown = sorted(set(value) - allowed)
    if unknown:
        fields = ", ".join(repr(field) for field in unknown)
        raise LocationConfigError(f"{context} contains unknown field(s): {fields}")


def _required(value: dict[str, Any], field: str, context: str) -> Any:
    if field not in value:
        raise LocationConfigError(f"{context} is missing required field '{field}'")
    return value[field]


def _required_text(value: dict[str, Any], field: str, context: str) -> str:
    result = _required(value, field, context)
    if not isinstance(result, str) or not result.strip():
        raise LocationConfigError(f"{context}.{field} must be a non-empty string")
    return result.strip()


def _required_coordinate(
    value: dict[str, Any],
    field: str,
    minimum: float,
    maximum: float,
    context: str,
) -> float:
    coordinate = _required(value, field, context)
    if isinstance(coordinate, bool) or not isinstance(coordinate, (int, float)):
        raise LocationConfigError(f"{context}.{field} must be a number")
    if not minimum <= coordinate <= maximum:
        raise LocationConfigError(
            f"{context}.{field} must be between {minimum} and {maximum}"
        )
    return float(coordinate)


def _validate_unique(locations: list[Location], field: str) -> None:
    seen: set[str] = set()
    for index, location in enumerate(locations):
        value = getattr(location, field)
        if value in seen:
            raise LocationConfigError(
                f"locations[{index}].{field} duplicates {value!r}"
            )
        seen.add(value)
