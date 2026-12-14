import os
from dotenv import load_dotenv

load_dotenv() # archivo .env

class Config:
    API_ID         = int((os.environ.get("API_ID") or "0").strip() or "0")
    API_HASH       = os.environ.get("API_HASH", "")
    SESSION_STRING = os.environ.get("SESSION_STRING", "")
    CMD_PREFIX     = os.environ.get("CMD_PREFIX", ".")
    BOTKEEP_RAM_LIMIT_BYTES = int((os.environ.get("BOTKEEP_RAM_LIMIT_BYTES") or str(512 * 1024 ** 2)).strip() or str(512 * 1024 ** 2))
    BOTKEEP_STORAGE_LIMIT_BYTES = int((os.environ.get("BOTKEEP_STORAGE_LIMIT_BYTES") or str(1024 ** 3)).strip() or str(1024 ** 3))
    BOTKEEP_STORAGE_RESERVE_BYTES = int((os.environ.get("BOTKEEP_STORAGE_RESERVE_BYTES") or str(150 * 1024 ** 2)).strip() or str(150 * 1024 ** 2))
    # opcional 
    MAX_DL_SIZE_GB = float((os.environ.get("MAX_DL_SIZE_GB") or "4").strip() or "4")
    MAX_DL_BYTES   = int(MAX_DL_SIZE_GB * 1024 ** 3)

    # Optional automatic media-copy configuration (comma-separated chat IDs).
    AUTO_COPY_SOURCE_CHAT_IDS = [
        int(value.strip())
        for value in os.environ.get("AUTO_COPY_SOURCE_CHAT_IDS", "").split(",")
        if value.strip()
    ]
    AUTO_COPY_DEST_CHAT_ID = int((os.environ.get("AUTO_COPY_DEST_CHAT_ID") or "0").strip() or "0")

    # Optional Google Gemini API configuration for the .ai command.
    GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
    GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
