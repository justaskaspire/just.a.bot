"""Application entry point."""
from bot import app
from plugins.loader import load_plugins

# Import feature modules explicitly so their Telegram handlers register once.
load_plugins()

# The help command is kept separate from feature-plugin loading.
import plugins.hello  # noqa: F401,E402


if __name__ == "__main__":
    from config import Config

    if not Config.API_ID or not Config.API_HASH or not Config.SESSION_STRING:
        raise SystemExit(
            "Missing Telegram credentials. Set API_ID, API_HASH and SESSION_STRING in .env."
        )

    print("Userbot online :D", flush=True)
    app.run()
    print("Userbot stopped by user :[", flush=True)
