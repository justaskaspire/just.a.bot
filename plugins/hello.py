from pyrogram import filters
from pyrogram.types import Message
from config import Config
from bot import app
from plugins.chat import *
from plugins.copy_ch import *
from plugins.core import *
from plugins.downloader import *
from plugins.Forward import *
from plugins.tools import *

P = Config.CMD_PREFIX

# ── .help ─────────────────────────────────────────────────────────────────────
HELP_TEXT = """
<b>USERBOT  COMMANDS</b>

<b>DOWNLOADING</b> 
`{p}get` — Responde a un msg con media para descargarlo y enviarlo aquí
`{p}get <url>` — Descarga desde un enlace t.me (canales, grupos, temas)
`{p}batch <url> <end_id>` — Descarga un rango de mensajes
`{p}ren <url> <end_id>` — Reenvía mensajes desde el ID del enlace hasta end_id
`{p}renfull <url> <end_id>` — Reenvía INCLUYendo la fuente (cita original)
`{p}cancel` - Cancelar un prosgress de descarga o subida 

**CORE**
`{p}ping` — Latencia
`{p}id` — ID del chat/mensaje/usuario
`{p}info [@user]` — Info de usuario
`{p}status` - estadísticas del vps

**CHAT**
`{p}del` — Elimina el mensaje respondido y otras herramientas 
`{p}save` — Guarda mensaje en Mensajes guardados
`{p}pin` — Fija mensaje respondido
`{p}unpin` — Desfija mensaje respondido


**HERRAMIENTAS**
`{p}tts <idioma> <texto>` — Texto a voz
""".strip()


# Ver commando disponibles para el user bot
@app.on_message(filters.me & filters.command("help", prefixes=P))
async def cmd_help(_, msg: Message):
    await msg.edit(HELP_TEXT.format(p=P))
