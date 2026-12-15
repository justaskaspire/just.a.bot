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


def directory_usage_with_subtree(directory: Path, subtree: Path):
    """Return app totals and subtree totals from one filesystem traversal.

    The first pair is (all_bytes, all_files); the second is
    (subtree_bytes, subtree_files). Symlinks are ignored and hard links are
    counted once in the app total.
    """
    directory = Path(directory)
    subtree = Path(subtree)
    total = count = subtree_total = subtree_count = 0
    seen_inodes = set()
    seen_subtree_inodes = set()

    for root, dirs, files in os.walk(directory, followlinks=False):
        current_dir = Path(root)
        in_subtree = current_dir == subtree or subtree in current_dir.parents
        dirs[:] = [
            name for name in dirs
            if not (current_dir / name).is_symlink()
        ]
        for name in files:
            path = current_dir / name
            try:
                if path.is_symlink() or not path.is_file():
                    continue
                stat = path.stat()
                inode_key = (stat.st_dev, stat.st_ino)

                if inode_key not in seen_inodes:
                    seen_inodes.add(inode_key)
                    total += stat.st_size
                    count += 1

                if in_subtree and inode_key not in seen_subtree_inodes:
                    seen_subtree_inodes.add(inode_key)
                    subtree_total += stat.st_size
                    subtree_count += 1
            except OSError:
                continue

    return (total, count), (subtree_total, subtree_count)
