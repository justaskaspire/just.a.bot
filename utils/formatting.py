"""Shared byte-size formatting used by progress and resource displays."""


def fmt_bytes(value: float) -> str:
    value = max(0, float(value))
    if value < 1024:
        return f"{value:.0f} B"
    value /= 1024
    if value < 1024:
        return f"{value:.1f} KB"
    value /= 1024
    if value < 1024:
        return f"{value:.2f} MB"
    value /= 1024
    if value < 1024:
        return f"{value:.2f} GB"
    value /= 1024
    return f"{value:.2f} TB"
