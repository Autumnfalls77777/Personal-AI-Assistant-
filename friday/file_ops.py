"""Safe local file operations routed through centralized safety policy."""

from __future__ import annotations

import asyncio
import shutil
from pathlib import Path

from friday.safety import is_safe_path, safety_explanation


async def create_folder(path: str) -> str:
    target = Path(path).expanduser()
    if not is_safe_path(target.parent):
        return safety_explanation(target.parent)
    await asyncio.to_thread(target.mkdir, parents=True, exist_ok=True)
    return f"Created folder: {target}"


async def copy_path(source: str, destination: str) -> str:
    src = Path(source).expanduser()
    dst = Path(destination).expanduser()
    if not is_safe_path(src) or not is_safe_path(dst.parent):
        return f"Blocked unsafe copy. {safety_explanation(src)} {safety_explanation(dst.parent)}"
    if src.is_dir():
        await asyncio.to_thread(shutil.copytree, src, dst, dirs_exist_ok=True)
    else:
        await asyncio.to_thread(shutil.copy2, src, dst)
    return f"Copied {src.name} to {dst}."


async def move_path(source: str, destination: str) -> str:
    src = Path(source).expanduser()
    dst = Path(destination).expanduser()
    if not is_safe_path(src) or not is_safe_path(dst.parent):
        return f"Blocked unsafe move. {safety_explanation(src)} {safety_explanation(dst.parent)}"
    await asyncio.to_thread(shutil.move, str(src), str(dst))
    return f"Moved {src.name} to {dst}."


async def rename_path(source: str, new_name: str) -> str:
    src = Path(source).expanduser()
    if not is_safe_path(src):
        return safety_explanation(src)
    dst = src.with_name(new_name)
    if not is_safe_path(dst.parent):
        return safety_explanation(dst.parent)
    await asyncio.to_thread(src.rename, dst)
    return f"Renamed {src.name} to {dst.name}."


async def recycle_or_delete(path: str) -> str:
    target = Path(path).expanduser()
    if not is_safe_path(target):
        return safety_explanation(target)
    try:
        import send2trash
    except ImportError:
        if target.is_dir():
            await asyncio.to_thread(shutil.rmtree, target)
        else:
            await asyncio.to_thread(target.unlink)
        return f"Deleted {target.name}. Install send2trash for recycle-bin support."

    await asyncio.to_thread(send2trash.send2trash, str(target))
    return f"Moved {target.name} to the recycle bin."
