import { useState, useEffect } from 'react';
import Login from './components/Login';
import Dashboard from './components/Dashboard';
import { auth } from './services/api';
import './App.css';

export default function App() {
  const [authenticated, setAuthenticated] = useState(false);
  const [loading, setLoading] = useState(true);
  const [sessionMessage, setSessionMessage] = useState('');

  useEffect(() => {
    let cancelled = false;

    const checkSession = async () => {
      const valid = await auth.verifySession();
      if (!cancelled) {
        setAuthenticated(valid);
        setLoading(false);
      }
    };

    const handleUnauthorized = (event) => {
      if (!cancelled) {
        setAuthenticated(false);
        setSessionMessage(event?.detail?.reason || 'Session expired. Please log in again.');
      }
    };

    window.addEventListener('auth:unauthorized', handleUnauthorized);
    checkSession();

    return () => {
      cancelled = true;
      window.removeEventListener('auth:unauthorized', handleUnauthorized);
    };
  }, []);

  const handleLogin = () => {
    setSessionMessage('');
    setAuthenticated(true);
  };

  const handleLogout = () => {
    auth.logout();
    setSessionMessage('');
    setAuthenticated(false);
  };

  if (loading) {
    return <div className="app-loading">Verifying session...</div>;
  }

  return (
    <div className="app">
      {authenticated ? (
        <Dashboard onLogout={handleLogout} />
      ) : (
        <Login onLogin={handleLogin} sessionMessage={sessionMessage} />
      )}
    </div>
  );
}
