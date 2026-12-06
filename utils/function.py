import os
import logging

logger = logging.getLogger(__name__)
import math
import json
import subprocess
import psutil

def obtener_info_video(video_path):
    """
    #aqui: Obtiene información de streams (video/audio) usando ffprobe.
    #aqui: Retorna dict con 'streams' o {'streams': []} si falla.
    """
    try:
        result = subprocess.run(
            [
                "ffprobe",
                "-v", "error",
                "-print_format", "json",
                "-show_streams",
                str(video_path)
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=15
        )
        if result.returncode != 0 or not result.stdout.strip():
            return {"streams": []}
        return json.loads(result.stdout)
    except Exception as e:
        logger.warning(f"No se pudo obtener info del video: {e}")
        return {"streams": []}


