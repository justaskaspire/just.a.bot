from pyrogram import Client
from pyrogram.filters import chat, media, video, photo 
from pyrogram.types import Message
from pyrogram.errors import FloodWait
from bot import app
from config import Config 
import asyncio


# Aquí marcamos el canal o grupo destinatario con su id, o puede ser un user
send_media = -100
# Aquí copia los mensajes .media automáticamente y lo envía a la variable send_media
reply_channel = [
    -100
    -    ]

# Handle para enviar automáticamente cualquier mensaje de multimedia al canal, grupo o usuarios destinatario 
@app.on_message(chat(reply_channel) & media)
async def send_copychanne(client, message):
    try:
        await message.copy(chat_id=send_media)
    except FloodWait as f:
        #Si Telegram pide esperar, esperamos y reintentamos
        await asyncio.sleep(f.value)
        try:
            await message.copy(chat_id=send_media)
        except Exception as e:
            print(f"Error tras flood en {message.id}: {e}")
    except Exception as e:
        print(f"Error al copiar mensaje {message.id}: {e}")

