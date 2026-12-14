"""
Lightshow Manager Service

Manages the synchronized_lights.py subprocess and provides
control methods for the lightshow.
"""

import os
import sys
import signal
import subprocess
import logging
import time
from typing import Optional, Dict, Any
from collections import deque
from enum import Enum
from threading import Thread, Lock

# Add py directory to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '../..', 'py'))

from api.core.config import APIConfig

log = logging.getLogger(__name__)


class LightshowState(str, Enum):
    """Lightshow states."""
    IDLE = "idle"
    STARTING = "starting"
    PLAYING = "playing"
    STOPPING = "stopping"
    STOPPED = "stopped"
    ERROR = "error"


class LightshowManager:
    """
    Manages the lightshow subprocess.

    This class provides control over the synchronized_lights.py process
    while maintaining backward compatibility with traditional CLI usage.
    """

    def __init__(self, config: APIConfig):
        self.config = config
        self.process: Optional[subprocess.Popen] = None
        self.state = LightshowState.IDLE
        self.current_song: Optional[str] = None
        self.current_playlist: Optional[str] = None
        self.lock = Lock()
        self.output_thread: Optional[Thread] = None
        self.error_message: Optional[str] = None
        self._recent_output: deque = deque(maxlen=25)

        # Get paths
        self.home = os.getenv("SYNCHRONIZED_LIGHTS_HOME")
        if not self.home:
            raise ValueError("SYNCHRONIZED_LIGHTS_HOME not set")

        self.python_bin = sys.executable
        self.synchronized_lights_script = os.path.join(
            self.home, "py", "synchronized_lights.py"
        )

        log.info("LightshowManager initialized")

    def _read_output(self):
        """Read subprocess output in background thread."""
        if not self.process or not self.process.stdout:
            return

        try:
            for line in iter(self.process.stdout.readline, b''):
                if line:
                    decoded = line.decode('utf-8', errors='replace').strip()
                    if decoded:
                        self._recent_output.append(decoded)
                        log.info(f"[lightshow] {decoded}")

                    # Parse output for current song info
                    if "Playing:" in decoded or "Now playing:" in decoded:
                        parts = decoded.split(":", 1)
                        if len(parts) > 1:
                            raw_song = parts[1].strip()
                            # Strip trailing "(... sec) [mode=...]" if present
                            if " (" in raw_song:
                                raw_song = raw_song.split(" (", 1)[0].strip()
                            self.current_song = os.path.basename(raw_song)
        except Exception as e:
            log.error(f"Error reading subprocess output: {e}")

    def _format_exit_error(self, returncode: int) -> str:
        """Build a concise diagnostic message from recent subprocess output."""
        last_line = next((line for line in reversed(self._recent_output) if line), "")
        if last_line:
            return f"Process exited with code {returncode}: {last_line}"
        return f"Process exited with code {returncode}"

    def start(self, playlist: Optional[str] = None, song: Optional[str] = None, mode: Optional[str] = None) -> bool:
        """
        Start the lightshow.

        Args:
            playlist: Optional path to playlist file
            song: Optional path to single song file
            mode: Optional lightshow mode (playlist, ambient, audio-in, stream-in)

        Returns:
            bool: True if started successfully
        """
        with self.lock:
            if self.is_running():
                log.warning("Lightshow already running")
                return False

            try:
                from api.services.test_mode_manager import get_test_mode_manager
                tm = get_test_mode_manager()
                if tm and tm.is_active():
                    self.error_message = "Cannot start lightshow while test mode is active"
                    log.warning(self.error_message)
                    return False
            except Exception:
                pass

            try:
                self.state = LightshowState.STARTING
                self.error_message = None
                self._recent_output.clear()

                # Build command
                cmd = [self.python_bin, self.synchronized_lights_script]

                # Add mode if specified
                if mode:
                    cmd.extend(["--mode", mode])
                    log.info(f"Starting in {mode} mode")

                # For non-ambient modes, handle playlist/song
                if mode and mode == "ambient":
                    pass
                elif playlist:
                    playlist = playlist.replace("$SYNCHRONIZED_LIGHTS_HOME", self.home)
                    playlist = os.path.expandvars(playlist)
                    if not os.path.exists(playlist):
                        log.error(f"Playlist file not found: {playlist}")
                        self.state = LightshowState.ERROR
                        self.error_message = f"Playlist file not found: {playlist}"
                        return False
                    cmd.extend(["--playlist", playlist, "--loop"])
                    self.current_playlist = playlist
                elif song:
                    song = song.replace("$SYNCHRONIZED_LIGHTS_HOME", self.home)
                    song = os.path.expandvars(song)
                    if not os.path.exists(song):
                        log.error(f"Song file not found: {song}")
                        self.state = LightshowState.ERROR
                        self.error_message = f"Song file not found: {song}"
                        return False
                    cmd.extend(["--file", song])
                    self.current_song = os.path.basename(song)
                else:
                    if not mode or mode == "playlist":
                        default_playlist = None
                        try:
                            from api.services.media_service import get_media_service
                            active_pl = get_media_service().get_active_playlist()
                            if active_pl and active_pl.get("file_path"):
                                default_playlist = active_pl["file_path"]
                        except Exception:
                            pass

                        if not default_playlist:
                            default_playlist = getattr(self.config.lightshow, "playlist_path", None)

                        if default_playlist:
                            default_playlist = default_playlist.replace("$SYNCHRONIZED_LIGHTS_HOME", self.home)
                            default_playlist = os.path.expandvars(default_playlist)
                            if not os.path.exists(default_playlist):
                                log.error(f"Default playlist file not found: {default_playlist}")
                                self.state = LightshowState.ERROR
                                self.error_message = f"Playlist file not found: {default_playlist}"
                                return False
                            cmd.extend(["--playlist", default_playlist, "--loop"])
                            self.current_playlist = default_playlist
                        else:
                            log.error("No playlist or song specified")
                            self.state = LightshowState.ERROR
                            self.error_message = "No playlist or song specified"
                            return False

                log.info(f"Starting lightshow: {' '.join(cmd)}")

                # Start subprocess
                self.process = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    cwd=self.home,
                    env=os.environ.copy()
                )

                # Start output reader thread
                self.output_thread = Thread(target=self._read_output, daemon=True)
                self.output_thread.start()

                # Wait briefly to verify process did not fail immediately
                for _ in range(4):
                    time.sleep(0.1)
                    poll = self.process.poll()
                    if poll is not None:
                        if self.output_thread:
                            self.output_thread.join(timeout=0.3)
                        err_msg = self._format_exit_error(poll)
                        log.error(f"Lightshow process terminated immediately: {err_msg}")
                        self.process = None
                        self.state = LightshowState.ERROR
                        self.error_message = err_msg
                        return False

                self.state = LightshowState.PLAYING
                log.info("Lightshow started successfully")
                return True

            except Exception as e:
                log.error(f"Failed to start lightshow: {e}")
                self.state = LightshowState.ERROR
                self.error_message = str(e)
                return False

    def stop(self, graceful: bool = True) -> bool:
        """Stop the lightshow."""
        with self.lock:
            if not self.process:
                log.warning("No lightshow process running")
                self.state = LightshowState.IDLE
                return True

            try:
                self.state = LightshowState.STOPPING
                log.info(f"Stopping lightshow (graceful={graceful})")

                if graceful:
                    self.process.terminate()
                    try:
                        self.process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        log.warning("Graceful shutdown timed out, forcing kill")
                        self.process.kill()
                        self.process.wait()
                else:
                    self.process.kill()
                    self.process.wait()

                self.process = None
                self.current_song = None
                self.state = LightshowState.STOPPED
                log.info("Lightshow stopped successfully")
                return True

            except Exception as e:
                log.error(f"Failed to stop lightshow: {e}")
                self.state = LightshowState.ERROR
                self.error_message = str(e)
                return False

    def skip(self) -> bool:
        """Skip to next song via state file."""
        try:
            self.config.update_state('play_now', '-1')
            log.info("Skip signal sent via state file")
            return True
        except Exception as e:
            log.error(f"Failed to send skip signal: {e}")
            return False

    def is_running(self) -> bool:
        """Check if lightshow process is running."""
        if not self.process:
            return False

        poll = self.process.poll()
        if poll is not None:
            self.process = None
            if self.state == LightshowState.PLAYING:
                if poll != 0:
                    self.state = LightshowState.ERROR
                    self.error_message = self._format_exit_error(poll)
                    log.error(f"Lightshow terminated unexpectedly: {self.error_message}")
                else:
                    self.state = LightshowState.IDLE
            return False

        return True

    def get_status(self) -> Dict[str, Any]:
        """Get current lightshow status."""
        running = self.is_running()

        if not running and self.state == LightshowState.PLAYING:
            self.state = LightshowState.IDLE
            self.current_song = None

        elapsed_time: Optional[float] = None
        total_time: Optional[float] = None

        if running:
            try:
                self.config.reload_state()
                now_playing = self.config.get_state('now_playing', '')
                song_title = self.config.get_state('song_title', '')
                if song_title:
                    self.current_song = song_title
                elif now_playing and now_playing not in ('0', '1'):
                    self.current_song = now_playing

                raw_dur = self.config.get_state('song_duration', '')
                if raw_dur:
                    try:
                        dur_val = float(raw_dur)
                        if dur_val > 0:
                            total_time = dur_val
                    except ValueError:
                        pass

                raw_start = self.config.get_state('song_started_at', '')
                if raw_start and now_playing not in ('', '0'):
                    try:
                        started_at = float(raw_start)
                        elapsed_val = max(0.0, time.time() - started_at)
                        elapsed_time = min(total_time, elapsed_val) if total_time is not None else elapsed_val
                    except ValueError:
                        pass
            except Exception as e:
                log.debug(f"Could not read state file: {e}")

        return {
            "state": self.state.value,
            "is_running": running,
            "current_song": self.current_song,
            "current_playlist": self.current_playlist,
            "elapsed_time": elapsed_time,
            "total_time": total_time,
            "error_message": self.error_message,
            "pid": self.process.pid if self.process else None
        }

    def restart(self) -> bool:
        """Restart the lightshow with current settings."""
        playlist = self.current_playlist

        if not self.stop():
            return False

        time.sleep(0.5)

        return self.start(playlist=playlist)

    def cleanup(self):
        """Clean up resources."""
        if self.process:
            self.stop(graceful=True)


# Global instance
_lightshow_manager: Optional[LightshowManager] = None
_manager_lock = Lock()


def get_lightshow_manager(config: Optional[APIConfig] = None) -> LightshowManager:
    """Get or create the global lightshow manager instance."""
    global _lightshow_manager

    with _manager_lock:
        if _lightshow_manager is None:
            if config is None:
                from api.core.config import get_api_config
                config = get_api_config()
            _lightshow_manager = LightshowManager(config)

        return _lightshow_manager


def set_lightshow_manager(manager: LightshowManager) -> None:
    """Set the global lightshow manager instance."""
    global _lightshow_manager

    with _manager_lock:
        _lightshow_manager = manager
        log.info("Global lightshow manager set")
