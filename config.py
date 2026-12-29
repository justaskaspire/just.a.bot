import os
from dotenv import load_dotenv

load_dotenv()


class Config:
    API_ID = int(os.environ.get("API_ID", "0"))
    API_HASH = os.environ.get("API_HASH", "")
    SESSION_STRING = os.environ.get("SESSION_STRING", "")
    CMD_PREFIX = os.environ.get("CMD_PREFIX", ".")
    MAX_DL_SIZE_GB = float(os.environ.get("MAX_DL_SIZE_GB", "4"))
    MAX_DL_BYTES = int(MAX_DL_SIZE_GB * 1024 ** 3)

    AUTO_COPY_SOURCE_CHAT_IDS = [
        int(value.strip())
        for value in os.environ.get("AUTO_COPY_SOURCE_CHAT_IDS", "").split(",")
        if value.strip()
    ]
    AUTO_COPY_DEST_CHAT_ID = int(os.environ.get("AUTO_COPY_DEST_CHAT_ID", "0"))
