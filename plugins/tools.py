"""
plugins/tools.py — Herramientas varias.

Comandos:
   .tts <lang> <texto>    — Texto a voz (usa gTTS)
"""
import asyncio
import io
import os
import sys
import time
import traceback
from contextlib import redirect_stdout
from datetime import datetime, timezone

import aiohttp
from pyrogram import filters
from pyrogram.types import Message

from bot import app
from config import Config
from utils.helpers import run_cmd
from utils.cancel_state import request_cancel, get_phase


P = Config.CMD_PREFIX


async def _respond(client, chat_id: int, text: str, delay: int = 8):
    m = await client.send_message(chat_id, text)
    await asyncio.sleep(delay)
    await m.delete()




# ── .tts ──────────────────────────────────────────────────────────────────────
@app.on_message(filters.me & filters.command("tts", prefixes=P))
async def cmd_tts(client, msg: Message):
    args = msg.text.split(None, 2)
    await msg.delete()

    if len(args) < 3 and not msg.reply_to_message:
        await _respond(client, msg.chat.id, f"❓ Uso: `{P}tts <lang> <texto>`")
        return

    lang = args[1] if len(args) >= 2 else "es"
    if len(args) >= 3:
        text = args[2]
    elif msg.reply_to_message:
        text = msg.reply_to_message.text or msg.reply_to_message.caption or ""
        lang = args[1] if len(args) >= 2 else "es"
    else:
        await _respond(client, msg.chat.id, "❌ Texto vacío."); return

    status = await client.send_message(msg.chat.id, "🎙️ Generando voz...")
    try:
        from gtts import gTTS
        tts = gTTS(text=text, lang=lang)
        audio_path = f"temp/tts_{msg.id}.mp3"
        os.makedirs("temp", exist_ok=True)
        tts.save(audio_path)
        await status.delete()
        await client.send_voice(msg.chat.id, audio_path, caption=f"🎙️ TTS `{lang}`")
        os.remove(audio_path)
    except ImportError:
        await status.edit("❌ Instala `gTTS`: `pip install gTTS`")
    except Exception as e:
        await status.edit(f"❌ `{e}`")

#.cancel
@app.on_message(filters.me & filters.command("cancel", prefixes=P))
async def cmd_cancel(client, msg: Message):

    user_id = client.me.id

    # Verificar si existe una operación activa
    if not request_cancel(user_id):
        await msg.edit("**No tienes ninguna operación activa.**")
        await asyncio.sleep(4)

        try:
            await msg.delete()
        except Exception:
            pass

        return
    await msg.delete()

