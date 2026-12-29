"""Utility command handlers."""
from pyrogram import filters
from pyrogram.types import Message

from bot import app
from config import Config
from utils.message_cleanup import schedule_message_delete

P = Config.CMD_PREFIX
