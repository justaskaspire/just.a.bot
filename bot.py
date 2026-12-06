from pyrogram import Client
from config import Config

app = Client(
    name="userbot",
    api_id=Config.API_ID,
    api_hash=Config.API_HASH,
    session_string=Config.SESSION_STRING,
    in_memory=True,      # no .session file on disk
    sleep_threshold=60
)
