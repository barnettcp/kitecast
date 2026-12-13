"""Tests for the versioned community location configuration."""

import json

import pytest

from locations import LocationConfigError, load_locations


def _location(**overrides):
    location = {
        "id": "example-point",
        "name": "Example Point",
        "latitude": 48.1234,
        "longitude": -122.1234,
        "state": "WA",
        "region": "Example Region",
        "skill_level": "beginner",
        "water_type": "salt",
        "active": True,
    }
    location.update(overrides)
    return location


def _write_config(tmp_path, locations=None, **overrides):
    document = {
        "version": 2,
        "locations": [_location()] if locations is None else locations,
    }
    document.update(overrides)
    path = tmp_path / ".locations.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def test_load_locations_returns_validated_records(tmp_path):
    locations = load_locations(_write_config(tmp_path))

    assert len(locations) == 1
    assert locations[0].id == "example-point"
    assert locations[0].latitude == 48.1234
    assert locations[0].active is True


def test_active_only_filters_inactive_locations(tmp_path):
    path = _write_config(
        tmp_path,
        locations=[
            _location(),
            _location(
                id="closed-point",
                name="Closed Point",
                active=False,
            ),
        ],
    )

    assert [location.id for location in load_locations(path, active_only=True)] == [
        "example-point"
    ]


def test_missing_file_has_actionable_error(tmp_path):
    missing = tmp_path / "missing.json"

    with pytest.raises(LocationConfigError, match="Cannot read locations file"):
        load_locations(missing)


def test_malformed_json_reports_line_and_column(tmp_path):
    path = tmp_path / ".locations.json"
    path.write_text('{"version": 1,}', encoding="utf-8")

    with pytest.raises(LocationConfigError, match=r"line \d+, column \d+"):
        load_locations(path)


@pytest.mark.parametrize(
    ("locations", "message"),
    [
        (
            [_location(), _location(name="Second Name")],
            "duplicates 'example-point'",
        ),
        (
            [_location(), _location(id="second-point")],
            "duplicates 'Example Point'",
        ),
    ],
)
def test_duplicate_identity_fields_are_rejected(tmp_path, locations, message):
    with pytest.raises(LocationConfigError, match=message):
        load_locations(_write_config(tmp_path, locations=locations))


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"id": " "}, "id must be a non-empty string"),
        ({"latitude": 91}, "latitude must be between"),
        ({"longitude": -181}, "longitude must be between"),
        ({"active": "yes"}, "active must be a boolean"),
        ({"state": "Washington"}, "state must be a two-letter code"),
        ({"skill_level": "expert"}, "skill_level must be one of"),
        ({"water_type": "brackish"}, "water_type must be one of"),
    ],
)
def test_invalid_location_fields_are_rejected(tmp_path, overrides, message):
    with pytest.raises(LocationConfigError, match=message):
        load_locations(_write_config(tmp_path, locations=[_location(**overrides)]))


def test_coordinates_are_required(tmp_path):
    with pytest.raises(LocationConfigError, match="longitude must be a number"):
        load_locations(_write_config(tmp_path, locations=[_location(longitude=None)]))


def test_unsupported_schema_version_is_rejected(tmp_path):
    with pytest.raises(LocationConfigError, match="Unsupported locations schema"):
        load_locations(_write_config(tmp_path, version=1))


def test_unknown_fields_are_rejected(tmp_path):
    with pytest.raises(LocationConfigError, match="unknown field"):
        load_locations(
            _write_config(
                tmp_path,
                locations=[_location(noaa_station_id="9440000")],
            )
        )


def test_more_than_twenty_five_active_locations_are_rejected(tmp_path):
    locations = [
        _location(id=f"point-{index}", name=f"Point {index}") for index in range(26)
    ]

    with pytest.raises(LocationConfigError, match="at most 25"):
        load_locations(_write_config(tmp_path, locations=locations))
