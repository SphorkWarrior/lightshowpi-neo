"""
Hardware / Relay Test Mode Manager Service.

Spawns ``py/hardware_controller.py --serve`` on demand when entering test mode
so individual channels and test patterns can be controlled with zero idle memory
overhead when test mode is inactive, while guaranteeing GPIO pins are released on
exit, idle timeout, or API shutdown.
"""

import json
import logging
import os
import subprocess
import sys
import threading
import time
from typing import Callable, List, Optional

from api.core.config import APIConfig
from api.services.lightshow_manager import LightshowManager

log = logging.getLogger(__name__)


class TestModeError(Exception):
    """Base error for test mode operations."""


class TestModeConflict(TestModeError):
    """Raised when test mode conflicts with an active lightshow."""


class TestModeNotActive(TestModeError):
    """Raised when a test command is issued while test mode is inactive."""


class TestModeCommandError(TestModeError):
    """Raised when the test mode controller rejects a command."""


class TestModeManager:
    """Manages an interactive hardware test session."""

    def __init__(
        self,
        config: APIConfig,
        lightshow_manager: LightshowManager,
        popen_factory: Callable[..., subprocess.Popen] = subprocess.Popen,
    ):
        self.config = config
        self.lightshow_manager = lightshow_manager
        self._popen_factory = popen_factory

        self.home = os.getenv("SYNCHRONIZED_LIGHTS_HOME") or os.path.abspath(
            os.path.join(os.path.dirname(__file__), "../..")
        )
        self.script_path = os.path.join(self.home, "py", "hardware_controller.py")

        self._lock = threading.RLock()
        self._process: Optional[subprocess.Popen] = None
        self._channel_count: Optional[int] = None
        self._channels: List[float] = []
        self._entered_by: Optional[str] = None
        self._deadline: Optional[float] = None
        self._timer: Optional[threading.Timer] = None

    @property
    def timeout_seconds(self) -> float:
        minutes = max(1, int(getattr(self.config, "test_mode_timeout_minutes", 5) or 5))
        return float(minutes * 60)

    @property
    def channel_count(self) -> Optional[int]:
        with self._lock:
            return self._channel_count

    def is_active(self) -> bool:
        with self._lock:
            if self._process is None:
                return False
            if self._process.poll() is not None:
                self._cleanup_locked()
                return False
            return True

    def _cancel_timer_locked(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        self._deadline = None

    def _reset_timer_locked(self) -> None:
        self._cancel_timer_locked()
        timeout = self.timeout_seconds
        self._deadline = time.monotonic() + timeout
        timer = threading.Timer(timeout, self._on_timeout)
        timer.daemon = True
        timer.start()
        self._timer = timer

    def _on_timeout(self) -> None:
        log.info("Test mode timed out due to inactivity; exiting automatically")
        try:
            self.exit(reason="idle timeout")
        except Exception as exc:
            log.error("Error during test mode timeout cleanup: %s", exc)

    def _cleanup_locked(self) -> None:
        self._cancel_timer_locked()
        self._process = None
        self._channel_count = None
        self._channels = []
        self._entered_by = None

    def _send_cmd_locked(self, payload: dict) -> dict:
        if self._process is None or self._process.poll() is not None:
            self._cleanup_locked()
            raise TestModeNotActive("Test mode is not active")

        assert self._process.stdin is not None
        assert self._process.stdout is not None

        line = json.dumps(payload) + "\n"
        try:
            self._process.stdin.write(line.encode("utf-8"))
            self._process.stdin.flush()
            raw_resp = self._process.stdout.readline()
        except Exception as exc:
            self._terminate_locked()
            raise TestModeError(f"Test controller I/O failed: {exc}") from exc

        if not raw_resp:
            self._terminate_locked()
            raise TestModeError("Test controller closed stdout unexpectedly")

        try:
            resp = json.loads(raw_resp.decode("utf-8").strip())
        except Exception as exc:
            raise TestModeError(f"Invalid response from test controller: {exc}") from exc

        if "levels" in resp:
            self._channels = [float(v) for v in resp["levels"]]

        if not resp.get("ok", False):
            raise TestModeCommandError(resp.get("error", "Test controller command failed"))

        return resp

    def _terminate_locked(self) -> None:
        proc = self._process
        if proc is not None:
            try:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2)
            except Exception:
                pass
        self._cleanup_locked()

    def status(self) -> dict:
        with self._lock:
            active = self.is_active()
            seconds_remaining: Optional[float] = None
            if active and self._deadline is not None:
                seconds_remaining = max(0.0, round(self._deadline - time.monotonic(), 1))
            return {
                "active": active,
                "channel_count": self._channel_count,
                "channels": list(self._channels),
                "seconds_remaining": seconds_remaining,
                "entered_by": self._entered_by,
            }

    def enter(self, by: Optional[str] = None) -> dict:
        with self._lock:
            if self.lightshow_manager.is_running():
                raise TestModeConflict("Stop the running lightshow before entering test mode")

            if self.is_active():
                self._reset_timer_locked()
                return self.status()

            cmd = [sys.executable, self.script_path, "--serve"]
            proc = self._popen_factory(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=self.home,
                env=os.environ.copy(),
            )

            try:
                assert proc.stdout is not None
                raw_ready = proc.stdout.readline()
                if not raw_ready:
                    err_text = ""
                    if proc.stderr is not None:
                        err_text = proc.stderr.read().decode("utf-8", errors="replace").strip()
                    raise TestModeError(
                        f"Test controller failed to start{': ' + err_text if err_text else ''}"
                    )
                ready = json.loads(raw_ready.decode("utf-8").strip())
                if not ready.get("ready"):
                    raise TestModeError("Test controller did not report ready")
            except Exception as exc:
                try:
                    proc.kill()
                except Exception:
                    pass
                if isinstance(exc, TestModeError):
                    raise
                raise TestModeError(f"Failed to start test mode controller: {exc}") from exc

            self._process = proc
            self._channel_count = int(ready.get("channels", 8))
            self._channels = [0.0] * self._channel_count
            self._entered_by = by
            self._reset_timer_locked()
            return self.status()

    def exit(self, reason: str = "exited") -> dict:
        with self._lock:
            if self._process is not None and self._process.poll() is None:
                try:
                    assert self._process.stdin is not None
                    self._process.stdin.write((json.dumps({"cmd": "quit"}) + "\n").encode("utf-8"))
                    self._process.stdin.flush()
                    self._process.wait(timeout=3)
                except Exception:
                    pass
            self._terminate_locked()
            log.info("Test mode exited (%s)", reason)
            return self.status()

    def set_channel(self, channel: int, state: bool, brightness: float = 1.0) -> dict:
        with self._lock:
            if not self.is_active():
                raise TestModeNotActive("Test mode is not active")
            self._send_cmd_locked({
                "cmd": "set",
                "channel": channel,
                "state": bool(state),
                "brightness": float(brightness),
            })
            self._reset_timer_locked()
            return self.status()

    def set_all(self, on: bool) -> dict:
        with self._lock:
            if not self.is_active():
                raise TestModeNotActive("Test mode is not active")
            self._send_cmd_locked({"cmd": "all", "on": bool(on)})
            self._reset_timer_locked()
            return self.status()

    def run_pattern(self, name: str) -> dict:
        with self._lock:
            if not self.is_active():
                raise TestModeNotActive("Test mode is not active")
            self._send_cmd_locked({"cmd": "pattern", "name": name})
            self._reset_timer_locked()
            return self.status()


_test_mode_manager: Optional[TestModeManager] = None
_manager_lock = threading.Lock()


def get_test_mode_manager() -> Optional[TestModeManager]:
    """Get the global TestModeManager instance (or None if not initialized)."""
    with _manager_lock:
        return _test_mode_manager


def set_test_mode_manager(manager: Optional[TestModeManager]) -> None:
    """Set the global TestModeManager instance."""
    global _test_mode_manager
    with _manager_lock:
        _test_mode_manager = manager
