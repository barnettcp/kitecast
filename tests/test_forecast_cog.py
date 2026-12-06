"""Tests for enabling and disabling the placeholder forecast scheduler."""

from unittest.mock import MagicMock, patch

from cogs.forecast import ForecastCog


def test_forecast_scheduler_starts_when_enabled():
    bot = MagicMock()
    with (
        patch("cogs.forecast.FORECAST_ENABLED", True),
        patch("discord.ext.tasks.Loop.start") as start,
    ):
        ForecastCog(bot)

    start.assert_called_once_with()


def test_forecast_scheduler_stays_stopped_by_default():
    bot = MagicMock()
    with (
        patch("cogs.forecast.FORECAST_ENABLED", False),
        patch("discord.ext.tasks.Loop.start") as start,
    ):
        ForecastCog(bot)

    start.assert_not_called()
