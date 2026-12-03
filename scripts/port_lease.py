"""Cooperative, process-scoped ownership of a local CAN interface."""
import fcntl
import os
from pathlib import Path
import re
import tempfile


class PortLease:
    def __init__(self, port: str):
        if not re.fullmatch(r'[a-zA-Z0-9_-]{1,15}', port):
            raise ValueError('CAN 接口名称无效')
        directory = Path(tempfile.gettempdir()) / f'piper-control-{os.getuid()}'
        directory.mkdir(mode=0o700, exist_ok=True)
        if directory.is_symlink() or directory.stat().st_uid != os.getuid():
            raise OSError('CAN 占用锁目录不属于当前用户')
        self.fd = os.open(directory / f'{port}.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            os.close(self.fd)
            self.fd = None
            raise OSError(f'{port} 已被另一个控制台或转发窗口占用，请先关闭对应连接') from exc

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None
