import asyncio
import fcntl
import json
import os
import pty
import signal
import struct
import subprocess
import termios
from typing import Any, Dict, Optional


class PtySession:
    """
    Manage a single pseudo-terminal (PTY) session backed by a shell process.

    WebSocket <-> PTY bridge protocol (JSON):
    - Client -> Server:
        {"type":"input","data":"..."}          : write bytes to PTY
        {"type":"resize","cols":80,"rows":24} : update window size
    - Server -> Client:
        {"type":"output","data":"..."}        : terminal output (decoded as UTF-8)
        {"type":"error","data":"..."}         : non-fatal error message
    """

    def __init__(self, shell: str, cols: int = 80, rows: int = 24):
        self.shell = shell
        self.cols = cols
        self.rows = rows

        self.master_fd: Optional[int] = None
        self.slave_fd: Optional[int] = None
        self.process: Optional[subprocess.Popen] = None
        self.pid: Optional[int] = None

        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._queue: Optional["asyncio.Queue[Optional[bytes]]"] = None
        self._reader_attached = False
        self._closed = False

    def _resolve_shell_path(self) -> str:
        # Keep it intentionally small/explicit for safety.
        if self.shell == "zsh":
            return "/bin/zsh"
        if self.shell == "bash":
            return "/bin/bash"
        return "/bin/zsh"

    def _set_winsize(self, rows: int, cols: int) -> None:
        if self.slave_fd is None:
            return
        packed = struct.pack("HHHH", rows, cols, 0, 0)
        fcntl.ioctl(self.slave_fd, termios.TIOCSWINSZ, packed)

    def _spawn_process(self) -> None:
        shell_path = self._resolve_shell_path()
        if self.slave_fd is None:
            raise RuntimeError("PTY slave fd is not initialized")

        env = dict(os.environ)
        env.setdefault("TERM", "xterm-256color")

        # Create a new process group so we can kill the whole group on close.
        self.process = subprocess.Popen(
            [shell_path],
            stdin=self.slave_fd,
            stdout=self.slave_fd,
            stderr=self.slave_fd,
            preexec_fn=os.setsid,
            close_fds=True,
            env=env,
        )
        self.pid = self.process.pid

    def _on_readable(self) -> None:
        if self._closed or self.master_fd is None or self._queue is None:
            return

        try:
            data = os.read(self.master_fd, 8192)
        except BlockingIOError:
            return
        except OSError:
            data = b""

        if data:
            self._queue.put_nowait(data)
            return

        # EOF / PTY closed.
        self._closed = True
        try:
            self._queue.put_nowait(None)
        except asyncio.QueueFull:
            pass
        if self._loop is not None and self._reader_attached:
            try:
                self._loop.remove_reader(self.master_fd)
            except Exception:
                pass

    async def start(self) -> None:
        if self.master_fd is not None:
            return

        loop = asyncio.get_running_loop()
        self._loop = loop
        self._queue = asyncio.Queue()

        master_fd, slave_fd = pty.openpty()
        self.master_fd = master_fd
        self.slave_fd = slave_fd

        # Use non-blocking reads with loop.add_reader.
        flags = fcntl.fcntl(self.master_fd, fcntl.F_GETFL)
        fcntl.fcntl(self.master_fd, fcntl.F_SETFL, flags | os.O_NONBLOCK)

        self._set_winsize(self.rows, self.cols)
        self._spawn_process()

        loop.add_reader(self.master_fd, self._on_readable)
        self._reader_attached = True

    async def send_output(self, websocket: Any) -> None:
        # websocket.send_text(...) is async; read loop runs via add_reader callback.
        if self._queue is None:
            return

        while True:
            item = await self._queue.get()
            if item is None:
                break

            text = item.decode("utf-8", errors="replace")
            payload = {"type": "output", "data": text}
            try:
                await websocket.send_text(json.dumps(payload, ensure_ascii=False))
            except Exception:
                break

    def _write_input(self, data: str) -> None:
        if self.master_fd is None:
            return
        raw = data.encode("utf-8", errors="ignore")
        if not raw:
            return
        try:
            os.write(self.master_fd, raw)
        except OSError:
            # PTY may already be closed.
            return

    async def handle_message(self, text: str) -> None:
        if self._closed:
            return

        msg: Dict[str, Any]
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                msg = parsed
            else:
                # Non-dict payload: treat as input.
                self._write_input(text)
                return
        except json.JSONDecodeError:
            # If the client doesn't send JSON, treat the whole message as input.
            self._write_input(text)
            return

        msg_type = msg.get("type")
        if msg_type == "input":
            data = msg.get("data", "")
            if isinstance(data, str):
                self._write_input(data)
            return

        if msg_type == "resize":
            cols = msg.get("cols", self.cols)
            rows = msg.get("rows", self.rows)
            try:
                cols_i = int(cols)
                rows_i = int(rows)
                if cols_i > 0 and rows_i > 0:
                    self.cols = cols_i
                    self.rows = rows_i
                    self._set_winsize(rows_i, cols_i)
            except (TypeError, ValueError):
                # Ignore invalid resize payloads.
                pass
            return

    async def close(self) -> None:
        if self._closed:
            # Still try to cleanup fds/process.
            self._closed = True

        if self._loop is not None and self._reader_attached and self.master_fd is not None:
            try:
                self._loop.remove_reader(self.master_fd)
            except Exception:
                pass
            self._reader_attached = False

        # Stop the child process group.
        if self.pid is not None:
            try:
                os.killpg(self.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            except Exception:
                pass

        await asyncio.sleep(0.1)

        if self.pid is not None:
            try:
                os.killpg(self.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            except Exception:
                pass

        # Close fds.
        if self.master_fd is not None:
            try:
                os.close(self.master_fd)
            except Exception:
                pass
            self.master_fd = None

        if self.slave_fd is not None:
            try:
                os.close(self.slave_fd)
            except Exception:
                pass
            self.slave_fd = None

        self._closed = True

        if self._queue is not None:
            try:
                self._queue.put_nowait(None)
            except Exception:
                pass

