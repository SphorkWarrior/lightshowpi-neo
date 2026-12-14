import { useState, useEffect } from 'react';
import { testMode as testModeApi, lightshow as lightshowApi } from '../services/api';
import '../styles/ConfigManager.css';

export default function RelayTestPanel({ onBack, onLogout }) {
  const [status, setStatus] = useState(null);
  const [lightshowState, setLightshowState] = useState(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  const loadStatus = async () => {
    try {
      const [tm, ls] = await Promise.all([
        testModeApi.getStatus(),
        lightshowApi.getStatus()
      ]);
      setStatus(tm);
      setLightshowState(ls);
      setError('');
    } catch (err) {
      setError(err.message || 'Failed to load test mode status');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadStatus();
    const timer = setInterval(() => {
      if (!document.hidden) {
        loadStatus();
      }
    }, 3000);
    return () => clearInterval(timer);
  }, []);

  const runAction = async (fn, successMsg = '') => {
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const next = await fn();
      setStatus(next);
      if (successMsg) setNotice(successMsg);
    } catch (err) {
      setError(err.message || 'Test mode command failed');
    } finally {
      setBusy(false);
    }
  };

  const isPlaying = lightshowState?.state === 'playing' || lightshowState?.state === 'starting';
  const active = Boolean(status?.active);
  const channels = status?.channels || [];

  const formatRemaining = (secs) => {
    if (secs === null || secs === undefined) return '';
    const s = Math.max(0, Math.round(secs));
    const m = Math.floor(s / 60);
    const rem = s % 60;
    return `${m}:${String(rem).padStart(2, '0')}`;
  };

  return (
    <div className="dashboard">
      <header className="dashboard-header">
        <div className="header-nav-left">
          <button onClick={onBack} className="btn btn-secondary">
            ← Dashboard
          </button>
          <h1>🧪 Relay &amp; Channel Test Mode</h1>
        </div>
        <div className="header-actions">
          {active ? (
            <button
              onClick={() => runAction(() => testModeApi.exit(), 'Test mode exited (all channels OFF)')}
              className="btn btn-danger"
              disabled={busy}
            >
              ■ Exit Test Mode
            </button>
          ) : (
            <button
              onClick={() => runAction(() => testModeApi.enter(), 'Test mode entered (all channels OFF)')}
              className="btn btn-success"
              disabled={busy || isPlaying}
            >
              ▶ Enter Test Mode
            </button>
          )}
          <button onClick={onLogout} className="btn btn-secondary">
            Logout
          </button>
        </div>
      </header>

      <div className="config-container">
        {error && <div className="error-banner">{error}</div>}
        {notice && <div className="success-banner">{notice}</div>}
        {isPlaying && (
          <div className="warning-banner">
            A lightshow is currently active ({lightshowState?.state}). Stop the lightshow before entering Relay Test Mode.
          </div>
        )}

        {loading ? (
          <div className="loading">Loading test mode status...</div>
        ) : !active ? (
          <div className="card config-card config-card-highlight">
            <h2>Verify Relays &amp; Wiring</h2>
            <p className="config-hint">
              Enter Test Mode to toggle each relay channel individually, switch all channels ON/OFF,
              or run a single test pattern cycle without playing audio. Test mode automatically exits
              and releases GPIO pins after inactivity.
            </p>
            <div>
              <button
                onClick={() => runAction(() => testModeApi.enter(), 'Test mode entered')}
                className="btn btn-primary"
                disabled={busy || isPlaying}
              >
                ▶ Enter Relay Test Mode
              </button>
            </div>
          </div>
        ) : (
          <div className="config-grid">
            <div className="card config-card config-card-highlight">
              <div className="toggle-row mb-md">
                <div>
                  <h2 className="mb-xs">Individual Relay Channels</h2>
                  <p className="config-hint mb-0">
                    Click a channel to toggle it ON or OFF ({channels.length} channels configured).
                  </p>
                </div>
                {status?.seconds_remaining != null && (
                  <span className="status-badge status-scheduled">
                    Auto-exit in {formatRemaining(status.seconds_remaining)}
                  </span>
                )}
              </div>

              <div className="channel-chips-row">
                {channels.map((level, idx) => {
                  const isOn = level > 0.5;
                  return (
                    <button
                      key={idx}
                      type="button"
                      disabled={busy}
                      className={`channel-chip ${isOn ? 'active' : ''}`}
                      onClick={() => runAction(() => testModeApi.setChannel(idx, !isOn, 1.0))}
                    >
                      Ch {idx + 1}: {isOn ? 'ON' : 'OFF'}
                    </button>
                  );
                })}
              </div>
            </div>

            <div className="card config-card">
              <h2>Master Controls &amp; Patterns</h2>
              <p className="config-hint">
                Quickly energize or clear all relays, or run one test sweep (all channels return OFF afterward).
              </p>

              <div className="channel-chips-row">
                <button
                  type="button"
                  className="btn btn-success"
                  disabled={busy}
                  onClick={() => runAction(() => testModeApi.setAll(true), 'All channels turned ON')}
                >
                  💡 All ON
                </button>
                <button
                  type="button"
                  className="btn btn-secondary"
                  disabled={busy}
                  onClick={() => runAction(() => testModeApi.setAll(false), 'All channels turned OFF')}
                >
                  🌑 All OFF
                </button>
              </div>

              <div className="channel-chips-row">
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={busy}
                  onClick={() => runAction(() => testModeApi.runPattern('flash'), 'Flash cycle complete')}
                >
                  ⚡ Flash Each
                </button>
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={busy}
                  onClick={() => runAction(() => testModeApi.runPattern('step'), 'Step build complete')}
                >
                  🪜 Step All
                </button>
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={busy}
                  onClick={() => runAction(() => testModeApi.runPattern('cylon'), 'Cylon sweep complete')}
                >
                  🔁 Cylon Sweep
                </button>
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
