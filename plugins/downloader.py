"""
plugins/downloader.py — Descarga de media desde Telegram.

Comandos:
  .get         — Responde a un mensaje con media: lo descarga y envía aquí.
                 También acepta .get <url_t.me> para bajar desde otro chat.
  .batch <url> <end_id>
               — Descarga mensajes desde msg_id del URL hasta end_id (máx 50).

La descarga solo funciona cuando Telegram permite acceder al contenido.
Los mensajes con protección de contenido pueden estar restringidos por Telegram.
"""
import asyncio
import shutil
import time
import subprocess
import os
import math
import json
import logging
import psutil
from pathlib import Path

from pyrogram import filters
from pyrogram.errors import FloodWait, ChannelPrivate, PeerIdInvalid, RPCError
from pyrogram.types import Message

from bot import app
from config import Config
from utils.progress import progress_cb, fmt_bytes, fmt_eta, make_bar, fmt_speed
from utils.helpers import (
    parse_tg_url, get_media_info, safe_filename, unique_path, first_url
)
from utils.function import obtener_info_video
from utils.cancel_state import (
    start_phase, set_phase, get_phase, is_cancelled,
    request_cancel, clear as clear_cancel,
    OperationCancelled,
)

logger = logging.getLogger(__name__)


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
    cpu  = psutil.cpu_percent(interval=None)
    ram  = psutil.virtual_memory()
    disk = psutil.disk_usage("/")
    name_line = f"file: `{fname}`\n" if fname else ""

    return (
        f"{name_line}"
        f"{bar}\n"
        f"status: #Download \n"
        f"Size:  {s}\n"
        f"speed: ~ - (ETA: ~ 0:0)\n"
        f"<blockquote>CPU: {cpu:.1f}% | "
        f"FREE {fmt_bytes(disk.free)} | "
        f"RAM {ram.percent:.1f}%</blockquote>"
    )


def _upload_status(size: int, fname: str = "") -> str:
    s = fmt_bytes(size)
    bar = make_bar(0)
    cpu  = psutil.cpu_percent(interval=None)
    ram  = psutil.virtual_memory()
    disk = psutil.disk_usage("/")
    name_line = f"file: `{fname}`\n" if fname else ""

    return (
        f"{name_line}"
        f"{bar}\n"
        f"status: #upload \n"
        f"Size:  {s}\n"
        f"speed: ~ - (ETA: ~ 0:0)\n"
        f"<blockquote>CPU: {cpu:.1f}% | "
        f"FREE {fmt_bytes(disk.free)} | "
        f"RAM {ram.percent:.1f}%</blockquote>"
    )

def obtener_duracion(video_path):
    """
    Obtiene la duración del video en segundos.
    """
    try:
        result = subprocess.run(
            [
                "ffprobe",
                "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                str(video_path)
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=10
        )

        if not result.stdout.strip():
            return 0

        return int(float(result.stdout.strip()))

    except Exception as e:
        logger.warning(f"No se pudo obtener duración: {e}")
        return 0

def generar_miniatura(video_path, thumb_path="thumb.jpg"):
    """
    Genera miniatura rápida usando fast seek (-ss antes de -i).
    """
    try:
        duracion = obtener_duracion(video_path)

        # Punto seguro: mitad o segundo 1
        tiempo = max(1, duracion // 2) if duracion > 2 else 1

        cmd = [
            "ffmpeg",
            "-ss", str(tiempo),       # FAST SEEK
            "-i", str(video_path),
            "-frames:v", "1",
            "-vf", "scale=320:-2,eq=saturation=1.2:brightness=0.05:contrast=1.1",  # ← Mejorar colores
            "-q:v", "2",  # Mayor calidad 
            "-y", str(thumb_path)
        ]

        subprocess.run(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=15
        )

        if os.path.exists(thumb_path) and os.path.getsize(thumb_path) > 5 * 1024:
            return thumb_path

        return None

    except Exception as e:
        logger.warning(f"No se pudo generar miniatura: {e}")
        return None

def formatear_duracion(segundos):
    """Convierte segundos a formato HH:MM:SS o MM:SS"""
    if segundos <= 0:
        return "0:00"
    horas = segundos // 3600
    minutos = (segundos % 3600) // 60
    segs = segundos % 60
    
    if horas > 0:
        return f"{horas}:{minutos:02d}:{segs:02d}"
    else:
        return f"{minutos}:{segs:02d}"
        
def split_file(video_path: str, chunk_size: int = 2 * 1024**3) -> list:
    
    try:
        file_path = Path(video_path)
        total_size = file_path.stat().st_size

        # #aqui: Si ya cabe, no dividir
        if total_size <= chunk_size:
            return [str(file_path)]

        duracion_total = obtener_duracion(video_path)
        if duracion_total <= 0:
            # #aqui: Si no se pudo obtener duración, no dividir
            logger.warning("No se pudo obtener duración, no se divide")
            return [str(file_path)]

        num_partes = math.ceil(total_size / chunk_size)
        duracion_parte = duracion_total / num_partes

        info = obtener_info_video(video_path)
        total_audio = len([s for s in info["streams"] if s["codec_type"] == "audio"])

        partes = []
        stem = file_path.stem
        suffix = file_path.suffix
        out_dir = file_path.parent

        for i in range(num_partes):
            inicio = i * duracion_parte
            parte_num = i + 1
            parte_name = f"{stem}_part{parte_num}{suffix}"
            parte_path = out_dir / parte_name

            # ═══════════════════════════════════════════════════════
            # #aqui: 1) Intentar cortar SIN recodificar (copy)
            # ═══════════════════════════════════════════════════════
            cmd = [
                "ffmpeg",
                "-ss", str(inicio),
                "-i", str(video_path),
                "-t", str(duracion_parte),
                "-c", "copy",
                "-avoid_negative_ts", "make_zero",
                "-y",
                str(parte_path)
            ]

            exito = False

            try:
                result = subprocess.run(cmd, capture_output=True, timeout=300)

                if result.returncode == 0 and os.path.exists(parte_path):
                    tamaño = os.path.getsize(parte_path)

                    # #aqui: Si la parte no excede el límite (+margen), aceptarla
                    if tamaño <= chunk_size + (50 * 1024**2):
                        partes.append(str(parte_path))
                        logger.info(
                            f"Parte {parte_num}/{num_partes} (copy): {fmt_bytes(tamaño)}"
                        )
                        exito = True
                    else:
                        logger.warning(
                            f"Parte {parte_num} muy grande ({fmt_bytes(tamaño)}), recodificando"
                        )
                        os.remove(parte_path)

            except Exception as e:
                logger.error(f"Error copy parte {parte_num}: {e}")
                if os.path.exists(parte_path):
                    try:
                        os.remove(parte_path)
                    except Exception:
                        pass

            # ═══════════════════════════════════════════════════════
            # #aqui: 2) Si falló, recodificar con libx264
            # ═══════════════════════════════════════════════════════
            if not exito:
                cmd = [
                    "ffmpeg",
                    "-ss", str(inicio),
                    "-i", str(video_path),
                    "-t", str(duracion_parte),
                    "-c:v", "libx264",
                    "-preset", "ultrafast",
                    "-crf", "23",
                    "-c:a", "aac",
                    "-b:a", "128k",
                    "-movflags", "+faststart",
                    "-y",
                    str(parte_path)
                ]

                # #aqui: Si no hay audio, quitar pista de audio
                if total_audio == 0:
                    cmd.extend(["-an"])

                try:
                    result = subprocess.run(cmd, capture_output=True, timeout=3600)

                    if result.returncode == 0 and os.path.exists(parte_path):
                        partes.append(str(parte_path))
                        logger.info(
                            f"Parte {parte_num}/{num_partes} (recode): "
                            f"{fmt_bytes(os.path.getsize(parte_path))}"
                        )
                except Exception as e:
                    logger.error(f"Error recode parte {parte_num}: {e}")

        return partes

    except Exception as e:
        logger.error(f"Error en split_and_reencode: {e}")
        return [str(video_path)]
        
# ═══════════════════════════════════════════════════════════════════
# FUNCIÓN MODIFICADA PARA SUBIR CON MINIATURA Y DURACIÓN
# ═══════════════════════════════════════════════════════════════════

async def _send_media(client, chat_id: int, path: str,
                      media_type: str, caption: str,
                      status_msg, t0: float, 
                      custom_name: str = None,
                      user_id: int = None):
                          
    if user_id and is_cancelled(user_id):
        raise OperationCancelled("Cancelado antes de subir")
    """Sube archivos a Telegram con miniatura y duración para videos."""
    last = [0.0]

    # añadir el nombre del custom si éxite 
    file_name = custom_name if custom_name else Path(path).name


    def prog_args():
        return dict(
            progress=progress_cb,
            progress_args=(status_msg, t0, last, "Upload", file_name, user_id),
        )

    cap = {"caption": caption} if caption else {}
    
    # Añadir duración al caption si existe
    caption_video = custom_name or caption or ""

    # --- Manejo de VIDEOS (con miniatura y duración) ---
    if media_type == "video":
        # Obtener duración y generar miniatura
        duracion = obtener_duracion(path)
        thumb_path = generar_miniatura(path)
        
        
        
        if thumb_path and os.path.exists(thumb_path):
            return await client.send_video(
                chat_id, path, 
                caption=caption_video,
                duration=duracion,
                thumb=thumb_path,
                file_name=file_name, 
                **prog_args()
            )
        else:
            return await client.send_video(
                chat_id, path, 
                caption=caption_video,
                duration=duracion,
                file_name=file_name,
                **prog_args()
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


async def _download_and_send(client, source_msg: Message,
                              dest_chat: int, status_msg: Message,
                              label: str = "",
                              custom_name: str = None):
    """
    Core routine: download media from source_msg, upload to dest_chat.
    Edits status_msg throughout.  Returns True on success.
    """
    media = get_media_info(source_msg)

    # Respect the configured maximum size when Telegram provides a file size.
    if media and media.get("size", 0) > MAX_B:
        await status_msg.edit(
            f"**Archivo demasiado grande:** `{fmt_bytes(media['size'])}`. "
            f"Límite configurado: `{fmt_bytes(MAX_B)}`."
        )
        return False

    # ── Text-only message ────────────────────────────────────────────────────
    if not media:
        text = source_msg.text or source_msg.caption or "(sin contenido)"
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
            progress_args=(status_msg, t_dl, last_dl, "Download", fname, user_id),
        )
        if is_cancelled(user_id):
            raise OperationCancelled("Cancelado tras descarga")

        if not downloaded:
            await status_msg.edit("**download_media devolvió None**")
            return False
            

        dl_path   = Path(downloaded)
        file_size = dl_path.stat().st_size
        caption   = source_msg.caption or ""
        
        SPLIT_LIMIT = 1900 * 1024**2  # 1900 MB

        if file_size > SPLIT_LIMIT:
            await status_msg.edit(
                f"**Archivo grande detectado** (`{fmt_bytes(file_size)}`)\n"
                f"Dividiendo en partes de `{fmt_bytes(SPLIT_LIMIT)}`..."
            )

            parts = split_file(str(dl_path), SPLIT_LIMIT)
            total_parts = len(parts)

            await status_msg.edit(
                f"**Dividido en {total_parts} partes**\n"
                f"Subiendo partes..."
            )

            for idx, part_path in enumerate(parts, 1):
                part_size = Path(part_path).stat().st_size
                part_caption = (
                    f"**Parte {idx}/{total_parts}**\n"
                    f"Size: `{fmt_bytes(part_size)}`\n\n"
                    f"{caption}"
                )

                await status_msg.edit(
                    f"**Subiendo parte {idx}/{total_parts}**\n"
                    f"`{fmt_bytes(part_size)}`\n\n"
                    f"Por favor espera...",
                )
                if is_cancelled(user_id):
                    raise OperationCancelled(f"Cancelado antes de la parte {idx}")


                t_ul = time.time()
                await _send_media(
                    client, dest_chat, part_path,
                    media["type"], part_caption,
                    status_msg, t_ul,
                    user_id=user_id,
                )

                await asyncio.sleep(3)

                try:
                    os.remove(part_path)
                except Exception:
                    pass

            # ── Fin de subida por partes ─────────────────────────────────
            total_s = int(time.time() - t_dl)
            m, s = divmod(total_s, 60)
            time_str = f"{m}m {s:02d}s" if m else f"{s}s"

            await status_msg.edit(
                f"**¡Completado!**\n\n"
                f"Name: `{dl_path.name}`\n"
                f"**Size total:** `{fmt_bytes(file_size)}`\n"
                f"**Partes:** `{total_parts}`\n"
                f"**Time total:** `{time_str}`"
            )
            await asyncio.sleep(12)
            await status_msg.delete()
            return True   # #aqui: IMPORTANTE — salir para NO subir el archivo completo

        set_phase(user_id, "uploading")
        await status_msg.edit(
            _upload_status(file_size, fname)
        )

        t_ul = time.time()

        # #aqui sube el vídeo al caht original del usuario 
        await _send_media(client, dest_chat, str(dl_path),
                          media["type"], caption, status_msg, t_ul,
                          custom_name=fname,
                          user_id=user_id)

        # ── Fin de subida normal ─────────────────────────────────────────────
        total_s = int(time.time() - t_dl)
        m, s = divmod(total_s, 60)
        time_str = f"{m}m {s:02d}s" if m else f"{s}s"

        await status_msg.edit(
            f"**¡Completado!**\n\n"
            f"Name: `{dl_path.name}`\n"
            f"**Size:** `{fmt_bytes(file_size)}`\n"
            f"**Time total:** `{time_str}`"
        )
        await asyncio.sleep(10)
        await status_msg.delete()
        return True
        
    except OperationCancelled:
        # #aqui: Aquí decides el mensaje según la fase
        phase = get_phase(user_id)
        if not phase:
            msg = "**Operación cancelada**"
        elif phase == "downloading":
            msg = " **Descarga cancelada**"
        else:
            msg = "**Subida cancelada**"

        await status_msg.edit(msg)
        await asyncio.sleep(2)
        await status_msg.delete()
    
    except FloodWait as e:
        await status_msg.edit(f" **Flood wait:** espera `{e.value}s` y reintenta.")
        return False
    except ChannelPrivate:
        await status_msg.edit("**Canal privado** — únete primero con /jon y después usame")
        return False
    except (PeerIdInvalid, ValueError) as e:
        await status_msg.edit(f"**Chat no encontrado:** `{e}`")
        return False
    except RPCError as e:
        await status_msg.edit(f"**Error RPC:** `{e}`")
        return False
    except Exception as e:
        await status_msg.edit(f"**Error inesperado:** `{e}`")
        return False
    finally:
        if user_id:
            clear_cancel(user_id)
        shutil.rmtree(out_dir, ignore_errors=True)


# ══════════════════════════════════════════════════════════════════════════════
# .get
# ══════════════════════════════════════════════════════════════════════════════
@app.on_message(filters.me & filters.command("get", prefixes=P))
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
    source = None

    if url_arg:
        url = first_url(url_arg) or (url_arg if "t.me" in url_arg else None)
        if url:
            try:
                info = parse_tg_url(url)
                source = await client.get_messages(info["chat_id"], info["msg_id"])
            except Exception as e:
                note = await client.send_message(dest, f"❌ **Error al resolver URL:** `{e}`")
                await asyncio.sleep(6); await note.delete(); return
        else:
            note = await client.send_message(dest, "❌ URL no reconocida. Usa `https://t.me/...`")
            await asyncio.sleep(6); await note.delete(); return

    elif msg.reply_to_message:
        source = msg.reply_to_message
        if not get_media_info(source):
            text = source.text or source.caption or ""
            url = first_url(text)
            if url:
                try:
                    info = parse_tg_url(url)
                    source = await client.get_messages(info["chat_id"], info["msg_id"])
                except Exception:
                    pass
    else:
        note = await client.send_message(
            dest,
            f"❓ **Uso:**\n"
            f"• Responde a un mensaje con `{P}get`\n"
            f"• `{P}get https://t.me/canal/id`\n"
            f"• `{P}get https://t.me/canal/id nuevo_nombre.mp4`\n"
            f"• Responde y usa `{P}get nuevo_nombre.mp4`"
        )
        await asyncio.sleep(8); await note.delete(); return

    if not source or source.empty:
        note = await client.send_message(dest, "❌ **Mensaje no encontrado o vacío.**")
        await asyncio.sleep(6); await note.delete(); return

    # Post status message and start
    status = await client.send_message(dest, "🔍 **Analizando mensaje...**")
    await _download_and_send(
        client, source, dest, status,
        custom_name=custom_name
    )


# ══════════════════════════════════════════════════════════════════════════════
# .batch <url> <end_msg_id>
# ══════════════════════════════════════════════════════════════════════════════
@app.on_message(filters.me & filters.command("batch", prefixes=P))
async def cmd_batch(client, msg: Message):
    await msg.delete()
    dest = msg.chat.id
    args = msg.text.split()

    if len(args) < 3:
        note = await client.send_message(
            dest,
            f"❓ **Uso:** `{P}batch https://t.me/canal/start_id end_id`\n"
            f"Máximo {MAX_R} mensajes por petición."
        )
        await asyncio.sleep(8); await note.delete(); return

    url_arg = args[1]
    try:
        end_id = int(args[2])
        info   = parse_tg_url(url_arg)
    except Exception as e:
        note = await client.send_message(dest, f"❌ **Argumento inválido:** `{e}`")
        await asyncio.sleep(6); await note.delete(); return

    start_id = info["msg_id"]
    chat_id  = info["chat_id"]

    if end_id < start_id:
        note = await client.send_message(dest, "❌ **end_id** debe ser ≥ al ID del URL.")
        await asyncio.sleep(6); await note.delete(); return

    total = min(end_id - start_id + 1, MAX_R)
    ids   = list(range(start_id, start_id + total))

    status = await client.send_message(
        dest,
        f"**Descarga por lotes**\n\n"
        f"**Mensajes:** `{total}`\n"
        f"Chat: `{chat_id}`\n"
        f"Iniciando..."
    )

    ok = err = 0
    for i, mid in enumerate(ids, 1):
        try:
            source = await client.get_messages(chat_id, mid)
            if source and not source.empty:
                sub = await client.send_message(dest, f"🔍 `[{i}/{total}]` Analizando msg `{mid}`...")
                succeeded = await _download_and_send(
                    client, source, dest, sub, label=f"Mensaje {mid}"
                )
                if succeeded:
                    ok += 1
                else:
                    err += 1
            else:
                err += 1
        except Exception as e:
            err += 1
            note = await client.send_message(dest, f"⚠️ `msg {mid}`: `{e}`")
            await asyncio.sleep(4); await note.delete()

        # Throttle between messages
        if i < total:
            await asyncio.sleep(1.5)

    await status.edit(
        f"**Lote completado**\n\n"
        f"**OK:** `{ok}`\n"
        f"**Errores:** `{err}`\n"
        f"**Total:** `{total}`"
    )
    await asyncio.sleep(15)
    await status.delete()
