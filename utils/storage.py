"""Shared filesystem usage helpers for storage reporting.

Counts regular files without following symlinks and avoids double-counting hard
links. The caller decides whether/how to cache the result.
"""
import os
from pathlib import Path


def directory_usage(directory: Path):
    """Return (bytes_used, file_count) below directory."""
    total = count = 0
    seen_inodes = set()
    for root, dirs, files in os.walk(directory, followlinks=False):
        dirs[:] = [
            name for name in dirs
            if not (Path(root) / name).is_symlink()
        ]
        for name in files:
            path = Path(root) / name
            try:
                if path.is_symlink() or not path.is_file():
                    continue
                stat = path.stat()
                inode_key = (stat.st_dev, stat.st_ino)
                if inode_key in seen_inodes:
                    continue
                seen_inodes.add(inode_key)
                total += stat.st_size
                count += 1
            except OSError:
                continue
    return total, count
