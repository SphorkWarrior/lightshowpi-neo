"""
Authentication and authorization for LightShowPi Neo API.

Provides secure password hashing, JWT token generation, and
IP-based access control.
"""

import os
import secrets
import sqlite3
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional, List
import json

import bcrypt
import jwt
from jwt.exceptions import InvalidTokenError, ExpiredSignatureError
from fastapi import HTTPException, Security, Depends, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials

log = logging.getLogger(__name__)

MIN_PASSWORD_LENGTH = 8
_REPO_ROOT = Path(__file__).resolve().parents[2]


def _default_secret_path() -> Path:
    home = os.getenv("SYNCHRONIZED_LIGHTS_HOME")
    base = Path(home) if home else _REPO_ROOT
    return base / "data" / ".jwt_secret"


def _load_or_create_jwt_secret(secret_path: Optional[Path] = None) -> str:
    """Return JWT secret from env var or persist a generated key in data/.jwt_secret."""
    env_secret = os.getenv("JWT_SECRET_KEY", "").strip()
    if env_secret:
        return env_secret

    path = secret_path or _default_secret_path()
    try:
        if path.is_file():
            existing = path.read_text(encoding="utf-8").strip()
            if existing:
                return existing
    except OSError as e:
        log.warning("Could not read JWT secret file %s: %s", path, e)

    generated = secrets.token_urlsafe(48)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(generated, encoding="utf-8")
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    except OSError as e:
        log.warning("Could not persist JWT secret to %s: %s", path, e)
    return generated


def password_problem(password: str) -> Optional[str]:
    """Return a validation error message if password is invalid, else None."""
    if not password or not isinstance(password, str):
        return "Password must not be empty"
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"Password must be at least {MIN_PASSWORD_LENGTH} characters"
    return None


# JWT configuration
SECRET_KEY = _load_or_create_jwt_secret()
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60 * 24  # 24 hours

security = HTTPBearer(auto_error=False)


class AuthManager:
    """Manages authentication and authorization."""

    def __init__(self, db):
        """
        Initialize auth manager.

        Args:
            db: Database instance
        """
        self.db = db

    @staticmethod
    def hash_password(password: str) -> str:
        """
        Hash a password using bcrypt.

        Args:
            password: Plain text password

        Returns:
            str: Hashed password
        """
        salt = bcrypt.gensalt()
        hashed = bcrypt.hashpw(password.encode('utf-8'), salt)
        return hashed.decode('utf-8')

    @staticmethod
    def verify_password(plain_password: str, hashed_password: str) -> bool:
        """
        Verify a password against its hash.

        Args:
            plain_password: Plain text password
            hashed_password: Hashed password from database

        Returns:
            bool: True if password matches
        """
        return bcrypt.checkpw(
            plain_password.encode('utf-8'),
            hashed_password.encode('utf-8')
        )

    def create_user(self, username: str, password: str, allowed_ips: Optional[List[str]] = None) -> int:
        """
        Create a new user.

        Args:
            username: Unique username
            password: Plain text password (will be hashed)
            allowed_ips: Optional list of allowed IP addresses

        Returns:
            int: User ID

        Raises:
            ValueError: If username already exists
        """
        password_hash = self.hash_password(password)
        allowed_ips_json = json.dumps(allowed_ips) if allowed_ips else None

        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute("""
                    INSERT INTO users (username, password_hash, allowed_ips)
                    VALUES (?, ?, ?)
                """, (username, password_hash, allowed_ips_json))
                user_id = cursor.lastrowid
                log.info(f"Created user: {username} (ID: {user_id})")
                return user_id
            except sqlite3.IntegrityError:
                raise ValueError(f"Username '{username}' already exists")

    def authenticate_user(self, username: str, password: str, client_ip: Optional[str] = None) -> Optional[dict]:
        """
        Authenticate a user.

        Args:
            username: Username
            password: Plain text password
            client_ip: Optional client IP for IP whitelist check

        Returns:
            dict: User data if authenticated, None otherwise
        """
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT id, username, password_hash, allowed_ips
                FROM users
                WHERE username = ?
            """, (username,))
            user = cursor.fetchone()

        if not user:
            log.warning(f"Authentication failed: user not found: {username}")
            return None

        if not self.verify_password(password, user['password_hash']):
            log.warning(f"Authentication failed: invalid password for user: {username}")
            return None

        # Check IP whitelist if configured
        if user['allowed_ips']:
            allowed_ips = json.loads(user['allowed_ips'])
            if client_ip and client_ip not in allowed_ips:
                log.warning(f"Authentication failed: IP {client_ip} not in whitelist for user: {username}")
                return None

        log.info(f"User authenticated: {username}")
        return {
            'id': user['id'],
            'username': user['username'],
            'allowed_ips': json.loads(user['allowed_ips']) if user['allowed_ips'] else None
        }

    def set_password(self, username: str, new_password: str) -> bool:
        """
        Update an existing user's password hash.

        Returns:
            bool: True if the user existed and was updated, False otherwise
        """
        password_hash = self.hash_password(new_password)
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE users SET password_hash = ? WHERE username = ?",
                (password_hash, username),
            )
            updated = cursor.rowcount > 0
        if updated:
            log.info(f"Updated password for user: {username}")
        return updated

    @staticmethod
    def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
        """
        Create a JWT access token.

        Args:
            data: Data to encode in token
            expires_delta: Optional expiration time

        Returns:
            str: JWT token
        """
        to_encode = data.copy()
        now = datetime.now(timezone.utc)
        if expires_delta:
            expire = now + expires_delta
        else:
            expire = now + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)

        to_encode.update({"exp": expire})
        encoded_jwt = jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)
        return encoded_jwt

    @staticmethod
    def decode_token(token: str) -> dict:
        """
        Decode and validate a JWT token.

        Args:
            token: JWT token

        Returns:
            dict: Token payload

        Raises:
            HTTPException: If token is invalid or expired
        """
        try:
            payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
            return payload
        except ExpiredSignatureError:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Token has expired",
                headers={"WWW-Authenticate": "Bearer"},
            )
        except InvalidTokenError:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Could not validate credentials",
                headers={"WWW-Authenticate": "Bearer"},
            )
        except Exception as e:
            log.error(f"Unexpected error decoding token: {e}")
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Could not validate credentials",
                headers={"WWW-Authenticate": "Bearer"},
            )

    @staticmethod
    def generate_client_key() -> str:
        """
        Generate a secure random key for client authentication.

        Returns:
            str: Random key
        """
        return secrets.token_urlsafe(32)


async def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Security(security)
) -> dict:
    """
    Dependency for getting the current authenticated user.

    Args:
        credentials: HTTP Bearer credentials

    Returns:
        dict: Current user data

    Raises:
        HTTPException: If authentication fails
    """
    if credentials is None or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token = credentials.credentials
    payload = AuthManager.decode_token(token)  # Use static method
    username = payload.get("sub")

    if username is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not validate credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return {"username": username, "id": payload.get("user_id")}


def require_admin(current_user: dict = Depends(get_current_user)) -> dict:
    """
    Dependency for requiring admin access.

    For now, all authenticated users are admins (as per requirements).
    This can be extended in the future for role-based access.

    Args:
        current_user: Current authenticated user

    Returns:
        dict: Current user data
    """
    # All users are admins for now
    return current_user


if __name__ == "__main__":
    # Test password hashing
    password = "test_password_123"
    hashed = AuthManager.hash_password(password)
    print(f"Hashed: {hashed}")
    print(f"Verified: {AuthManager.verify_password(password, hashed)}")
    print(f"Wrong password: {AuthManager.verify_password('wrong', hashed)}")

    # Test key generation
    key = AuthManager.generate_client_key()
    print(f"Client key: {key}")
