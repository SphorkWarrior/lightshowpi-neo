"""
Configuration Service for LightShowPi Neo API.

Reads effective settings from config/defaults.cfg + config/overrides.cfg and
safely persists user edits back to config/overrides.cfg without exposing
any API/client secrets.
"""

import configparser
import json
import logging
import os
import shutil
from typing import Any, Dict, List, Optional

from api.core.config import APIConfig

log = logging.getLogger(__name__)

# Keys that belong in [lightshow] even if an older overrides.cfg placed them under [ambient]
LEGACY_AMBIENT_LIGHTSHOW_KEYS = {
    "always_on_channels",
    "always_off_channels",
    "invert_channels",
    "decay_factor",
    "attenuate_pct",
    "SD_low",
    "SD_high",
    "sd_low",
    "sd_high",
    "light_delay",
    "log_level",
}


class ConfigService:
    """Service for reading and updating LightShowPi configuration files."""

    def __init__(self, api_config: APIConfig):
        self.api_config = api_config
        self.config_dir = self.api_config.cm.config_dir
        self.defaults_path = os.path.join(self.config_dir, "defaults.cfg")
        self.overrides_path = self._resolve_overrides_path()

    def _resolve_overrides_path(self) -> str:
        param_cfg = getattr(self.api_config.cm, "param_config", None)
        if param_cfg:
            if os.path.isabs(param_cfg):
                return param_cfg
            return os.path.join(self.config_dir, param_cfg)
        return os.path.join(self.config_dir, "overrides.cfg")

    @staticmethod
    def _new_parser() -> configparser.RawConfigParser:
        parser = configparser.RawConfigParser(allow_no_value=True)
        parser.optionxform = str  # preserve case like SD_low / SD_high
        return parser

    def _load_effective_parser(self) -> configparser.RawConfigParser:
        parser = self._new_parser()
        if os.path.isfile(self.defaults_path):
            with open(self.defaults_path, "r", encoding="utf-8") as f:
                parser.read_file(f)
        if os.path.isfile(self.overrides_path):
            ovr = self._new_parser()
            with open(self.overrides_path, "r", encoding="utf-8") as f:
                ovr.read_file(f)
            # Apply overrides onto effective parser, promoting legacy [ambient] keys into [lightshow]
            for sec in ovr.sections():
                if not parser.has_section(sec):
                    parser.add_section(sec)
                for k, v in ovr.items(sec):
                    parser.set(sec, k, v)
            if ovr.has_section("ambient"):
                if not parser.has_section("lightshow"):
                    parser.add_section("lightshow")
                legacy_lower = {x.lower() for x in LEGACY_AMBIENT_LIGHTSHOW_KEYS}
                for k, v in ovr.items("ambient"):
                    if k.lower() in legacy_lower:
                        has_in_ovr_ls = ovr.has_section("lightshow") and any(
                            lk.lower() == k.lower() for lk, _ in ovr.items("lightshow")
                        )
                        if not has_in_ovr_ls:
                            parser.set("lightshow", k, v)
        return parser

    @staticmethod
    def _get_opt(
        parser: configparser.RawConfigParser,
        section: str,
        key: str,
        fallback: Any = None,
        alt_section: Optional[str] = None,
    ) -> Any:
        if parser.has_option(section, key):
            return parser.get(section, key)
        # Case-insensitive fallback within same section
        if parser.has_section(section):
            for k, v in parser.items(section):
                if k.lower() == key.lower():
                    return v
        if alt_section and parser.has_section(alt_section):
            if parser.has_option(alt_section, key):
                return parser.get(alt_section, key)
            for k, v in parser.items(alt_section):
                if k.lower() == key.lower():
                    return v
        return fallback

    @staticmethod
    def _parse_bool(val: Any, default: bool = False) -> bool:
        if isinstance(val, bool):
            return val
        if val is None:
            return default
        s = str(val).strip().lower()
        if s in ("1", "yes", "true", "on"):
            return True
        if s in ("0", "no", "false", "off", ""):
            return False
        return default

    @staticmethod
    def _parse_int_list(val: Any, ignore_negative_one: bool = True) -> List[int]:
        if val is None:
            return []
        s = str(val).strip()
        if not s or (ignore_negative_one and s == "-1"):
            return []
        result = []
        for item in s.split(","):
            item = item.strip()
            if not item:
                continue
            try:
                num = int(item)
                if ignore_negative_one and num < 0:
                    continue
                result.append(num)
            except ValueError:
                continue
        return result

    @staticmethod
    def _parse_show_config(raw: Any) -> Dict[str, Any]:
        if not raw or not str(raw).strip():
            return {"enabled": False, "transitions": [], "audio_file": None}
        try:
            data = json.loads(str(raw))
            if not isinstance(data, dict):
                return {"enabled": False, "transitions": [], "audio_file": None}
            transitions = []
            for t in data.get("transitions") or []:
                if not isinstance(t, dict):
                    continue
                t_type = str(t.get("type", "on")).lower()
                if t_type not in ("on", "off"):
                    t_type = "on"
                dur = float(t.get("duration", 0))
                ctrl_in = t.get("channel_control") or {}
                ctrl_out: Dict[str, List[int]] = {}
                if isinstance(ctrl_in, dict):
                    for k in ("on", "off"):
                        if k in ctrl_in and isinstance(ctrl_in[k], list) and ctrl_in[k]:
                            ctrl_out[k] = [int(x) for x in ctrl_in[k]]
                transitions.append(
                    {
                        "type": t_type,
                        "duration": max(0.0, dur),
                        "channel_control": ctrl_out,
                    }
                )
            return {
                "enabled": len(transitions) > 0,
                "transitions": transitions,
                "audio_file": data.get("audio_file"),
            }
        except Exception as e:
            log.warning("Failed to parse show configuration JSON: %s", e)
            return {"enabled": False, "transitions": [], "audio_file": None}

    @staticmethod
    def _serialize_show_config(show_cfg: Dict[str, Any]) -> str:
        if not show_cfg or not show_cfg.get("enabled"):
            return ""
        transitions = show_cfg.get("transitions") or []
        if not transitions:
            return ""
        payload = {
            "transitions": [
                {
                    "type": t["type"],
                    "duration": int(t["duration"]) if float(t["duration"]).is_integer() else float(t["duration"]),
                    "channel_control": t.get("channel_control") or {},
                }
                for t in transitions
            ],
            "audio_file": show_cfg.get("audio_file") or None,
        }
        # Indent multiline JSON with tabs so Python ConfigParser reads it cleanly
        pretty = json.dumps(payload, indent="\t")
        lines = pretty.splitlines()
        return "\n" + "\n".join("\t" + line for line in lines)

    def get_config(self) -> Dict[str, Any]:
        """Read current effective LightShowPi settings (excluding secrets)."""
        parser = self._load_effective_parser()

        gpio_pins = self._parse_int_list(self._get_opt(parser, "hardware", "gpio_pins", "0,1,2,3,4,5,6,7"), ignore_negative_one=False)
        channel_count = max(1, len(gpio_pins)) if gpio_pins else 8

        raw_active_low = str(self._get_opt(parser, "hardware", "active_low_mode", "no") or "no")
        active_low_parts = [self._parse_bool(p) for p in raw_active_low.split(",") if p.strip()]
        active_low = any(active_low_parts) if active_low_parts else False

        idle_mode = str(self._get_opt(parser, "lightshow", "idle_lights_mode", "off", alt_section="ambient") or "off").strip().lower()
        if idle_mode not in ("off", "on", "custom"):
            idle_mode = "off"

        # [ambient] channels are 0-based on disk; convert to 1-based for consistent UI display
        raw_amb_channels = self._parse_int_list(self._get_opt(parser, "ambient", "channels", ""), ignore_negative_one=False)
        amb_channels_1based = [c + 1 for c in raw_amb_channels if 0 <= c < channel_count]

        log_level = str(self._get_opt(parser, "lightshow", "log_level", "INFO", alt_section="ambient") or "INFO").strip().upper()
        if log_level not in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"):
            log_level = "INFO"

        mode_val = str(self._get_opt(parser, "lightshow", "mode", "playlist") or "playlist").strip().lower()
        if mode_val not in ("playlist", "ambient", "audio-in", "stream-in"):
            mode_val = "playlist"

        return {
            "channel_count": channel_count,
            "overrides_file": self.overrides_path,
            "lightshow": {
                "mode": mode_val,
                "randomize_playlist": self._parse_bool(self._get_opt(parser, "lightshow", "randomize_playlist", "no"), False),
                "idle_time_between_songs": max(0.0, float(self._get_opt(parser, "lightshow", "idle_time_between_songs", "0", alt_section="ambient") or 0.0)),
                "idle_lights_mode": idle_mode,
                "idle_lights_channels": [
                    c for c in self._parse_int_list(self._get_opt(parser, "lightshow", "idle_lights_channels", "", alt_section="ambient"))
                    if 1 <= c <= channel_count
                ],
                "always_on_channels": [
                    c for c in self._parse_int_list(self._get_opt(parser, "lightshow", "always_on_channels", "-1", alt_section="ambient"))
                    if 1 <= c <= channel_count
                ],
                "always_off_channels": [
                    c for c in self._parse_int_list(self._get_opt(parser, "lightshow", "always_off_channels", "-1", alt_section="ambient"))
                    if 1 <= c <= channel_count
                ],
                "invert_channels": [
                    c for c in self._parse_int_list(self._get_opt(parser, "lightshow", "invert_channels", "-1", alt_section="ambient"))
                    if 1 <= c <= channel_count
                ],
                "decay_factor": float(self._get_opt(parser, "lightshow", "decay_factor", "0", alt_section="ambient") or 0.0),
                "attenuate_pct": float(self._get_opt(parser, "lightshow", "attenuate_pct", "0", alt_section="ambient") or 0.0),
                "sd_low": float(self._get_opt(parser, "lightshow", "SD_low", "0.5", alt_section="ambient") or 0.5),
                "sd_high": float(self._get_opt(parser, "lightshow", "SD_high", "0.75", alt_section="ambient") or 0.75),
                "light_delay": float(self._get_opt(parser, "lightshow", "light_delay", "0.0", alt_section="ambient") or 0.0),
                "audio_out_card": str(self._get_opt(parser, "lightshow", "audio_out_card", "default") or "default").strip(),
                "audio_in_card": str(self._get_opt(parser, "lightshow", "audio_in_card", "default") or "default").strip(),
                "log_level": log_level,
                "preshow": self._parse_show_config(self._get_opt(parser, "lightshow", "preshow_configuration", "")),
                "postshow": self._parse_show_config(self._get_opt(parser, "lightshow", "postshow_configuration", "")),
            },
            "ambient": {
                "channels": amb_channels_1based,
                "brightness": max(0.0, min(1.0, float(self._get_opt(parser, "ambient", "brightness", "1.0") or 1.0))),
            },
            "hardware": {
                "gpio_pins": gpio_pins,
                "pin_modes": str(self._get_opt(parser, "hardware", "pin_modes", "onoff") or "onoff").strip(),
                "active_low_mode": active_low,
                "pwm_range": int(float(self._get_opt(parser, "hardware", "pwm_range", "100") or 100)),
            },
            "audio_processing": {
                "chunk_size": int(float(self._get_opt(parser, "audio_processing", "chunk_size", "4096") or 4096)),
                "min_frequency": float(self._get_opt(parser, "audio_processing", "min_frequency", "20") or 20.0),
                "max_frequency": float(self._get_opt(parser, "audio_processing", "max_frequency", "15000") or 15000.0),
                "custom_channel_mapping": str(self._get_opt(parser, "audio_processing", "custom_channel_mapping", "") or "").strip(),
                "custom_channel_frequencies": str(self._get_opt(parser, "audio_processing", "custom_channel_frequencies", "") or "").strip(),
            },
            "custom_sequences": {
                "timing": int(float(self._get_opt(parser, "custom_sequences", "timing", "50") or 50)),
                "brightness_range": int(float(self._get_opt(parser, "custom_sequences", "brightness_range", "255") or 255)),
            },
            "buttons": {
                "enabled": self._parse_bool(self._get_opt(parser, "buttons", "enabled", "False"), False),
                "button_cooldown": int(float(self._get_opt(parser, "buttons", "button_cooldown", "5") or 5)),
                "audio_auto_shutoff": int(float(self._get_opt(parser, "buttons", "audio_auto_shutoff", "300") or 300)),
                "repeat_max_iterations": int(float(self._get_opt(parser, "buttons", "repeat_max_iterations", "10") or 10)),
                "repeat_hold_time": int(float(self._get_opt(parser, "buttons", "repeat_hold_time", "5") or 5)),
                "log_button_presses": self._parse_bool(self._get_opt(parser, "buttons", "log_button_presses", "True"), True),
            },
        }

    def update_config(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Validate and persist updated settings to overrides.cfg atomically, then reload config."""
        if not os.path.isfile(self.overrides_path) and os.path.isfile(self.defaults_path):
            shutil.copy2(self.defaults_path, self.overrides_path)

        parser = self._new_parser()
        if os.path.isfile(self.overrides_path):
            with open(self.overrides_path, "r", encoding="utf-8") as f:
                parser.read_file(f)

        # Clean up misplaced [lightshow] options if legacy overrides.cfg had them under [ambient]
        if parser.has_section("ambient"):
            for k in list(parser.options("ambient")):
                if k in LEGACY_AMBIENT_LIGHTSHOW_KEYS or k.lower() in {x.lower() for x in LEGACY_AMBIENT_LIGHTSHOW_KEYS}:
                    if parser.has_section("lightshow") and not parser.has_option("lightshow", k):
                        parser.set("lightshow", k, parser.get("ambient", k))
                    parser.remove_option("ambient", k)

        def ensure_section(sec: str) -> None:
            if not parser.has_section(sec):
                parser.add_section(sec)

        if "lightshow" in payload and payload["lightshow"] is not None:
            ls = payload["lightshow"]
            ensure_section("lightshow")
            raw_mode = ls["mode"]
            mode_str = raw_mode.value if hasattr(raw_mode, "value") else str(raw_mode)
            parser.set("lightshow", "mode", mode_str)
            parser.set("lightshow", "randomize_playlist", "yes" if ls["randomize_playlist"] else "no")
            parser.set("lightshow", "idle_time_between_songs", str(round(float(ls["idle_time_between_songs"]), 2)))
            raw_idle_mode = ls["idle_lights_mode"]
            idle_mode_str = raw_idle_mode.value if hasattr(raw_idle_mode, "value") else str(raw_idle_mode)
            parser.set("lightshow", "idle_lights_mode", idle_mode_str)
            idle_chs = [str(int(c)) for c in (ls.get("idle_lights_channels") or []) if int(c) > 0]
            parser.set("lightshow", "idle_lights_channels", ",".join(idle_chs))

            for key in ("always_on_channels", "always_off_channels", "invert_channels"):
                vals = [str(int(c)) for c in (ls.get(key) or []) if int(c) > 0]
                parser.set("lightshow", key, ",".join(vals) if vals else "-1")

            parser.set("lightshow", "decay_factor", str(ls["decay_factor"]))
            parser.set("lightshow", "attenuate_pct", str(ls["attenuate_pct"]))
            parser.set("lightshow", "SD_low", str(ls["sd_low"]))
            parser.set("lightshow", "SD_high", str(ls["sd_high"]))
            parser.set("lightshow", "light_delay", str(ls["light_delay"]))
            parser.set("lightshow", "audio_out_card", str(ls["audio_out_card"] or "default").strip())
            parser.set("lightshow", "audio_in_card", str(ls["audio_in_card"] or "default").strip())
            parser.set("lightshow", "log_level", str(ls["log_level"]).upper())

            if "preshow" in ls and ls["preshow"] is not None:
                parser.set("lightshow", "preshow_configuration", self._serialize_show_config(ls["preshow"]))
            if "postshow" in ls and ls["postshow"] is not None:
                parser.set("lightshow", "postshow_configuration", self._serialize_show_config(ls["postshow"]))

        if "ambient" in payload and payload["ambient"] is not None:
            amb = payload["ambient"]
            ensure_section("ambient")
            # Convert 1-based UI channels back to 0-based [ambient] channels on disk
            zero_based = [str(int(c) - 1) for c in (amb.get("channels") or []) if int(c) >= 1]
            parser.set("ambient", "channels", ",".join(zero_based))
            parser.set("ambient", "brightness", str(round(float(amb["brightness"]), 2)))

        if "hardware" in payload and payload["hardware"] is not None:
            hw = payload["hardware"]
            ensure_section("hardware")
            pins = [str(int(p)) for p in (hw.get("gpio_pins") or [])]
            if not pins:
                raise ValueError("gpio_pins cannot be empty")
            parser.set("hardware", "gpio_pins", ",".join(pins))
            parser.set("hardware", "pin_modes", str(hw["pin_modes"]).strip() or "onoff")
            parser.set("hardware", "active_low_mode", "yes" if hw["active_low_mode"] else "no")
            parser.set("hardware", "pwm_range", str(int(hw["pwm_range"])))

        if "audio_processing" in payload and payload["audio_processing"] is not None:
            ap = payload["audio_processing"]
            if float(ap["min_frequency"]) >= float(ap["max_frequency"]):
                raise ValueError("min_frequency must be less than max_frequency")
            ensure_section("audio_processing")
            parser.set("audio_processing", "chunk_size", str(int(ap["chunk_size"])))
            parser.set("audio_processing", "min_frequency", str(int(ap["min_frequency"]) if float(ap["min_frequency"]).is_integer() else ap["min_frequency"]))
            parser.set("audio_processing", "max_frequency", str(int(ap["max_frequency"]) if float(ap["max_frequency"]).is_integer() else ap["max_frequency"]))
            parser.set("audio_processing", "custom_channel_mapping", str(ap.get("custom_channel_mapping") or "").strip())
            parser.set("audio_processing", "custom_channel_frequencies", str(ap.get("custom_channel_frequencies") or "").strip())

        if "custom_sequences" in payload and payload["custom_sequences"] is not None:
            cs = payload["custom_sequences"]
            ensure_section("custom_sequences")
            parser.set("custom_sequences", "timing", str(int(cs["timing"])))
            parser.set("custom_sequences", "brightness_range", str(int(cs["brightness_range"])))

        if "buttons" in payload and payload["buttons"] is not None:
            bt = payload["buttons"]
            ensure_section("buttons")
            parser.set("buttons", "enabled", "True" if bt["enabled"] else "False")
            parser.set("buttons", "button_cooldown", str(int(bt["button_cooldown"])))
            parser.set("buttons", "audio_auto_shutoff", str(int(bt["audio_auto_shutoff"])))
            parser.set("buttons", "repeat_max_iterations", str(int(bt["repeat_max_iterations"])))
            parser.set("buttons", "repeat_hold_time", str(int(bt["repeat_hold_time"])))
            parser.set("buttons", "log_button_presses", "True" if bt["log_button_presses"] else "False")

        # Atomic write to overrides.cfg
        os.makedirs(os.path.dirname(self.overrides_path), exist_ok=True)
        tmp_path = f"{self.overrides_path}.tmp"
        with open(tmp_path, "w", encoding="utf-8", newline="\n") as f:
            parser.write(f)
        os.replace(tmp_path, self.overrides_path)

        # Reload in-memory configuration for API services
        self.api_config.cm.reload_config()
        self.api_config.config = self.api_config.cm.config
        self.api_config.lightshow = self.api_config.cm.lightshow
        self.api_config.hardware = self.api_config.cm.hardware
        self.api_config.audio_processing = self.api_config.cm.audio_processing

        log.info("Updated configuration written to %s", self.overrides_path)
        return self.get_config()


_config_service: Optional[ConfigService] = None


def set_config_service(service: ConfigService) -> None:
    """Set global ConfigService instance."""
    global _config_service
    _config_service = service


def get_config_service() -> ConfigService:
    """Get global ConfigService instance."""
    if _config_service is None:
        raise RuntimeError("ConfigService not initialized")
    return _config_service
