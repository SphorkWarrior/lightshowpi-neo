import { useState, useEffect } from 'react';
import { config as configApi, auth as authApi } from '../services/api';
import '../styles/ConfigManager.css';

const TABS = [
  { id: 'playlist', label: '🎵 Playlist & Idle Time' },
  { id: 'ambient', label: '💡 Ambient & Channels' },
  { id: 'hardware', label: '⚡ Hardware & Relays' },
  { id: 'audio', label: '🎛️ Audio, FFT & Sequences' },
  { id: 'buttons', label: '🔘 Buttons & System' }
];

const IDLE_PRESETS = [0, 5, 10, 15, 30, 60, 120];

export default function ConfigManager({ onBack, onLogout }) {
  const [activeTab, setActiveTab] = useState('playlist');
  const [cfg, setCfg] = useState(null);
  const [gpioPinsText, setGpioPinsText] = useState('');
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [currentPassword, setCurrentPassword] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [pwSaving, setPwSaving] = useState(false);
  const [pwError, setPwError] = useState('');
  const [pwNotice, setPwNotice] = useState('');

  const handlePasswordChange = async (e) => {
    e.preventDefault();
    setPwError('');
    setPwNotice('');
    if (newPassword.length < 8) {
      setPwError('New password must be at least 8 characters');
      return;
    }
    if (newPassword !== confirmPassword) {
      setPwError('New passwords do not match');
      return;
    }
    setPwSaving(true);
    try {
      await authApi.changePassword(currentPassword, newPassword);
      setCurrentPassword('');
      setNewPassword('');
      setConfirmPassword('');
      setPwNotice('✓ Password updated successfully');
    } catch (err) {
      setPwError(err.message || 'Failed to update password');
    } finally {
      setPwSaving(false);
    }
  };

  useEffect(() => {
    loadConfig();
  }, []);

  const showNotice = (msg) => {
    setNotice(msg);
    setTimeout(() => {
      setNotice((prev) => (prev === msg ? '' : prev));
    }, 5000);
  };

  const loadConfig = async () => {
    setLoading(true);
    setError('');
    try {
      const data = await configApi.get();
      setCfg(data);
      setGpioPinsText((data.hardware?.gpio_pins || []).join(', '));
      setDirty(false);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  const updateSection = (section, patch) => {
    setCfg((prev) => ({
      ...prev,
      [section]: {
        ...prev[section],
        ...patch
      }
    }));
    setDirty(true);
  };

  const toggleChannelInList = (section, key, chNum) => {
    const current = cfg?.[section]?.[key] || [];
    const exists = current.includes(chNum);
    const next = exists
      ? current.filter((c) => c !== chNum)
      : [...current, chNum].sort((a, b) => a - b);
    updateSection(section, { [key]: next });
  };

  const updateShowSection = (which, patch) => {
    setCfg((prev) => ({
      ...prev,
      lightshow: {
        ...prev.lightshow,
        [which]: {
          ...prev.lightshow[which],
          ...patch
        }
      }
    }));
    setDirty(true);
  };

  const handleSave = async () => {
    if (!cfg) return;
    setError('');

    const parsedPins = gpioPinsText
      .split(',')
      .map((s) => parseInt(s.trim(), 10))
      .filter((n) => !Number.isNaN(n));

    if (parsedPins.length === 0) {
      setError('GPIO Pins cannot be empty (enter comma-separated pin numbers, e.g. 0,1,2,3,4,5,6,7).');
      setActiveTab('hardware');
      return;
    }

    if (Number(cfg.audio_processing.min_frequency) >= Number(cfg.audio_processing.max_frequency)) {
      setError('Min Frequency must be strictly less than Max Frequency.');
      setActiveTab('audio');
      return;
    }

    setSaving(true);
    try {
      const payload = {
        lightshow: cfg.lightshow,
        ambient: cfg.ambient,
        hardware: {
          ...cfg.hardware,
          gpio_pins: parsedPins
        },
        audio_processing: cfg.audio_processing,
        custom_sequences: cfg.custom_sequences,
        buttons: cfg.buttons
      };
      const updated = await configApi.update(payload);
      setCfg(updated);
      setGpioPinsText((updated.hardware?.gpio_pins || []).join(', '));
      setDirty(false);
      showNotice(
        'Configuration saved to overrides.cfg! Playlist/idle settings apply automatically on the next song; hardware/audio changes apply when starting the show.'
      );
    } catch (err) {
      setError(err.message);
    } finally {
      setSaving(false);
    }
  };

  const channelCount = cfg?.channel_count || 8;
  const channelIndices = Array.from({ length: channelCount }, (_, i) => i + 1);

  return (
    <div className="dashboard config-page">
      <header className="dashboard-header">
        <div className="header-brand">
          <h1>⚙️ Configuration</h1>
          <div className="sub-tabs">
            {TABS.map((tab) => (
              <button
                key={tab.id}
                type="button"
                className={`sub-tab-btn ${activeTab === tab.id ? 'active' : ''}`}
                onClick={() => setActiveTab(tab.id)}
              >
                {tab.label}
              </button>
            ))}
          </div>
        </div>
        <div className="header-actions">
          <button
            type="button"
            className="btn btn-success"
            onClick={handleSave}
            disabled={saving || loading || !cfg}
          >
            {saving ? '💾 Saving...' : dirty ? '💾 Save Changes *' : '💾 Save Changes'}
          </button>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={loadConfig}
            disabled={loading}
            title="Reload configuration from disk"
          >
            ↺ Reload
          </button>
          {onBack && (
            <button type="button" onClick={onBack} className="btn btn-secondary">
              ← Dashboard
            </button>
          )}
          <button type="button" onClick={onLogout} className="btn btn-secondary">
            Logout
          </button>
        </div>
      </header>

      {error && <div className="error-banner">{error}</div>}
      {notice && <div className="notice-banner">{notice}</div>}

      <div className="config-container">
        {loading || !cfg ? (
          <div className="loading">Loading configuration...</div>
        ) : (
          <>
            {/* TAB 1: Playlist & Idle Time */}
            {activeTab === 'playlist' && (
              <div className="config-grid">
                <div className="card config-card config-card-highlight">
                  <h2>⏸ Idle Time Between Songs</h2>
                  <p className="config-hint">
                    Pause between consecutive songs when playing a playlist. Clicking <strong>Skip</strong> bypasses the idle wait immediately.
                  </p>

                  <div className="form-group">
                    <label htmlFor="idle-seconds">Idle Duration (seconds, 0 = no pause)</label>
                    <div className="idle-input-row">
                      <input
                        id="idle-seconds"
                        type="number"
                        min="0"
                        max="600"
                        step="1"
                        value={cfg.lightshow.idle_time_between_songs}
                        onChange={(e) =>
                          updateSection('lightshow', {
                            idle_time_between_songs: Math.max(0, Number(e.target.value) || 0)
                          })
                        }
                      />
                      <span className="unit-label">sec</span>
                    </div>
                    <div className="preset-chips">
                      {IDLE_PRESETS.map((sec) => (
                        <button
                          key={sec}
                          type="button"
                          className={`chip-btn ${
                            Number(cfg.lightshow.idle_time_between_songs) === sec ? 'active' : ''
                          }`}
                          onClick={() =>
                            updateSection('lightshow', { idle_time_between_songs: sec })
                          }
                        >
                          {sec === 0 ? '0s (Off)' : `${sec}s`}
                        </button>
                      ))}
                    </div>
                  </div>

                  <div className="form-group">
                    <label>Lights During Idle Pause</label>
                    <div className="mode-toggle-pill">
                      {[
                        { id: 'off', label: '🌑 All Off' },
                        { id: 'on', label: '💡 All On' },
                        { id: 'custom', label: '✨ Selected Channels' }
                      ].map((opt) => (
                        <button
                          key={opt.id}
                          type="button"
                          className={`mode-pill-btn ${
                            cfg.lightshow.idle_lights_mode === opt.id ? 'active-custom' : ''
                          }`}
                          onClick={() =>
                            updateSection('lightshow', { idle_lights_mode: opt.id })
                          }
                        >
                          {opt.label}
                        </button>
                      ))}
                    </div>
                  </div>

                  {cfg.lightshow.idle_lights_mode === 'custom' && (
                    <div className="form-group">
                      <label>
                        Channels ON During Idle Pause (e.g. Ch 7 Santa / Ch 8 Christmas Tree)
                      </label>
                      <ChannelChips
                        channelIndices={channelIndices}
                        selected={cfg.lightshow.idle_lights_channels}
                        onToggle={(ch) =>
                          toggleChannelInList('lightshow', 'idle_lights_channels', ch)
                        }
                        onClear={() =>
                          updateSection('lightshow', { idle_lights_channels: [] })
                        }
                      />
                    </div>
                  )}
                </div>

                <div className="card config-card">
                  <h2>📋 Playlist &amp; Playback Behavior</h2>
                  <div className="form-group">
                    <label htmlFor="cfg-mode">Default Lightshow Mode</label>
                    <select
                      id="cfg-mode"
                      value={cfg.lightshow.mode}
                      onChange={(e) =>
                        updateSection('lightshow', { mode: e.target.value })
                      }
                    >
                      <option value="playlist">playlist (Play music from playlist)</option>
                      <option value="ambient">ambient (Steady lights, no music)</option>
                      <option value="audio-in">audio-in (Real-time audio input)</option>
                      <option value="stream-in">stream-in (Streaming audio input)</option>
                    </select>
                  </div>

                  <div className="toggle-row">
                    <div>
                      <strong>Shuffle / Randomize Playlist</strong>
                      <p className="config-hint mb-0">
                        Play songs in random order instead of sequential playlist order.
                      </p>
                    </div>
                    <label className="toggle-switch">
                      <input
                        type="checkbox"
                        checked={cfg.lightshow.randomize_playlist}
                        onChange={(e) =>
                          updateSection('lightshow', { randomize_playlist: e.target.checked })
                        }
                      />
                      <span className="toggle-slider"></span>
                    </label>
                  </div>
                </div>

                {/* Preshow & Postshow Editors */}
                <ShowSequenceCard
                  title="🎬 Preshow (Before Each Song)"
                  subtitle="Optional light transitions played right before each song starts."
                  showCfg={cfg.lightshow.preshow}
                  channelIndices={channelIndices}
                  onChange={(patch) => updateShowSection('preshow', patch)}
                />

                <ShowSequenceCard
                  title="🎞 Postshow (After Each Song)"
                  subtitle="Optional light transitions played right after each song finishes."
                  showCfg={cfg.lightshow.postshow}
                  channelIndices={channelIndices}
                  onChange={(patch) => updateShowSection('postshow', patch)}
                />
              </div>
            )}

            {/* TAB 2: Ambient & Channel Overrides */}
            {activeTab === 'ambient' && (
              <div className="config-grid">
                <div className="card config-card">
                  <h2>🌙 Ambient Mode Settings</h2>
                  <p className="config-hint">
                    Used when running LightShowPi in <strong>ambient</strong> mode (lights steady without music).
                  </p>

                  <div className="form-group">
                    <label>
                      Active Channels ({cfg.ambient.channels.length === 0 ? 'All Channels Active' : `${cfg.ambient.channels.length} selected`})
                    </label>
                    <ChannelChips
                      channelIndices={channelIndices}
                      selected={cfg.ambient.channels}
                      onToggle={(ch) => toggleChannelInList('ambient', 'channels', ch)}
                      onClear={() => updateSection('ambient', { channels: [] })}
                      clearLabel="All Channels"
                    />
                  </div>

                  <div className="form-group">
                    <label htmlFor="ambient-brightness">
                      Ambient Brightness: {Math.round(cfg.ambient.brightness * 100)}%
                    </label>
                    <input
                      id="ambient-brightness"
                      type="range"
                      min="0"
                      max="1"
                      step="0.05"
                      value={cfg.ambient.brightness}
                      onChange={(e) =>
                        updateSection('ambient', {
                          brightness: parseFloat(e.target.value)
                        })
                      }
                    />
                  </div>
                </div>

                <div className="card config-card">
                  <h2>🔧 Global Channel Overrides</h2>
                  <p className="config-hint">
                    Override individual channels across FFT, custom sequence, and preshow/postshow playback.
                  </p>

                  <div className="form-group">
                    <label>Always ON Channels</label>
                    <ChannelChips
                      channelIndices={channelIndices}
                      selected={cfg.lightshow.always_on_channels}
                      onToggle={(ch) =>
                        toggleChannelInList('lightshow', 'always_on_channels', ch)
                      }
                      onClear={() =>
                        updateSection('lightshow', { always_on_channels: [] })
                      }
                    />
                  </div>

                  <div className="form-group">
                    <label>Always OFF Channels</label>
                    <ChannelChips
                      channelIndices={channelIndices}
                      selected={cfg.lightshow.always_off_channels}
                      onToggle={(ch) =>
                        toggleChannelInList('lightshow', 'always_off_channels', ch)
                      }
                      onClear={() =>
                        updateSection('lightshow', { always_off_channels: [] })
                      }
                    />
                  </div>

                  <div className="form-group">
                    <label>Inverted Channels (ON when silent, OFF when triggered)</label>
                    <ChannelChips
                      channelIndices={channelIndices}
                      selected={cfg.lightshow.invert_channels}
                      onToggle={(ch) =>
                        toggleChannelInList('lightshow', 'invert_channels', ch)
                      }
                      onClear={() =>
                        updateSection('lightshow', { invert_channels: [] })
                      }
                    />
                  </div>
                </div>
              </div>
            )}

            {/* TAB 3: Hardware & Relays */}
            {activeTab === 'hardware' && (
              <div className="config-grid">
                <div className="card config-card">
                  <h2>⚡ GPIO &amp; Relay Hardware</h2>
                  <div className="warning-note">
                    ⚠ Changing GPIO pins or pin modes requires stopping and restarting the lightshow to take effect.
                  </div>

                  <div className="form-group">
                    <label htmlFor="pin-modes">Pin Mode</label>
                    <select
                      id="pin-modes"
                      value={
                        cfg.hardware.pin_modes === 'onoff' || cfg.hardware.pin_modes === 'pwm'
                          ? cfg.hardware.pin_modes
                          : 'custom'
                      }
                      onChange={(e) => {
                        if (e.target.value !== 'custom') {
                          updateSection('hardware', { pin_modes: e.target.value });
                        }
                      }}
                    >
                      <option value="onoff">onoff (Mechanical Relays — On/Off only)</option>
                      <option value="pwm">pwm (SSRs / Dimming supported)</option>
                      {cfg.hardware.pin_modes !== 'onoff' && cfg.hardware.pin_modes !== 'pwm' && (
                        <option value="custom">Per-pin ({cfg.hardware.pin_modes})</option>
                      )}
                    </select>
                  </div>

                  {cfg.hardware.pin_modes !== 'onoff' && cfg.hardware.pin_modes !== 'pwm' && (
                    <div className="form-group">
                      <label htmlFor="pin-modes-raw">Per-Pin Modes (comma-separated)</label>
                      <input
                        id="pin-modes-raw"
                        type="text"
                        value={cfg.hardware.pin_modes}
                        onChange={(e) =>
                          updateSection('hardware', { pin_modes: e.target.value })
                        }
                      />
                    </div>
                  )}

                  <div className="toggle-row form-group">
                    <div>
                      <strong>Active Low Mode</strong>
                      <p className="config-hint mb-0">
                        Enable for active-low mechanical relay boards (OFF = HIGH, ON = LOW).
                      </p>
                    </div>
                    <label className="toggle-switch">
                      <input
                        type="checkbox"
                        checked={cfg.hardware.active_low_mode}
                        onChange={(e) =>
                          updateSection('hardware', { active_low_mode: e.target.checked })
                        }
                      />
                      <span className="toggle-slider"></span>
                    </label>
                  </div>

                  <div className="form-group">
                    <label htmlFor="gpio-pins">GPIO Pins (WiringPi numbering, comma-separated)</label>
                    <input
                      id="gpio-pins"
                      type="text"
                      value={gpioPinsText}
                      onChange={(e) => {
                        setGpioPinsText(e.target.value);
                        setDirty(true);
                      }}
                      placeholder="0, 1, 2, 3, 4, 5, 6, 7"
                    />
                  </div>

                  <div className="form-group">
                    <label htmlFor="pwm-range">PWM Range</label>
                    <input
                      id="pwm-range"
                      type="number"
                      min="10"
                      max="1000"
                      value={cfg.hardware.pwm_range}
                      onChange={(e) =>
                        updateSection('hardware', {
                          pwm_range: parseInt(e.target.value, 10) || 100
                        })
                      }
                    />
                  </div>
                </div>
              </div>
            )}

            {/* TAB 4: Audio, FFT & Custom Sequences */}
            {activeTab === 'audio' && (
              <div className="config-grid">
                <div className="card config-card">
                  <h2>🎛️ Audio Devices &amp; FFT Tuning</h2>
                  <div className="form-two-col">
                    <div className="form-group">
                      <label htmlFor="audio-out-card">Audio Output Card (ALSA)</label>
                      <input
                        id="audio-out-card"
                        type="text"
                        value={cfg.lightshow.audio_out_card}
                        onChange={(e) =>
                          updateSection('lightshow', { audio_out_card: e.target.value })
                        }
                      />
                    </div>
                    <div className="form-group">
                      <label htmlFor="audio-in-card">Audio Input Card (ALSA)</label>
                      <input
                        id="audio-in-card"
                        type="text"
                        value={cfg.lightshow.audio_in_card}
                        onChange={(e) =>
                          updateSection('lightshow', { audio_in_card: e.target.value })
                        }
                      />
                    </div>
                  </div>

                  <div className="form-two-col">
                    <div className="form-group">
                      <label htmlFor="chunk-size">FFT Chunk Size</label>
                      <select
                        id="chunk-size"
                        value={cfg.audio_processing.chunk_size}
                        onChange={(e) =>
                          updateSection('audio_processing', {
                            chunk_size: parseInt(e.target.value, 10)
                          })
                        }
                      >
                        <option value={1024}>1024 (Fastest response)</option>
                        <option value={2048}>2048 (Balanced low CPU)</option>
                        <option value={4096}>4096 (Recommended default)</option>
                        <option value={8192}>8192 (Highest freq resolution)</option>
                      </select>
                    </div>
                    <div className="form-group">
                      <label htmlFor="light-delay">Light Delay (seconds)</label>
                      <input
                        id="light-delay"
                        type="number"
                        min="0"
                        max="5"
                        step="0.05"
                        value={cfg.lightshow.light_delay}
                        onChange={(e) =>
                          updateSection('lightshow', {
                            light_delay: parseFloat(e.target.value) || 0
                          })
                        }
                      />
                    </div>
                  </div>

                  <div className="form-two-col">
                    <div className="form-group">
                      <label htmlFor="min-freq">Min Frequency (Hz)</label>
                      <input
                        id="min-freq"
                        type="number"
                        min="1"
                        max="20000"
                        value={cfg.audio_processing.min_frequency}
                        onChange={(e) =>
                          updateSection('audio_processing', {
                            min_frequency: parseFloat(e.target.value) || 20
                          })
                        }
                      />
                    </div>
                    <div className="form-group">
                      <label htmlFor="max-freq">Max Frequency (Hz)</label>
                      <input
                        id="max-freq"
                        type="number"
                        min="100"
                        max="24000"
                        value={cfg.audio_processing.max_frequency}
                        onChange={(e) =>
                          updateSection('audio_processing', {
                            max_frequency: parseFloat(e.target.value) || 15000
                          })
                        }
                      />
                    </div>
                  </div>

                  <div className="form-two-col">
                    <div className="form-group">
                      <label htmlFor="sd-low">SD Low Threshold</label>
                      <input
                        id="sd-low"
                        type="number"
                        min="0"
                        max="5"
                        step="0.05"
                        value={cfg.lightshow.sd_low}
                        onChange={(e) =>
                          updateSection('lightshow', {
                            sd_low: parseFloat(e.target.value) || 0
                          })
                        }
                      />
                    </div>
                    <div className="form-group">
                      <label htmlFor="sd-high">SD High Threshold</label>
                      <input
                        id="sd-high"
                        type="number"
                        min="0"
                        max="5"
                        step="0.05"
                        value={cfg.lightshow.sd_high}
                        onChange={(e) =>
                          updateSection('lightshow', {
                            sd_high: parseFloat(e.target.value) || 0
                          })
                        }
                      />
                    </div>
                  </div>

                  <div className="form-two-col">
                    <div className="form-group">
                      <label htmlFor="decay-factor">Decay Factor (0 = off)</label>
                      <input
                        id="decay-factor"
                        type="number"
                        min="0"
                        max="1"
                        step="0.05"
                        value={cfg.lightshow.decay_factor}
                        onChange={(e) =>
                          updateSection('lightshow', {
                            decay_factor: parseFloat(e.target.value) || 0
                          })
                        }
                      />
                    </div>
                    <div className="form-group">
                      <label htmlFor="attenuate-pct">Attenuate % (0 = off)</label>
                      <input
                        id="attenuate-pct"
                        type="number"
                        min="0"
                        max="100"
                        step="1"
                        value={cfg.lightshow.attenuate_pct}
                        onChange={(e) =>
                          updateSection('lightshow', {
                            attenuate_pct: parseFloat(e.target.value) || 0
                          })
                        }
                      />
                    </div>
                  </div>

                  <div className="form-group">
                    <label htmlFor="custom-mapping">Custom Channel Mapping (optional, e.g. 1,2,3,4,4,3,2,1)</label>
                    <input
                      id="custom-mapping"
                      type="text"
                      value={cfg.audio_processing.custom_channel_mapping}
                      onChange={(e) =>
                        updateSection('audio_processing', {
                          custom_channel_mapping: e.target.value
                        })
                      }
                      placeholder="Leave blank for 1:1 mapping"
                    />
                  </div>

                  <div className="form-group">
                    <label htmlFor="custom-freqs">Custom Channel Frequencies (optional, comma-separated)</label>
                    <input
                      id="custom-freqs"
                      type="text"
                      value={cfg.audio_processing.custom_channel_frequencies}
                      onChange={(e) =>
                        updateSection('audio_processing', {
                          custom_channel_frequencies: e.target.value
                        })
                      }
                      placeholder="Leave blank for logarithmic auto-distribution"
                    />
                  </div>
                </div>

                <div className="card config-card">
                  <h2>✨ Custom Sequence Defaults</h2>
                  <div className="form-group">
                    <label htmlFor="seq-timing">Default Step Timing (ms)</label>
                    <select
                      id="seq-timing"
                      value={cfg.custom_sequences.timing}
                      onChange={(e) =>
                        updateSection('custom_sequences', {
                          timing: parseInt(e.target.value, 10)
                        })
                      }
                    >
                      <option value={25}>25 ms (40 fps)</option>
                      <option value={50}>50 ms (20 fps — Recommended for Pi Zero 2 W)</option>
                      <option value={100}>100 ms (10 fps)</option>
                      <option value={200}>200 ms (5 fps)</option>
                    </select>
                  </div>

                  <div className="form-group">
                    <label htmlFor="seq-brightness">Brightness Range (CSV max value)</label>
                    <input
                      id="seq-brightness"
                      type="number"
                      min="1"
                      max="255"
                      value={cfg.custom_sequences.brightness_range}
                      onChange={(e) =>
                        updateSection('custom_sequences', {
                          brightness_range: parseInt(e.target.value, 10) || 255
                        })
                      }
                    />
                  </div>
                </div>
              </div>
            )}

            {/* TAB 5: Buttons & System */}
            {activeTab === 'buttons' && (
              <div className="config-grid">
                <div className="card config-card">
                  <h2>🔘 Physical Button Settings</h2>
                  <div className="toggle-row form-group">
                    <div>
                      <strong>Enable Physical GPIO Buttons</strong>
                      <p className="config-hint mb-0">
                        Hardware button daemon service (requires buttonmanager service restart).
                      </p>
                    </div>
                    <label className="toggle-switch">
                      <input
                        type="checkbox"
                        checked={cfg.buttons.enabled}
                        onChange={(e) =>
                          updateSection('buttons', { enabled: e.target.checked })
                        }
                      />
                      <span className="toggle-slider"></span>
                    </label>
                  </div>

                  <div className="form-two-col">
                    <div className="form-group">
                      <label htmlFor="btn-cooldown">Button Cooldown (s)</label>
                      <input
                        id="btn-cooldown"
                        type="number"
                        min="0"
                        max="120"
                        value={cfg.buttons.button_cooldown}
                        onChange={(e) =>
                          updateSection('buttons', {
                            button_cooldown: parseInt(e.target.value, 10) || 0
                          })
                        }
                      />
                    </div>
                    <div className="form-group">
                      <label htmlFor="btn-shutoff">Audio Auto-Shutoff (s)</label>
                      <input
                        id="btn-shutoff"
                        type="number"
                        min="0"
                        max="7200"
                        value={cfg.buttons.audio_auto_shutoff}
                        onChange={(e) =>
                          updateSection('buttons', {
                            audio_auto_shutoff: parseInt(e.target.value, 10) || 0
                          })
                        }
                      />
                    </div>
                  </div>

                  <div className="form-two-col">
                    <div className="form-group">
                      <label htmlFor="btn-repeat-iter">Repeat Max Iterations</label>
                      <input
                        id="btn-repeat-iter"
                        type="number"
                        min="1"
                        max="1000"
                        value={cfg.buttons.repeat_max_iterations}
                        onChange={(e) =>
                          updateSection('buttons', {
                            repeat_max_iterations: parseInt(e.target.value, 10) || 10
                          })
                        }
                      />
                    </div>
                    <div className="form-group">
                      <label htmlFor="btn-repeat-hold">Repeat Hold Time (s)</label>
                      <input
                        id="btn-repeat-hold"
                        type="number"
                        min="1"
                        max="60"
                        value={cfg.buttons.repeat_hold_time}
                        onChange={(e) =>
                          updateSection('buttons', {
                            repeat_hold_time: parseInt(e.target.value, 10) || 5
                          })
                        }
                      />
                    </div>
                  </div>

                  <div className="toggle-row">
                    <strong>Log Button Presses</strong>
                    <label className="toggle-switch">
                      <input
                        type="checkbox"
                        checked={cfg.buttons.log_button_presses}
                        onChange={(e) =>
                          updateSection('buttons', { log_button_presses: e.target.checked })
                        }
                      />
                      <span className="toggle-slider"></span>
                    </label>
                  </div>
                </div>

                <div className="card config-card">
                  <h2>🪵 Logging &amp; File Info</h2>
                  <div className="form-group">
                    <label htmlFor="log-level">Lightshow Log Level</label>
                    <select
                      id="log-level"
                      value={cfg.lightshow.log_level}
                      onChange={(e) =>
                        updateSection('lightshow', { log_level: e.target.value })
                      }
                    >
                      <option value="DEBUG">DEBUG</option>
                      <option value="INFO">INFO</option>
                      <option value="WARNING">WARNING</option>
                      <option value="ERROR">ERROR</option>
                      <option value="CRITICAL">CRITICAL</option>
                    </select>
                  </div>

                  <div className="status-item">
                    <span className="label">Active Config File:</span>
                    <code className="value">{cfg.overrides_file}</code>
                  </div>
                </div>

                <div className="card config-card">
                  <h2>🔐 Account Security</h2>
                  <p className="config-hint">
                    Update your web interface login password (minimum 8 characters).
                  </p>
                  <form onSubmit={handlePasswordChange}>
                    <div className="form-group">
                      <label htmlFor="pw-current">Current Password</label>
                      <input
                        id="pw-current"
                        type="password"
                        value={currentPassword}
                        onChange={(e) => setCurrentPassword(e.target.value)}
                        required
                      />
                    </div>
                    <div className="form-group">
                      <label htmlFor="pw-new">New Password</label>
                      <input
                        id="pw-new"
                        type="password"
                        value={newPassword}
                        onChange={(e) => setNewPassword(e.target.value)}
                        minLength={8}
                        required
                      />
                    </div>
                    <div className="form-group">
                      <label htmlFor="pw-confirm">Confirm New Password</label>
                      <input
                        id="pw-confirm"
                        type="password"
                        value={confirmPassword}
                        onChange={(e) => setConfirmPassword(e.target.value)}
                        minLength={8}
                        required
                      />
                    </div>
                    {pwError && <div className="error-banner">{pwError}</div>}
                    {pwNotice && <div className="success-banner">{pwNotice}</div>}
                    <button type="submit" className="btn btn-primary" disabled={pwSaving}>
                      {pwSaving ? 'Updating...' : 'Update Password'}
                    </button>
                  </form>
                </div>
              </div>
            )}
          </>
        )}
      </div>
    </div>
  );
}

function ChannelChips({
  channelIndices,
  selected,
  onToggle,
  onClear,
  clearLabel = 'Clear'
}) {
  return (
    <div className="channel-chips-row">
      {channelIndices.map((ch) => {
        const active = (selected || []).includes(ch);
        return (
          <button
            key={ch}
            type="button"
            className={`channel-chip ${active ? 'active' : ''}`}
            onClick={() => onToggle(ch)}
          >
            Ch {ch}
          </button>
        );
      })}
      {onClear && (
        <button type="button" className="channel-chip clear-chip" onClick={onClear}>
          {clearLabel}
        </button>
      )}
    </div>
  );
}

function ShowSequenceCard({ title, subtitle, showCfg, channelIndices, onChange }) {
  const transitions = showCfg?.transitions || [];

  const handleToggleEnabled = (enabled) => {
    if (enabled && transitions.length === 0) {
      onChange({
        enabled: true,
        transitions: [
          { type: 'on', duration: 10, channel_control: {} },
          { type: 'off', duration: 1, channel_control: {} }
        ]
      });
    } else {
      onChange({ enabled });
    }
  };

  const handleUpdateTransition = (idx, patch) => {
    const next = transitions.map((t, i) => (i === idx ? { ...t, ...patch } : t));
    onChange({ transitions: next });
  };

  const handleAddTransition = () => {
    onChange({
      enabled: true,
      transitions: [...transitions, { type: 'on', duration: 5, channel_control: {} }]
    });
  };

  const handleRemoveTransition = (idx) => {
    const next = transitions.filter((_, i) => i !== idx);
    onChange({
      enabled: next.length > 0 ? showCfg.enabled : false,
      transitions: next
    });
  };

  const toggleOverrideChannel = (idx, modeKey, ch) => {
    const t = transitions[idx];
    const ctrl = { ...(t.channel_control || {}) };
    const oppositeKey = modeKey === 'on' ? 'off' : 'on';
    const curList = ctrl[modeKey] || [];
    const nextList = curList.includes(ch)
      ? curList.filter((x) => x !== ch)
      : [...curList, ch].sort((a, b) => a - b);

    if (nextList.length > 0) {
      ctrl[modeKey] = nextList;
    } else {
      delete ctrl[modeKey];
    }
    if (ctrl[oppositeKey]) {
      ctrl[oppositeKey] = ctrl[oppositeKey].filter((x) => x !== ch);
      if (ctrl[oppositeKey].length === 0) delete ctrl[oppositeKey];
    }
    handleUpdateTransition(idx, { channel_control: ctrl });
  };

  return (
    <div className="card config-card">
      <div className="toggle-row mb-md">
        <div>
          <h2 className="mb-xs">{title}</h2>
          <p className="config-hint mb-0">{subtitle}</p>
        </div>
        <label className="toggle-switch">
          <input
            type="checkbox"
            checked={Boolean(showCfg?.enabled)}
            onChange={(e) => handleToggleEnabled(e.target.checked)}
          />
          <span className="toggle-slider"></span>
        </label>
      </div>

      {showCfg?.enabled ? (
        <div className="transitions-list">
          {transitions.map((t, idx) => (
            <div key={idx} className="transition-row">
              <div className="transition-main">
                <span className="transition-index">#{idx + 1}</span>
                <select
                  value={t.type}
                  onChange={(e) => handleUpdateTransition(idx, { type: e.target.value })}
                >
                  <option value="on">All Lights ON</option>
                  <option value="off">All Lights OFF</option>
                </select>
                <div className="idle-input-row">
                  <input
                    type="number"
                    min="0"
                    max="600"
                    step="1"
                    value={t.duration}
                    onChange={(e) =>
                      handleUpdateTransition(idx, {
                        duration: Math.max(0, Number(e.target.value) || 0)
                      })
                    }
                  />
                  <span className="unit-label">s</span>
                </div>
                <button
                  type="button"
                  className="btn btn-sm btn-danger"
                  onClick={() => handleRemoveTransition(idx)}
                  title="Remove transition"
                >
                  ✕
                </button>
              </div>
              <div className="transition-overrides">
                <span className="override-label">
                  {t.type === 'on' ? 'Keep OFF during ON:' : 'Keep ON during OFF:'}
                </span>
                <div className="channel-chips-row compact">
                  {channelIndices.map((ch) => {
                    const targetKey = t.type === 'on' ? 'off' : 'on';
                    const isOverridden = (t.channel_control?.[targetKey] || []).includes(ch);
                    return (
                      <button
                        key={ch}
                        type="button"
                        className={`channel-chip chip-xs ${isOverridden ? 'active' : ''}`}
                        onClick={() => toggleOverrideChannel(idx, targetKey, ch)}
                      >
                        Ch {ch}
                      </button>
                    );
                  })}
                </div>
              </div>
            </div>
          ))}

          <button
            type="button"
            className="btn btn-sm btn-secondary"
            onClick={handleAddTransition}
          >
            + Add Transition
          </button>
        </div>
      ) : (
        <div className="disabled-placeholder">
          Disabled (enable above to add transitions)
        </div>
      )}
    </div>
  );
}
