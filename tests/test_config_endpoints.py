"""Tests for ConfigService, /api/config router endpoints, and idle-time config reload."""

import asyncio
import configparser
import os
import shutil
from pathlib import Path

import pytest

from api.core.config import APIConfig
from api.models.schemas import AppConfigUpdate
from api.routers import config as config_router
from api.services.config_service import ConfigService, set_config_service


@pytest.fixture
def isolated_config_env(tmp_path, monkeypatch):
    """Create an isolated LightShowPi config environment using repo defaults.cfg."""
    (tmp_path / "config").mkdir(parents=True)
    (tmp_path / "logs").mkdir(parents=True)

    repo_defaults = Path(__file__).parent.parent / "config" / "defaults.cfg"
    shutil.copy2(repo_defaults, tmp_path / "config" / "defaults.cfg")

    overrides_path = tmp_path / "config" / "overrides.cfg"
    overrides_path.write_text(
        "[hardware]\n"
        "gpio_pins = 0,1,2,3,4,5,6,7\n"
        "pin_modes = onoff\n"
        "active_low_mode = no\n"
        "[api]\n"
        "enabled = true\n"
        "cloud_key = super_secret_cloud_key\n"
        "[client]\n"
        "client_key = super_secret_client_key\n",
        encoding="utf-8",
    )

    monkeypatch.setenv("SYNCHRONIZED_LIGHTS_HOME", str(tmp_path))

    # Reload configuration_manager module paths if already imported
    import configuration_manager as cm_mod
    cm_mod.HOME_DIR = str(tmp_path)
    cm_mod.CONFIG_DIR = os.path.join(str(tmp_path), "config")
    cm_mod.LOG_DIR = os.path.join(str(tmp_path), "logs")

    api_cfg = APIConfig(str(overrides_path))
    svc = ConfigService(api_cfg)
    set_config_service(svc)

    return {
        "root": tmp_path,
        "overrides_path": overrides_path,
        "api_cfg": api_cfg,
        "service": svc,
        "user": {"username": "admin"},
    }


class TestConfigServiceAndRouter:
    """Test reading and writing LightShowPi configuration via API router/service."""

    def test_get_configuration_excludes_secrets_and_loads_defaults(self, isolated_config_env):
        svc = isolated_config_env["service"]
        user = isolated_config_env["user"]

        cfg = asyncio.run(config_router.get_configuration(service=svc, current_user=user))

        assert cfg["channel_count"] == 8
        assert cfg["hardware"]["pin_modes"] == "onoff"
        assert cfg["hardware"]["gpio_pins"] == [0, 1, 2, 3, 4, 5, 6, 7]
        assert cfg["lightshow"]["idle_time_between_songs"] == 0.0
        assert cfg["lightshow"]["idle_lights_mode"] == "off"
        assert cfg["lightshow"]["idle_lights_channels"] == []
        assert cfg["lightshow"]["preshow"]["enabled"] is True
        assert len(cfg["lightshow"]["preshow"]["transitions"]) == 2
        assert cfg["audio_processing"]["chunk_size"] == 4096

        # Secrets must never be exposed
        serialized = str(cfg)
        assert "super_secret_cloud_key" not in serialized
        assert "super_secret_client_key" not in serialized

    def test_update_idle_time_preshow_and_ambient_roundtrip(self, isolated_config_env):
        svc = isolated_config_env["service"]
        api_cfg = isolated_config_env["api_cfg"]
        overrides_path = isolated_config_env["overrides_path"]
        user = isolated_config_env["user"]

        current = asyncio.run(config_router.get_configuration(service=svc, current_user=user))
        current["lightshow"]["idle_time_between_songs"] = 20
        current["lightshow"]["idle_lights_mode"] = "custom"
        current["lightshow"]["idle_lights_channels"] = [7, 8]
        current["lightshow"]["randomize_playlist"] = True
        current["lightshow"]["preshow"]["enabled"] = False
        current["ambient"]["channels"] = [8]
        current["ambient"]["brightness"] = 0.85

        payload = AppConfigUpdate(
            lightshow=current["lightshow"],
            ambient=current["ambient"],
            hardware=current["hardware"],
            audio_processing=current["audio_processing"],
            custom_sequences=current["custom_sequences"],
            buttons=current["buttons"],
        )

        updated = asyncio.run(
            config_router.update_configuration(payload=payload, service=svc, current_user=user)
        )

        assert updated["lightshow"]["idle_time_between_songs"] == 20.0
        assert updated["lightshow"]["idle_lights_mode"] == "custom"
        assert updated["lightshow"]["idle_lights_channels"] == [7, 8]
        assert updated["lightshow"]["randomize_playlist"] is True
        assert updated["lightshow"]["preshow"]["enabled"] is False
        assert updated["ambient"]["channels"] == [8]
        assert updated["ambient"]["brightness"] == 0.85

        # Verify Configuration.reload_config() reads the exact updated values
        api_cfg.cm.reload_config()
        assert api_cfg.cm.lightshow.idle_time_between_songs == 20.0
        assert api_cfg.cm.lightshow.idle_lights_mode == "custom"
        assert api_cfg.cm.lightshow.idle_lights_channels == [7, 8]
        assert api_cfg.cm.lightshow.randomize_playlist is True
        assert api_cfg.cm.lightshow.preshow is None

        # Verify [ambient] channels stored 0-based (channel 8 -> 7) on disk
        parser = configparser.RawConfigParser()
        parser.read(str(overrides_path))
        assert parser.get("ambient", "channels") == "7"
        # Existing API secrets preserved untouched in overrides.cfg
        assert parser.get("api", "cloud_key") == "super_secret_cloud_key"

    def test_legacy_ambient_split_cleanup(self, isolated_config_env):
        svc = isolated_config_env["service"]
        overrides_path = isolated_config_env["overrides_path"]
        user = isolated_config_env["user"]

        # Simulate legacy overrides.cfg where [ambient] split [lightshow]
        overrides_path.write_text(
            "[lightshow]\n"
            "mode = playlist\n"
            "[ambient]\n"
            "channels = 0,7\n"
            "brightness = 1.0\n"
            "always_on_channels = 8\n"
            "decay_factor = 0.1\n",
            encoding="utf-8",
        )

        loaded = asyncio.run(config_router.get_configuration(service=svc, current_user=user))
        assert loaded["lightshow"]["always_on_channels"] == [8]
        assert loaded["lightshow"]["decay_factor"] == 0.1
        assert loaded["ambient"]["channels"] == [1, 8]

        loaded["lightshow"]["idle_time_between_songs"] = 10
        payload = AppConfigUpdate(lightshow=loaded["lightshow"], ambient=loaded["ambient"])
        asyncio.run(config_router.update_configuration(payload=payload, service=svc, current_user=user))

        parser = configparser.RawConfigParser()
        parser.read(str(overrides_path))
        assert not parser.has_option("ambient", "always_on_channels")
        assert not parser.has_option("ambient", "decay_factor")
        assert parser.get("lightshow", "always_on_channels") == "8"
        assert parser.get("lightshow", "idle_time_between_songs") == "10.0"
