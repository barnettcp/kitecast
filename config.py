import os

from dotenv import load_dotenv

load_dotenv()


def _require(name: str) -> str:
    """Return the value of a required environment variable.

    Raises:
        ValueError: If the variable is missing or empty, with a message
            directing the user to populate .env from .env.example.
    """
    value = os.getenv(name)
    if not value:
        raise ValueError(
            f"Missing required environment variable: {name}. "
            f"Copy .env.example to .env and fill in all values."
        )
    return value


DISCORD_TOKEN: str = _require("DISCORD_TOKEN")
SESSION_CHANNEL_ID: int = int(_require("SESSION_CHANNEL_ID"))
GUILD_ID: int = int(_require("GUILD_ID"))
DB_PATH: str = _require("DB_PATH")
LOCATIONS_PATH: str = _require("LOCATIONS_PATH")
