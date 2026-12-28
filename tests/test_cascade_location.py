import pytest

from services.cascade.location import (
    format_cascade_location,
    get_cascade_location_flag,
)


@pytest.mark.parametrize(
    "location,expected",
    [
        (None, "не указана"),
        ("", "не указана"),
        ("  de  ", "🇩🇪 Германия"),
        ("FI-Финляндия", "🇫🇮 Финляндия"),
        ("GERMANY", "🇩🇪 Германия"),
        ("DE (ГЕРМАНИЯ)", "🇩🇪 Германия"),
        ("USA", "🇺🇸 США"),
        ("United States", "🇺🇸 США"),
        ("unknown-location", "unknown-location"),
        ("Локация по запросу", "Локация по запросу"),
    ],
)
def test_format_cascade_location_preserves_supported_inputs(location, expected):
    assert format_cascade_location(location) == expected


@pytest.mark.parametrize(
    "location,expected",
    [
        ("DE", "🇩🇪"),
        ("FI-Финляндия", "🇫🇮"),
        ("GERMANY", "🇩🇪"),
        ("USA", "🇺🇸"),
        ("", None),
        (None, None),
        ("XX", None),
        ("custom-location", None),
    ],
)
def test_get_cascade_location_flag_returns_only_recognized_flags(location, expected):
    assert get_cascade_location_flag(location) == expected
