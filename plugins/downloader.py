"""
plugins/downloader.py — Download media from Telegram.

Comandos:
  .get         — Reply to a media message to download it and send it here.
                 Also accepts .get <url_t.me> to download from another chat.
  .batch <url> <end_id>
               — Download messages from the URL's msg_id through end_id (max 50).

La descarga solo funciona cuando Telegram permite acceder al contenido.
Los mensajes con protección de contenido pueden estar restringidos por Telegram.
"""
import asyncio
import shutil
import time
import logging
from pathlib import Path

from pyrogram import filters, raw
from pyrogram.errors import FloodWait, ChannelPrivate, PeerIdInvalid, RPCError
from pyrogram.types import Message

from bot import app
from utils.jobs import jobs_job
from utils.status import update_status
from utils.resource_monitor import resource_line
from config import Config
from utils.progress import progress_cb, fmt_bytes, fmt_eta, make_bar
from utils.helpers import (
    parse_tg_url, get_media_info, safe_filename, unique_path, first_url
)
from utils.p3_policy import is_telegram_content_protected
from utils.cancel_state import (
    start_phase, set_phase, get_phase, is_cancelled,
    request_cancel, clear as clear_cancel,
    OperationCancelled,
)

logger = logging.getLogger(__name__)


def _delete_later(message, delay=8):
    """Delete transient notices without holding the single job worker."""
    async def _cleanup():
        await asyncio.sleep(delay)
        try:
            await message.delete()
        except Exception:
            pass
    asyncio.create_task(_cleanup())


def _log_unrecognized_media(msg: Message) -> None:
    """Log media structure without recording message text, captions, or file contents."""
    raw_media = getattr(msg, "media", None)
    entities = getattr(msg, "caption_entities", None) or []
    flags = {
        "document": bool(getattr(msg, "document", None)),
        "video": bool(getattr(msg, "video", None)),
        "audio": bool(getattr(msg, "audio", None)),
        "photo": bool(getattr(msg, "photo", None)),
        "voice": bool(getattr(msg, "voice", None)),
        "video_note": bool(getattr(msg, "video_note", None)),
        "animation": bool(getattr(msg, "animation", None)),
        "sticker": bool(getattr(msg, "sticker", None)),
    }
    logger.warning(
        "get: unrecognized media; chat_id=%s message_id=%s "
        "message_type=%s media_type=%s media_group=%s flags=%s caption_entity_types=%s",
        getattr(getattr(msg, "chat", None), "id", None),
        getattr(msg, "id", None),
        type(msg).__name__,
        type(raw_media).__name__ if raw_media is not None else None,
        bool(getattr(msg, "media_group_id", None)),
        flags,
        [type(entity).__name__ for entity in entities],
    )


def _log_media_group_items(group, chat_id: int, requested_message_id: int) -> None:
    """Log safe structural metadata for each message returned by get_media_group."""
    for index, item in enumerate(group or [], start=1):
        if item is None:
            logger.warning(
                "get: album item structure; chat_id=%s requested_message_id=%s "
                "item_index=%s item_is_none=True",
                chat_id, requested_message_id, index,
            )
            continue

        raw_media = getattr(item, "media", None)
        flags = {
            "document": bool(getattr(item, "document", None)),
            "video": bool(getattr(item, "video", None)),
            "audio": bool(getattr(item, "audio", None)),
            "photo": bool(getattr(item, "photo", None)),
            "voice": bool(getattr(item, "voice", None)),
            "video_note": bool(getattr(item, "video_note", None)),
            "animation": bool(getattr(item, "animation", None)),
            "sticker": bool(getattr(item, "sticker", None)),
        }
        # Record attribute names only; never log message text, captions, or values.
        try:
            object_fields = sorted(vars(item).keys())
        except TypeError:
            object_fields = []
        chat = getattr(item, "chat", None)
        logger.warning(
            "get: album item structure; chat_id=%s requested_message_id=%s "
            "item_index=%s item_message_id=%s item_type=%s empty=%s service=%s "
            "media_type=%s media_group=%s protected=%s chat_type=%s "
            "from_user_present=%s sender_chat_present=%s forwarded=%s "
            "reply_to_present=%s object_fields=%s flags=%s",
            chat_id,
            requested_message_id,
            index,
            getattr(item, "id", None),
            type(item).__name__,
            bool(getattr(item, "empty", False)),
            bool(getattr(item, "service", None)),
            type(raw_media).__name__ if raw_media is not None else None,
            bool(getattr(item, "media_group_id", None)),
            bool(getattr(item, "has_protected_content", False)),
            getattr(chat, "type", None),
            bool(getattr(item, "from_user", None)),
            bool(getattr(item, "sender_chat", None)),
            bool(
                getattr(item, "forward_from_chat", None)
                or getattr(item, "forward_from_message_id", None)
                or getattr(item, "forward_date", None)
            ),
            bool(getattr(item, "reply_to_message_id", None)),
            object_fields,
            flags,
        )


async def _log_raw_message_media(client, msg: Message) -> None:
    """Inspect raw Telegram media constructor names without logging private values."""
    chat = getattr(msg, "chat", None)
    chat_id = getattr(chat, "id", None)
    message_id = getattr(msg, "id", None)
    try:
        peer = await client.resolve_peer(chat_id)
        if isinstance(peer, raw.types.InputPeerChannel):
            result = await client.invoke(
                raw.functions.channels.GetMessages(
                    channel=peer,
                    id=[raw.types.InputMessageID(id=message_id)],
                ),
                sleep_threshold=-1,
            )
        else:
            logger.warning(
                "get: raw media diagnostic skipped; chat_id=%s message_id=%s reason=not_channel",
                chat_id, message_id,
            )
            return

        raw_messages = getattr(result, "messages", None) or []
        for index, raw_msg in enumerate(raw_messages, start=1):
            media_obj = getattr(raw_msg, "media", None)
            try:
                media_fields = sorted(vars(media_obj).keys()) if media_obj is not None else []
            except TypeError:
                media_fields = []
            document = getattr(media_obj, "document", None) if media_obj is not None else None
            try:
                document_fields = sorted(vars(document).keys()) if document is not None else []
            except TypeError:
                document_fields = []
            attributes = getattr(document, "attributes", None) or []
            logger.warning(
                "get: raw message media; chat_id=%s requested_message_id=%s "
                "result_index=%s raw_message_type=%s raw_media_type=%s "
                "media_fields=%s document_type=%s document_fields=%s "
                "document_attribute_types=%s",
                chat_id,
                message_id,
                index,
                type(raw_msg).__name__,
                type(media_obj).__name__ if media_obj is not None else None,
                media_fields,
                type(document).__name__ if document is not None else None,
                document_fields,
                [type(attribute).__name__ for attribute in attributes],
            )
        if not raw_messages:
            logger.warning(
                "get: raw media diagnostic returned no messages; chat_id=%s message_id=%s",
                chat_id, message_id,
            )
    except Exception as exc:
        logger.warning(
            "get: raw media diagnostic failed; chat_id=%s message_id=%s error_type=%s",
            chat_id, message_id, type(exc).__name__,
        )


P      = Config.CMD_PREFIX
TEMP   = Path("temp")
MAX_B  = Config.MAX_DL_BYTES
MAX_R  = 500   # máximo mensajes por .batch

TEMP.mkdir(exist_ok=True)


# ══════════════════════════════════════════════════════════════════════════════
# Helpers internos
# ══════════════════════════════════════════════════════════════════════════════

def _initial_status(size: int, fname: str = "") -> str:
    s = fmt_bytes(size) if size else "?"
    bar = make_bar(0)
    resources = resource_line()
    name_line = f"file: `{fname}`\n" if fname else ""

    return (
        f"{name_line}"
        f"{bar}\n"
        f"status: #Download \n"
        f"Size:  {s}\n"
        f"speed: ~ - (ETA: ~ 0:0)\n"
        f"{resources}"
    )


def _upload_status(size: int, fname: str = "") -> str:
    s = fmt_bytes(size)
    bar = make_bar(0)
    resources = resource_line()
    name_line = f"file: `{fname}`\n" if fname else ""

    return (
        f"{name_line}"
        f"{bar}\n"
        f"status: #upload \n"
        f"Size:  {s}\n"
        f"speed: ~ - (ETA: ~ 0:0)\n"
        f"{resources}"
    )

async def _send_media(client, chat_id: int, path: str,
                      media_type: str, caption: str,
                      status_msg, t0: float, 
                      custom_name: str = None,
                      user_id: int = None):
                          
    if user_id and is_cancelled(user_id):
        raise OperationCancelled("Cancelled before upload")
    """Sube archivos a Telegram con miniatura y duración para videos."""
    last = [0.0]

    # añadir el nombre del custom si éxite 
    file_name = custom_name if custom_name else Path(path).name


    def prog_args():
        return dict(
            progress=progress_cb,
            progress_args=(status_msg, t0, last, "Upload", file_name, user_id, client),
        )

    cap = {"caption": caption} if caption else {}
    
    if media_type == "video":
        return await client.send_video(
            chat_id, path, caption=caption or "",
            file_name=file_name, **prog_args()
        )

    if media_type == "audio":
        return await client.send_audio(
            chat_id, path, file_name=file_name, **cap, **prog_args()
        )
    if media_type == "photo":
        return await client.send_photo(chat_id, path, **cap, **prog_args())
    if media_type == "voice":
        return await client.send_voice(chat_id, path, **prog_args())
    if media_type == "video_note":
        return await client.send_video_note(chat_id, path, **prog_args())
    if media_type == "animation":
        return await client.send_animation(chat_id, path, **cap, **prog_args())
    if media_type == "sticker":
        return await client.send_sticker(chat_id, path)
    # default: document (preserves original filename)
    return await client.send_document(
        chat_id, path,
        file_name=file_name,
        **cap, **prog_args()
    )


async def _warm_private_peer(client, chat_id: int) -> bool:
    """Load a private channel peer into Pyrogram's session cache."""
    if not isinstance(chat_id, int) or not str(chat_id).startswith("-100"):
        return True

    async for dialog in client.get_dialogs():
        if dialog.chat.id == chat_id:
            return True
    return False


async def _download_and_send(client, source_msg: Message,
                              dest_chat: int, status_msg: Message,
                              label: str = "",
                              custom_name: str = None):
    """
    Core routine: download media from source_msg, upload to dest_chat.
    Edits status_msg throughout.  Returns True on success.
    """
    if is_telegram_content_protected(source_msg):
        raise PermissionError(
            "Telegram marks this message as protected content. JustaBot will not download or copy it."
        )

    media = get_media_info(source_msg)

    # For a single unprotected media message with no requested rename, ask
    # Telegram to copy it server-side. This avoids downloading and re-uploading
    # the same bytes through the bot container.
    if (
        media
        and not custom_name
        and not getattr(source_msg, "media_group_id", None)
        and not getattr(source_msg, "has_protected_content", False)
    ):
        await status_msg.edit("📤 Copying media directly on Telegram...")
        copied = await client.copy_message(
            dest_chat, source_msg.chat.id, source_msg.id
        )
        if copied is None:
            raise RuntimeError("Telegram did not complete the server-side media copy.")
        await status_msg.edit("✅ Media copied successfully. No local download was needed.")
        _delete_later(status_msg, 8)
        return True

    # A URL may resolve to an album message whose individual media fields are
    # missing. In that case, ask Pyrogram for the complete media group and use
    # a supported media item from the returned messages.
    if not media and getattr(source_msg, "media_group_id", None):
        requested_chat_id = getattr(getattr(source_msg, "chat", None), "id", None)
        requested_message_id = getattr(source_msg, "id", None)
        try:
            group = await client.get_media_group(
                source_msg.chat.id, source_msg.id
            )
            _log_media_group_items(group, requested_chat_id, requested_message_id)
            group_media = [
                (item, get_media_info(item))
                for item in group
                if item and not item.empty
            ]
            # Prefer video when an album contains mixed photos and videos;
            # otherwise use the first supported media item.
            selected = next(
                ((item, info) for item, info in group_media
                 if info and info["type"] == "video"),
                next(((item, info) for item, info in group_media if info), None),
            )
            if selected:
                source_msg, media = selected
                logger.info(
                    "get: recovered album media; chat_id=%s requested_message_id=%s "
                    "selected_message_id=%s media_type=%s album_items=%s",
                    requested_chat_id,
                    requested_message_id,
                    getattr(source_msg, "id", None),
                    media["type"],
                    len(group),
                )
            else:
                await _log_raw_message_media(client, source_msg)
                logger.warning(
                    "get: media group contained no supported media; chat_id=%s "
                    "message_id=%s album_items=%s",
                    requested_chat_id,
                    requested_message_id,
                    len(group),
                )
        except Exception as e:
            logger.warning(
                "get: failed to retrieve media group; chat_id=%s message_id=%s error=%s",
                requested_chat_id,
                requested_message_id,
                type(e).__name__,
            )

    # Respect the configured maximum size when Telegram provides a file size.
    if media and media.get("size", 0) > MAX_B:
        await status_msg.edit(
            f"**File is too large:** `{fmt_bytes(media['size'])}`. "
            f"Configured limit: `{fmt_bytes(MAX_B)}`."
        )
        raise ValueError(f"Media exceeds configured download limit ({fmt_bytes(MAX_B)}).")

    # ── Text-only message ────────────────────────────────────────────────────
    if not media:
        _log_unrecognized_media(source_msg)
        text = source_msg.text or source_msg.caption or "(no content)"
        prefix = f"📝 **{label}**\n\n" if label else "📝 "
        await status_msg.edit(prefix + text)
        return True
        # ── Determinar el nombre del archivo ─────────────────────────────────────
    if custom_name:
        # Usar nombre personalizado
        # Asegurar que tenga la extensión correcta
        original_ext = Path(media["name"]).suffix
        custom_path = Path(custom_name)
        
        # Si el usuario no puso extensión, añadir la original
        if not custom_path.suffix and original_ext:
            fname = f"{custom_name}{original_ext}"
        else:
            fname = custom_name
        
        logger.info(f"Nombre personalizado: {fname}")
    else:
        # Usar nombre original
        fname = media["name"]
    
    fname   = safe_filename(fname)              # ◄── Limpiar caracteres raros
    out_dir = TEMP / str(status_msg.id)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = unique_path(out_dir, fname)
    user_id = client.me.id
    start_phase(user_id, "downloading")

    # ── Show initial download status ─────────────────────────────────────────
    await status_msg.edit(
        _initial_status(media["size"], fname)
    )
        

    t_dl = time.time()
    last_dl = [0.0]

    try:
        # ── Download ─────────────────────────────────────────────────────────
        downloaded = await client.download_media(
            source_msg,
            file_name=str(out_path),
            progress=progress_cb,
            progress_args=(status_msg, t_dl, last_dl, "Download", fname, user_id, client),
        )
        if is_cancelled(user_id):
            raise OperationCancelled("Cancelled after download")

        if is_cancelled(user_id):
            raise OperationCancelled("Download cancelled")
        if not downloaded:
            await status_msg.edit("**download_media returned None**")
            raise RuntimeError("Telegram did not return a downloaded media file.")
            

        dl_path   = Path(downloaded)
        file_size = dl_path.stat().st_size
        caption   = source_msg.caption or ""
        # Preserve the original caption unless a custom video filename was supplied.
        if custom_name and media["type"] == "video":
            caption = fname
        
        set_phase(user_id, "uploading")
        await status_msg.edit(
            _upload_status(file_size, fname)
        )

        t_ul = time.time()

        # #aqui sube el vídeo al caht original del usuario 
        sent = await _send_media(client, dest_chat, str(dl_path),
                                 media["type"], caption, status_msg, t_ul,
                                 custom_name=fname, user_id=user_id)
        if is_cancelled(user_id):
            raise OperationCancelled("Upload cancelled")
        if sent is None:
            raise RuntimeError("Telegram did not return the uploaded message.")

        # ── Fin de subida normal ─────────────────────────────────────────────
        total_s = int(time.time() - t_dl)
        m, s = divmod(total_s, 60)
        time_str = f"{m}m {s:02d}s" if m else f"{s}s"

        await status_msg.edit(
            f"**Completed!**\n\n"
            f"Name: `{dl_path.name}`\n"
            f"**Size:** `{fmt_bytes(file_size)}`\n"
            f"**Total time:** `{time_str}`"
        )
        _delete_later(status_msg, 10)
        return True
        
    except OperationCancelled:
        # #aqui: Aquí decides el mensaje según la fase
        phase = get_phase(user_id)
        if not phase:
            msg = "**Operation cancelled**"
        elif phase == "downloading":
            msg = " **Download cancelled**"
        else:
            msg = "**Upload cancelled**"

        await status_msg.edit(msg)
        _delete_later(status_msg, 2)
    
    except FloodWait as e:
        await status_msg.edit(f" **Flood wait:** wait `{e.value}s` and try again.")
        raise
    except ChannelPrivate:
        await status_msg.edit("**Private channel** — join the channel first, then try again.")
        raise
    except (PeerIdInvalid, ValueError) as e:
        await status_msg.edit(f"**Chat not found:** `{e}`")
        raise
    except RPCError as e:
        await status_msg.edit(f"**Error RPC:** `{e}`")
        raise
    except Exception as e:
        await status_msg.edit(f"**Unexpected error:** `{e}`")
        raise
    finally:
        # The jobs worker owns cancellation-state cleanup. Keep it alive across
        # every item in .batch so .cancel also stops between messages.
        shutil.rmtree(out_dir, ignore_errors=True)


# ══════════════════════════════════════════════════════════════════════════════
# .get
# ══════════════════════════════════════════════════════════════════════════════
@app.on_message(filters.me & filters.command("get", prefixes=P))
@jobs_job("Telegram download")
async def cmd_get(client, msg: Message):
    await msg.delete()

    dest = msg.chat.id
    args = msg.text.split(None, 2)  # .get <url|nombre> [nombre]

    url_arg = None
    custom_name = None

    # ── Parsear argumentos ────────────────────────────────────────────────────
    if len(args) >= 2:
        first_arg = args[1].strip()

        # Si el primer argumento es una URL
        if "t.me" in first_arg or "telegram.me" in first_arg:
            url_arg = first_arg
            # El segundo argumento (si existe) es el nombre personalizado
            if len(args) >= 3:
                custom_name = args[2].strip().strip('"').strip("'")
        else:
            # No es URL → es nombre personalizado (para reply)
            custom_name = first_arg
            if len(args) >= 3:
                # Unir si tiene espacios
                custom_name = f"{args[1].strip()} {args[2].strip()}"

    # ── Resolve source message ────────────────────────────────────────────────
    await update_status(msg, "🔎 Resolving Telegram message", "Checking the link or replied message.")
    source = None

    if url_arg:
        url = first_url(url_arg) or (url_arg if "t.me" in url_arg else None)
        if url:
            try:
                info = parse_tg_url(url)
                if not await _warm_private_peer(client, info["chat_id"]):
                    raise ValueError(
                        "This private channel was not found in the account's dialogs. "
                        "Make sure the userbot account has joined the channel."
                    )
                source = await client.get_messages(info["chat_id"], info["msg_id"])
            except Exception as e:
                note = await client.send_message(dest, f"❌ **Error resolving URL:** `{e}`")
                _delete_later(note, 6)
                raise
        else:
            note = await client.send_message(dest, "❌ Unrecognized URL. Use `https://t.me/...`")
            _delete_later(note, 6)
            return

    elif msg.reply_to_message:
        source = msg.reply_to_message
        if not get_media_info(source):
            text = source.text or source.caption or ""
            url = first_url(text)
            if url:
                try:
                    info = parse_tg_url(url)
                    if not await _warm_private_peer(client, info["chat_id"]):
                        raise ValueError(
                            "This private channel was not found in the account's dialogs. "
                            "Make sure the userbot account has joined the channel."
                        )
                    source = await client.get_messages(info["chat_id"], info["msg_id"])
                except Exception:
                    pass
    else:
        note = await client.send_message(
            dest,
            f"❓ **Usage:**\n"
            f"• Reply to a message with `{P}get`\n"
            f"• `{P}get https://t.me/canal/id`\n"
            f"• `{P}get https://t.me/canal/id nuevo_nombre.mp4`\n"
            f"• Reply to a message and use `{P}get nuevo_nombre.mp4`"
        )
        _delete_later(note, 8)
        return

    if not source or source.empty:
        note = await client.send_message(dest, "❌ **Message not found or empty.**")
        _delete_later(note, 6)
        return

    # Post status message and start
    await update_status(msg, "📥 Preparing Telegram download", "Source message found; checking its media details.")
    status = await client.send_message(dest, "🔍 **Analyzing message...**")
    await _download_and_send(
        client, source, dest, status,
        custom_name=custom_name
    )


# ══════════════════════════════════════════════════════════════════════════════
# .batch <url> <end_msg_id>
# ══════════════════════════════════════════════════════════════════════════════
@app.on_message(filters.me & filters.command("batch", prefixes=P))
@jobs_job("Telegram batch download")
async def cmd_batch(client, msg: Message):
    await msg.delete()
    dest = msg.chat.id
    args = msg.text.split()

    if len(args) < 3:
        note = await client.send_message(
            dest,
            f"❓ **Usage:** `{P}batch https://t.me/canal/start_id end_id`\n"
            f"Maximum {MAX_R} messages per request."
        )
        _delete_later(note, 8)
        return

    url_arg = args[1]
    try:
        end_id = int(args[2])
        info   = parse_tg_url(url_arg)
        if not await _warm_private_peer(client, info["chat_id"]):
            raise ValueError(
                "This private channel was not found in the account's dialogs. "
                "Make sure the userbot account has joined the channel."
            )
    except Exception as e:
        note = await client.send_message(dest, f"❌ **Invalid argument:** `{e}`")
        _delete_later(note, 6)
        return

    start_id = info["msg_id"]
    chat_id  = info["chat_id"]

    if end_id < start_id:
        note = await client.send_message(dest, "❌ **end_id** must be greater than or equal to the URL message ID.")
        _delete_later(note, 6)
        return

    total = min(end_id - start_id + 1, MAX_R)
    ids   = list(range(start_id, start_id + total))

    await update_status(msg, "📥 Starting batch download", f"Preparing {total} Telegram messages.")
    status = await client.send_message(
        dest,
        f"**Batch download**\n\n"
        f"**Messages:** `{total}`\n"
        f"Chat: `{chat_id}`\n"
        f"Starting..."
    )

    ok = err = 0
    user_id = client.me.id
    try:
      for i, mid in enumerate(ids, 1):
        if is_cancelled(user_id):
            raise OperationCancelled("Batch cancelled")
        try:
            source = await client.get_messages(chat_id, mid)
            if source and not source.empty:
                sub = await client.send_message(dest, f"🔍 `[{i}/{total}]` Analyzing message `{mid}`...")
                succeeded = await _download_and_send(
                    client, source, dest, sub, label=f"Message {mid}"
                )
                if is_cancelled(user_id):
                    raise OperationCancelled("Batch cancelled")
                if succeeded:
                    ok += 1
                else:
                    err += 1
            else:
                err += 1
        except OperationCancelled:
            raise
        except Exception as e:
            err += 1
            note = await client.send_message(dest, f"⚠️ `msg {mid}`: `{e}`")
            _delete_later(note, 4)

        # Process the next message immediately; Telegram's own flood-wait
        # responses remain the authoritative rate limiter.

      if is_cancelled(user_id):
          raise OperationCancelled("Batch cancelled")
      await status.edit(
        f"**Batch completed**\n\n"
        f"**OK:** `{ok}`\n"
        f"**Errors:** `{err}`\n"
        f"**Total:** `{total}`"
    )
      _delete_later(status, 15)
    except OperationCancelled:
      await status.edit(f"🛑 **Batch cancelled**\n\n**OK:** `{ok}`\n**Errors:** `{err}`\n**Total:** `{total}`")
