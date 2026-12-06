import asyncio
from pyrogram import filters
from pyrogram.errors import MessageDeleteForbidden, RPCError
from pyrogram.types import Message

from bot import app
from config import Config

P = Config.CMD_PREFIX

    
# ── .del ──────────────────────────────────────────────────────────────────────
@app.on_message(filters.me & filters.command("del", prefixes=P))
async def cmd_del(client, msg: Message):
    """
    Elimina mensajes de cualquier chat.
    
    Uso:
      .del                            - Elimina el mensaje respondido
      .del <chat_id> <start> <end>    - Elimina rango de mensajes (máx 5,000)
                                        Ej: .del -100123456789 20 30
    """
    args = msg.text.split()
    
    # ── Caso 1: Eliminar mensaje respondido ──────────────────────────────
    if len(args) == 1 and msg.reply_to_message:
        tasks = [msg.delete()]
        tasks.append(msg.reply_to_message.delete())
        await asyncio.gather(*tasks, return_exceptions=True)
        return
    
    # ── Caso 2: Eliminar rango de mensajes por IDs ──────────────────────
    if len(args) >= 4:
        try:
            chat_id = int(args[1])
            start_id = int(args[2])
            end_id = int(args[3])
            
            # Si start > end, intercambiar
            if start_id > end_id:
                start_id, end_id = end_id, start_id
            
            total_mensajes = end_id - start_id + 1
            
            # Limitar a 5,000 mensajes por seguridad
            if total_mensajes > 5000:
                note = await client.send_message(
                    msg.chat.id,
                    f"Límite de **5,000 mensajes** por rango.\n"
                    f"IDs: `{start_id}` → `{end_id}` ({total_mensajes} mensajes)"
                )
                await asyncio.sleep(5)
                await note.delete()
                await msg.delete()
                return
            
            # Obtener lista de IDs
            ids = list(range(start_id, end_id + 1))
            
            # Eliminar mensajes en lotes de 100
            deleted = 0
            note = await client.send_message(
                msg.chat.id,
                f"Eliminando **{total_mensajes}** mensajes...\n"
                f"Rango: `{start_id}` → `{end_id}`"
            )
            
            for i in range(0, len(ids), 100):
                chunk = ids[i:i+100]
                try:
                    await client.delete_messages(chat_id, chunk)
                    deleted += len(chunk)
                    await asyncio.sleep(0.5)
                    
                    # Actualizar progreso cada 500 mensajes
                    if deleted % 500 == 0:
                        await note.edit(
                            f"Eliminando... `{deleted}` / `{total_mensajes}` mensajes\n"
                            f"Progreso: `{deleted/total_mensajes*100:.1f}%`"
                        )
                        
                except Exception as e:
                    await client.send_message(
                        msg.chat.id,
                        f" Error eliminando lote: `{e}`"
                    )
            
            await note.edit(
                f"Eliminados **{deleted}** mensajes\n"
                f"Rango: `{start_id}` → `{end_id}`\n"
                f"Chat: `{chat_id}`"
            )
            await asyncio.sleep(5)
            await note.delete()
            await msg.delete()
            return
            
        except ValueError:
            await msg.edit("❌ IDs inválidos. Usa números. Ej: `.del -100123456789 20 30`")
            await asyncio.sleep(5)
            await msg.delete()
            return
    
    # ── Caso 3: Sin argumentos ni respuesta ──────────────────────────────
    if len(args) == 1 and not msg.reply_to_message:
        help_text = """
**Cómo usar .del:**

**Eliminar mensaje respondido:**
   `.del`

**Eliminar rango de mensajes (máx 5,000):**
   `.del -100123456789 20 30`
   `.del -100123456789 30 20`  (también funciona)

**Cómo obtener el chat_id:**
   `.id`  - Muestra el ID del chat actual
        """
        await msg.edit(help_text)
        await asyncio.sleep(10)
        await msg.delete()
        


# ── .save ─────────────────────────────────────────────────────────────────────
@app.on_message(filters.me & filters.command("save", prefixes=P))
async def cmd_save(client, msg: Message):
    await msg.delete()

    if not msg.reply_to_message:
        note = await client.send_message(msg.chat.id, "❓ Responde a un mensaje para guardarlo.")
        await asyncio.sleep(5)
        await note.delete()
        return

    r = msg.reply_to_message
    me = await client.get_me()

    try:
        await client.forward_messages("me", msg.chat.id, r.id)
        note = await client.send_message(msg.chat.id, "**Guardado** en Mensajes Guardados.")
    except Exception as e:
        # If forward is blocked, copy as document/photo/text
        try:
            if r.media:
                await client.copy_message("me", msg.chat.id, r.id)
            else:
                text = r.text or r.caption or "(mensaje vacío)"
                from_user = r.from_user
                name = (from_user.first_name or "?") if from_user else "Canal"
                header = f"Guardado de **{name}** en `{msg.chat.title or 'chat privado'}`\n\n"
                await client.send_message("me", header + text)
            note = await client.send_message(msg.chat.id, "**Copiado** a Mensajes Guardados.")
        except Exception as e2:
            note = await client.send_message(msg.chat.id, f"Error: `{e2}`")

    await asyncio.sleep(5)
    await note.delete()


# ── .pin ──────────────────────────────────────────────────────────────────────
@app.on_message(filters.me & filters.command("pin", prefixes=P))
async def cmd_pin(client, msg: Message):
    await msg.delete()
    if not msg.reply_to_message:
        return
    try:
        await msg.reply_to_message.pin(disable_notification=False)
        note = await client.send_message(msg.chat.id, "**Mensaje fijado.**")
        await asyncio.sleep(4)
        await note.delete()
    except RPCError as e:
        note = await client.send_message(msg.chat.id, f"❌ `{e}`")
        await asyncio.sleep(5)
        await note.delete()


# ── .unpin ────────────────────────────────────────────────────────────────────
@app.on_message(filters.me & filters.command("unpin", prefixes=P))
async def cmd_unpin(client, msg: Message):
    await msg.delete()
    if not msg.reply_to_message:
        try:
            await client.unpin_all_chat_messages(msg.chat.id)
            note = await client.send_message(msg.chat.id, " **Todos los mensajes desfijados.**")
        except RPCError as e:
            note = await client.send_message(msg.chat.id, f"❌ `{e}`")
    else:
        try:
            await client.unpin_chat_message(msg.chat.id, msg.reply_to_message.id)
            note = await client.send_message(msg.chat.id, " **Mensaje desfijado.**")
        except RPCError as e:
            note = await client.send_message(msg.chat.id, f"❌ `{e}`")
    await asyncio.sleep(4)
    await note.delete()




