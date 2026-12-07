"""Nonblocking cross-process lock for archive/cache writers."""
from contextlib import contextmanager
import os
from pathlib import Path


@contextmanager
def exclusive_file_lock(path, *, forbidden_root=None, allowed_root=None):
    path = Path(path)
    if path.is_symlink():
        raise ValueError("锁文件不得为符号链接")
    resolved_parent = path.parent.resolve()
    resolved_path = path.resolve()
    if forbidden_root is not None:
        forbidden_resolved = Path(forbidden_root).resolve()
        if resolved_parent.is_relative_to(forbidden_resolved) or resolved_path.is_relative_to(forbidden_resolved):
            raise ValueError("禁止在共享公共目录中创建或锁定文件")
    if allowed_root is not None:
        allowed_resolved = Path(allowed_root).resolve()
        if not resolved_parent.is_relative_to(allowed_resolved) or not resolved_path.is_relative_to(allowed_resolved):
            raise ValueError("锁文件路径越界，拒绝通过链接锁定目录外")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise RuntimeError("另一进程正在更新 K 线归档或缓存") from None
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
