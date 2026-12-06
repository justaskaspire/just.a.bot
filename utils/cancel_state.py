"""
utils/cancel_state.py — Estado de cancelación por usuario.

Guarda:
  - Si el usuario pidió cancelar
  - En qué fase está el proceso (downloading / uploading)
"""
from typing import Dict

# #aqui: {user_id: {"cancelled": bool, "phase": "downloading"|"uploading"|None}}
_cancel_state: Dict[int, dict] = {}


def start_phase(user_id: int, phase: str):
    """#aqui: Marca el inicio de una fase (downloading / uploading)"""
    _cancel_state[user_id] = {
        "cancelled": False,
        "phase": phase
    }


def set_phase(user_id: int, phase: str):
    """#aqui: Cambia la fase sin resetear el cancelado"""
    if user_id in _cancel_state:
        _cancel_state[user_id]["phase"] = phase


def request_cancel(user_id: int) -> bool:
    """#aqui: Marca como cancelado. Retorna True si había algo activo"""
    if user_id in _cancel_state:
        _cancel_state[user_id]["cancelled"] = True
        return True
    return False


def is_cancelled(user_id: int) -> bool:
    """#aqui: True si el usuario canceló"""
    return _cancel_state.get(user_id, {}).get("cancelled", False)


def get_phase(user_id: int) -> str:
    """#aqui: Retorna 'downloading', 'uploading' o None"""
    return _cancel_state.get(user_id, {}).get("phase")


def clear(user_id: int):
    """#aqui: Limpia el estado al terminar"""
    _cancel_state.pop(user_id, None)


class OperationCancelled(Exception):
    """#aqui: Excepción para cortar el flujo"""
    pass