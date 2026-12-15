"""Tests for upstream cherry-picks and Pi Zero 2 W efficiency improvements."""

import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest
from fastapi import FastAPI, HTTPException

from api.core.auth import (
    AuthManager,
    _load_or_create_jwt_secret,
    get_current_user,
    password_problem,
)
from api.core.database import Database
from api.core.frontend import (
    _is_reserved,
    add_frontend_routes,
    frontend_index,
    resolve_dist_dir,
)
from api.core.rate_limit import RateLimiter, client_ip
from api.main import change_password, login, login_limiter
from api.manage import set_password as cli_set_password
from api.models.schemas import PasswordChangeRequest, UserLogin
from api.services.lightshow_manager import LightshowManager, LightshowState
from api.services.scheduler import SchedulerService
from api.services.test_mode_manager import (
    TestModeConflict,
    TestModeManager,
    TestModeNotActive,
    set_test_mode_manager,
)


def _find_route(app: FastAPI, path: str):
    for route in app.routes:
        if getattr(route, "path", None) == path:
            return route
    return None


class TestFrontendServing:
    """Verify FastAPI static frontend mounting and SPA routing rules."""

    def test_resolve_and_missing_dist(self, tmp_path):
        dist = resolve_dist_dir(str(tmp_path / "missing"))
        assert dist == (tmp_path / "missing").resolve()
        assert frontend_index(dist) is None

    def test_is_reserved_prefixes(self):
        assert _is_reserved("api/health") is True
        assert _is_reserved("docs") is True
        assert _is_reserved("redoc") is True
        assert _is_reserved("openapi.json") is True
        assert _is_reserved("playlists") is False
        assert _is_reserved("") is False

    def test_add_frontend_routes_serves_spa_and_404s_reserved(self, tmp_path):
        dist = tmp_path / "dist"
        (dist / "assets").mkdir(parents=True)
        index_file = dist / "index.html"
        index_file.write_text("<html><body>LightShowPi</body></html>", encoding="utf-8")
        robot_file = dist / "robots.txt"
        robot_file.write_text("User-agent: *", encoding="utf-8")

        test_app = FastAPI()
        registered = add_frontend_routes(test_app, dist)
        assert registered == index_file.resolve()

        fallback = _find_route(test_app, "/{full_path:path}")
        assert fallback is not None

        # Reserved API paths still return 404 JSON instead of index.html
        with pytest.raises(HTTPException) as exc:
            asyncio.run(fallback.endpoint("api/does-not-exist"))
        assert exc.value.status_code == 404

        # Exact static file in dist is returned
        resp_file = asyncio.run(fallback.endpoint("robots.txt"))
        assert Path(resp_file.path) == robot_file.resolve()

        # Unknown client route falls back to uncached index.html
        resp_spa = asyncio.run(fallback.endpoint("sequence-studio"))
        assert Path(resp_spa.path) == index_file.resolve()
        assert resp_spa.headers.get("cache-control") == "no-cache"


class TestAuthHardeningAndRateLimit:
    """Verify persistent JWT secrets, 401 bearer checks, rate limits, and password updates."""

    def test_jwt_secret_persisted_and_reused(self, tmp_path, monkeypatch):
        monkeypatch.delenv("JWT_SECRET_KEY", raising=False)
        secret_file = tmp_path / ".jwt_secret"
        s1 = _load_or_create_jwt_secret(secret_file)
        assert len(s1) >= 32
        assert secret_file.is_file()
        s2 = _load_or_create_jwt_secret(secret_file)
        assert s1 == s2

    def test_missing_bearer_raises_401(self):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(get_current_user(credentials=None))
        assert exc.value.status_code == 401

    def test_password_validation(self):
        assert password_problem("") is not None
        assert password_problem("short") is not None
        assert password_problem("validpass123") is None

    def test_rate_limiter_enforces_and_evicts(self):
        rl = RateLimiter(max_events=2, window_s=10.0, max_keys=2)
        assert rl.hit("ip1", now=100.0) is True
        assert rl.hit("ip1", now=101.0) is True
        assert rl.hit("ip1", now=102.0) is False
        assert rl.retry_after("ip1", now=102.0) == pytest.approx(8.0)
        assert rl.hit("ip1", now=110.5) is True

        rl.record("ip2", now=120.0)
        rl.record("ip3", now=121.0)
        assert len(rl._events) == 2

    def test_client_ip_only_trusts_loopback_proxy(self):
        req_local = SimpleNamespace(
            client=SimpleNamespace(host="127.0.0.1"),
            headers={"cf-connecting-ip": "203.0.113.5"},
        )
        req_lan = SimpleNamespace(
            client=SimpleNamespace(host="198.51.100.50"),
            headers={"cf-connecting-ip": "203.0.113.5"},
        )
        assert client_ip(req_local) == "203.0.113.5"
        assert client_ip(req_lan) == "198.51.100.50"

    def test_password_change_endpoint_and_login_rate_limit(self, tmp_path):
        db_file = tmp_path / "test.db"
        db = Database(str(db_file))
        db.initialize_schema()
        auth_mgr = AuthManager(db)
        assert cli_set_password(db, "tester", "initialpass1") == "created"

        login_limiter.reset()
        req = SimpleNamespace(client=SimpleNamespace(host="10.0.0.5"), headers={})

        # 5 failed logins hit limiter -> 6th raises 429
        for _ in range(5):
            with pytest.raises(HTTPException) as exc:
                asyncio.run(login(UserLogin(username="tester", password="wrong"), req, auth_mgr))
            assert exc.value.status_code == 401

        with pytest.raises(HTTPException) as exc429:
            asyncio.run(login(UserLogin(username="tester", password="wrong"), req, auth_mgr))
        assert exc429.value.status_code == 429
        login_limiter.reset()

        # Change password via endpoint
        res = asyncio.run(
            change_password(
                PasswordChangeRequest(current_password="initialpass1", new_password="newpassword2"),
                current_user={"username": "tester", "id": 1},
                auth_mgr=auth_mgr,
            )
        )
        assert "updated" in res["message"].lower()
        assert auth_mgr.authenticate_user("tester", "newpassword2") is not None
        assert auth_mgr.authenticate_user("tester", "initialpass1") is None


class TestDatabaseAndAtomicState:
    """Verify SQLite WAL pragmas and atomic Configuration.update_states."""

    def test_database_wal_mode_enabled(self, tmp_path):
        db = Database(str(tmp_path / "wal.db"))
        db.initialize_schema()
        with db.get_connection() as conn:
            mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        assert str(mode).lower() == "wal"

    def test_atomic_update_states_preserves_existing_keys(self, tmp_path):
        from configuration_manager import Configuration

        cfg = Configuration()
        original_state_file = cfg.state_file
        test_state_file = tmp_path / "state.cfg"
        test_state_file.write_text("[do_not_modify]\nexisting_key = keep_me\n", encoding="utf-8")

        try:
            cfg.state_file = str(test_state_file)
            cfg.load_state(force=True)
            # Clear an unrelated in-memory copy to prove update_states re-reads disk under lock
            cfg.state.clear()
            cfg.update_states({"now_playing": "song.mp3", "song_duration": "123.45"})

            cfg.load_state(force=True)
            assert cfg.get_state("existing_key") == "keep_me"
            assert cfg.get_state("now_playing") == "song.mp3"
            assert cfg.get_state("song_duration") == "123.45"
        finally:
            cfg.state_file = original_state_file
            cfg.load_state(force=True)


class TestEfficiencyImprovements:
    """Verify pre-allocated FFT buffer, pre-normalized CSV matrix, and LightshowManager diagnostics."""

    def test_fft_preallocated_buffer_returns_distinct_results(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "py"))
        import fft as fft_mod

        calc = fft_mod.FFT(
            chunk_size=256,
            sample_rate=44100,
            num_bins=8,
            min_frequency=50,
            max_frequency=12000,
            custom_channel_mapping=0,
            custom_channel_frequencies=0,
            input_channels=1,
            use_gpu=False,
        )
        t = np.arange(256, dtype=np.float32) / 44100.0
        tone_low = (np.sin(2 * np.pi * 200.0 * t) * 15000).astype(np.int16)
        tone_high = (np.sin(2 * np.pi * 6000.0 * t) * 15000).astype(np.int16)

        res1 = calc.calculate_levels(tone_low.tobytes())
        res1_copy = res1.copy()
        res2 = calc.calculate_levels(tone_high.tobytes())

        assert res1.shape == (8,)
        assert res2.shape == (8,)
        assert res1 is not res2
        # Mutating/computing res2 must not alter res1
        assert np.allclose(res1, res1_copy)
        assert res1[1] > res2[1]
        assert res2[6] > res1[6]

    def test_lightshow_manager_diagnostics_and_progress(self, tmp_path):
        fake_cfg = MagicMock()
        fake_cfg.get_state.side_effect = lambda key, default="": {
            "now_playing": "jingle.mp3",
            "song_title": "Jingle Bells",
            "song_duration": "120.0",
            "song_started_at": str(time.time() - 30.0),
        }.get(key, default)

        mgr = LightshowManager(fake_cfg)
        mgr._recent_output.append("Traceback line")
        mgr._recent_output.append("RuntimeError: ALSA device busy")

        fake_proc = MagicMock()
        fake_proc.poll.return_value = 1
        fake_proc.pid = 9999
        mgr.process = fake_proc
        mgr.state = LightshowState.PLAYING

        status = mgr.get_status()
        assert status["state"] == "error"
        assert "ALSA device busy" in status["error_message"]

        # Running status returns elapsed_time / total_time
        fake_proc2 = MagicMock()
        fake_proc2.poll.return_value = None
        fake_proc2.pid = 10000
        mgr.process = fake_proc2
        mgr.state = LightshowState.PLAYING

        running_status = mgr.get_status()
        assert running_status["current_song"] == "Jingle Bells"
        assert running_status["total_time"] == 120.0
        assert 28.0 <= running_status["elapsed_time"] <= 35.0


class _FakeSubprocess:
    """In-memory mock subprocess speaking --serve JSON lines."""

    def __init__(self, channels=8):
        self.channels = channels
        self.levels = [0.0] * channels
        self.terminated = False
        self._responses = [json.dumps({"ready": True, "channels": channels, "pin_modes": ["onoff"] * channels}).encode()]
        self.stdin = self
        self.stdout = self
        self.stderr = self

    def poll(self):
        return 0 if self.terminated else None

    def write(self, data: bytes):
        cmd = json.loads(data.decode("utf-8").strip())
        action = cmd.get("cmd")
        if action == "set":
            idx = int(cmd["channel"])
            self.levels[idx] = float(cmd.get("brightness", 1.0)) if cmd.get("state") else 0.0
            self._responses.append(json.dumps({"ok": True, "levels": self.levels}).encode())
        elif action == "all":
            val = 1.0 if cmd.get("on") else 0.0
            self.levels = [val] * self.channels
            self._responses.append(json.dumps({"ok": True, "levels": self.levels}).encode())
        elif action == "pattern":
            self.levels = [0.0] * self.channels
            self._responses.append(json.dumps({"ok": True, "levels": self.levels}).encode())
        elif action == "quit":
            self.levels = [0.0] * self.channels
            self.terminated = True
            self._responses.append(json.dumps({"ok": True, "levels": self.levels}).encode())

    def flush(self):
        pass

    def readline(self):
        if self._responses:
            return self._responses.pop(0) + b"\n"
        return b""

    def read(self):
        return b""

    def wait(self, timeout=None):
        self.terminated = True
        return 0

    def terminate(self):
        self.terminated = True

    def kill(self):
        self.terminated = True


class TestRelayTestMode:
    """Verify TestModeManager lifecycle, exclusivity, and scheduler guard."""

    def test_test_mode_lifecycle_and_exclusivity(self, tmp_path):
        fake_cfg = MagicMock()
        fake_cfg.test_mode_timeout_minutes = 5

        fake_ls = MagicMock()
        fake_ls.is_running.return_value = False

        proc = _FakeSubprocess(channels=8)
        tm = TestModeManager(fake_cfg, fake_ls, popen_factory=lambda *a, **kw: proc)
        set_test_mode_manager(tm)

        try:
            with pytest.raises(TestModeNotActive):
                tm.set_channel(0, True)

            st = tm.enter(by="admin")
            assert st["active"] is True
            assert st["channel_count"] == 8
            assert st["channels"] == [0.0] * 8

            st = tm.set_channel(2, True, 1.0)
            assert st["channels"][2] == 1.0

            st = tm.set_all(True)
            assert st["channels"] == [1.0] * 8

            st = tm.run_pattern("flash")
            assert st["channels"] == [0.0] * 8

            # Scheduler skips scheduled start while test mode is active
            db = Database(str(tmp_path / "sched.db"))
            db.initialize_schema()
            sched = SchedulerService(db, fake_ls)
            sched._start_lightshow(mode="playlist")
            fake_ls.start.assert_not_called()

            st = tm.exit(reason="unit test")
            assert st["active"] is False

            # Cannot enter test mode while lightshow is running
            fake_ls.is_running.return_value = True
            with pytest.raises(TestModeConflict):
                tm.enter(by="admin")
        finally:
            tm.exit(reason="cleanup")
            set_test_mode_manager(None)


class TestSecondSongPlaylistFixes:
    """Verify ALSA device cleanup between songs and ConfigService enum serialization."""

    def test_audio_device_closed_before_reopen(self, monkeypatch):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "py"))
        import synchronized_lights as sl_mod

        active_pcms = []

        class _SingleSubdevicePCM:
            def __init__(self, *args, **kwargs):
                if active_pcms:
                    raise RuntimeError("Device or resource busy [default]")
                self.closed = False
                self.written = []
                active_pcms.append(self)

            def write(self, data):
                self.written.append(data)

            def close(self):
                if not self.closed:
                    self.closed = True
                    active_pcms.remove(self)

        fake_aa = SimpleNamespace(
            PCM=_SingleSubdevicePCM,
            PCM_PLAYBACK=0,
            PCM_NORMAL=0,
            PCM_FORMAT_S16_LE=0,
        )
        fake_cm = SimpleNamespace(
            lightshow=SimpleNamespace(audio_out_card="default", mode="playlist")
        )
        monkeypatch.setattr(sl_mod, "aa", fake_aa)
        monkeypatch.setattr(sl_mod, "cm", fake_cm)

        ls = sl_mod.Lightshow.__new__(sl_mod.Lightshow)
        ls.num_channels = 2
        ls.sample_rate = 44100
        ls.chunk_size = 4096
        ls.output_device = None
        ls.output = lambda raw_data: None

        # Song 1 opens PCM
        ls.set_audio_device()
        first_pcm = ls.output_device
        assert first_pcm is not None
        assert first_pcm.closed is False

        # Song 2 opens PCM cleanly even without an explicit intermediate close
        ls.set_audio_device()
        second_pcm = ls.output_device
        assert first_pcm.closed is True
        assert second_pcm is not first_pcm
        assert second_pcm.closed is False

        # Explicit cleanup releases ALSA handle
        ls._close_audio_device()
        assert second_pcm.closed is True
        assert ls.output_device is None
        assert len(active_pcms) == 0

    def test_config_service_writes_enum_value_string(self, tmp_path, monkeypatch):
        import configparser
        import shutil
        from api.core.config import APIConfig
        from api.models.schemas import LightshowMode
        from api.services.config_service import ConfigService

        (tmp_path / "config").mkdir(parents=True)
        (tmp_path / "logs").mkdir(parents=True)
        repo_defaults = Path(__file__).resolve().parents[1] / "config" / "defaults.cfg"
        shutil.copy2(repo_defaults, tmp_path / "config" / "defaults.cfg")
        overrides_path = tmp_path / "config" / "overrides.cfg"
        overrides_path.write_text("[api]\nenabled = true\n", encoding="utf-8")

        monkeypatch.setenv("SYNCHRONIZED_LIGHTS_HOME", str(tmp_path))
        import configuration_manager as cm_mod
        orig_home, orig_cfg, orig_log = cm_mod.HOME_DIR, cm_mod.CONFIG_DIR, cm_mod.LOG_DIR
        try:
            cm_mod.HOME_DIR = str(tmp_path)
            cm_mod.CONFIG_DIR = os.path.join(str(tmp_path), "config")
            cm_mod.LOG_DIR = os.path.join(str(tmp_path), "logs")

            svc = ConfigService(APIConfig(str(overrides_path)))
            cfg = svc.get_config()
            cfg["lightshow"]["mode"] = LightshowMode.PLAYLIST
            svc.update_config({"lightshow": cfg["lightshow"]})

            parser = configparser.RawConfigParser()
            parser.read(str(overrides_path), encoding="utf-8")
            assert parser.get("lightshow", "mode") == "playlist"
        finally:
            cm_mod.HOME_DIR, cm_mod.CONFIG_DIR, cm_mod.LOG_DIR = orig_home, orig_cfg, orig_log
