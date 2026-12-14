"""
LightShowPi Neo - FastAPI Backend

Main application file for the optional FastAPI backend that provides
web UI, scheduling, analytics, and remote control capabilities.
"""

import asyncio
import os
import sys
import time
import logging
from pathlib import Path
from fastapi import FastAPI, Depends, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from contextlib import asynccontextmanager

# Add py directory to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'py'))

from api.core.database import init_database
from api.core.config import APIConfig, get_api_config
from api.core.auth import AuthManager, get_current_user, password_problem
from api.core.rate_limit import RateLimiter, client_ip
from api.core.frontend import (
    add_frontend_routes,
    frontend_index,
    index_response,
    resolve_dist_dir,
)
from api.models.schemas import (
    UserLogin, Token, SystemHealth, LightshowState, PasswordChangeRequest
)
from api.routers import (
    lightshow,
    schedules,
    buttons,
    songs,
    playlists,
    test_mode,
    config as config_router,
)
from api.services.lightshow_manager import LightshowManager
from api.services.test_mode_manager import TestModeManager, set_test_mode_manager
from api.services.scheduler import SchedulerService
from api.services.button_manager import ButtonManagerService
from api.services.media_service import MediaService, set_media_service
from api.services.config_service import ConfigService, set_config_service

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
log = logging.getLogger(__name__)

# Global instances
db = None
auth_manager = None
api_config = None
lightshow_manager = None
test_mode_manager = None
scheduler_service = None
button_manager = None
media_service = None
config_service = None
_frontend_index: Path | None = None

# 5 failed login attempts per minute per client IP
login_limiter = RateLimiter(max_events=5, window_s=60.0)

# API version
API_VERSION = "1.1.0"


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Lifecycle manager for FastAPI app."""
    global db, auth_manager, api_config, lightshow_manager, scheduler_service, button_manager, media_service, config_service

    app.state.start_time = time.time()
    log.info("Starting LightShowPi Neo API...")

    # Load configuration
    api_config = get_api_config()
    config_service = ConfigService(api_config)
    set_config_service(config_service)

    if not api_config.enabled:
        log.warning("API is not enabled in configuration. Set api.enabled=true to use the API.")

    # Initialize database
    db = init_database(api_config.db_path if api_config.db_path else None)
    auth_manager = AuthManager(db)

    # Check if we need to create a default admin user
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) FROM users")
        user_count = cursor.fetchone()[0]

        if user_count == 0:
            default_password = os.getenv("ADMIN_PASSWORD", "admin123")
            auth_manager.create_user("admin", default_password)
            log.warning(f"Created default admin user with password '{default_password}'")
            log.warning("PLEASE CHANGE THIS PASSWORD IMMEDIATELY!")

    # Initialize media service (songs, playlists, custom sequences)
    media_service = MediaService(db, api_config)
    set_media_service(media_service)
    log.info("Media service initialized")

    # Initialize lightshow manager and test mode manager
    lightshow_manager = LightshowManager(api_config)
    lightshow.set_manager(lightshow_manager)
    test_mode_manager = TestModeManager(api_config, lightshow_manager)
    set_test_mode_manager(test_mode_manager)

    # Initialize button manager
    button_config = {
        'button_manager': {
            'enabled': True,
            'audio_timeout': 300,
            'cooldown': 5
        }
    }
    button_manager = ButtonManagerService(button_config, lightshow_manager)
    buttons.set_button_manager(button_manager)
    log.info("Button manager service initialized")

    # Initialize and start scheduler
    scheduler_service = SchedulerService(db, lightshow_manager)
    schedules.set_scheduler(scheduler_service)
    scheduler_service.start()
    log.info("Scheduler service started")

    log.info(f"LightShowPi Neo API {API_VERSION} started successfully")

    yield

    # Shutdown
    log.info("Shutting down LightShowPi Neo API...")

    if scheduler_service:
        scheduler_service.stop()
        log.info("Scheduler service stopped")

    if test_mode_manager and test_mode_manager.is_active():
        test_mode_manager.exit(reason="API shutdown")

    if lightshow_manager:
        lightshow_manager.stop(graceful=True)


# Create FastAPI app
app = FastAPI(
    title="LightShowPi Neo API",
    description="Modern API for controlling LightShowPi synchronized Christmas lights",
    version=API_VERSION,
    lifespan=lifespan
)

# Add CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include routers
app.include_router(lightshow.router)
app.include_router(schedules.router)
app.include_router(buttons.router, prefix="/api")
app.include_router(buttons.router, include_in_schema=False)
app.include_router(songs.router)
app.include_router(playlists.router)
app.include_router(test_mode.router)
app.include_router(config_router.router)


def get_db():
    """Dependency for getting database instance."""
    global db
    if db is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database not initialized"
        )
    return db


def get_auth_manager(database=Depends(get_db)):
    """Dependency for getting auth manager."""
    return AuthManager(database)


@app.post("/api/auth/login", response_model=Token, tags=["Authentication"])
async def login(
    credentials: UserLogin,
    request: Request = None,
    auth_mgr: AuthManager = Depends(get_auth_manager)
):
    """Authenticate and receive a JWT token."""
    ip = client_ip(request) if request is not None else "unknown"
    retry_after = login_limiter.retry_after(ip)
    if retry_after > 0:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed login attempts. Try again shortly.",
            headers={"Retry-After": str(max(1, int(retry_after + 0.999)))},
        )

    user = auth_mgr.authenticate_user(
        credentials.username,
        credentials.password
    )

    if not user:
        login_limiter.record(ip)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    access_token = auth_mgr.create_access_token(
        data={"sub": user['username'], "user_id": user['id']}
    )

    return {"access_token": access_token, "token_type": "bearer"}


@app.get("/api/auth/me", tags=["Authentication"])
async def get_authenticated_user(current_user: dict = Depends(get_current_user)):
    """Verify the current JWT session token and return the authenticated user."""
    return {
        "authenticated": True,
        "username": current_user["username"],
        "user_id": current_user.get("id"),
    }


@app.post("/api/auth/password", tags=["Authentication"])
async def change_password(
    payload: PasswordChangeRequest,
    current_user: dict = Depends(get_current_user),
    auth_mgr: AuthManager = Depends(get_auth_manager),
):
    """Change the currently authenticated user's password."""
    user = auth_mgr.authenticate_user(current_user["username"], payload.current_password)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Current password is incorrect",
        )

    problem = password_problem(payload.new_password)
    if problem:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=problem,
        )

    auth_mgr.set_password(current_user["username"], payload.new_password)
    return {"message": "Password updated successfully"}


@app.get("/api/health", response_model=SystemHealth, tags=["System"])
async def health_check():
    """Get system health status."""
    start_time = getattr(app.state, 'start_time', time.time())
    state_val = LightshowState.IDLE
    if lightshow_manager:
        try:
            state_val = LightshowState(lightshow_manager.get_status()["state"])
        except Exception:
            state_val = LightshowState.IDLE

    return {
        "api_version": API_VERSION,
        "uptime": time.time() - start_time,
        "lightshow_state": state_val,
        "database_ok": db is not None,
        "clients_online": 0
    }


@app.get("/", tags=["Info"])
async def root():
    """Serve built web UI if present, otherwise return API info JSON."""
    if _frontend_index is not None:
        return index_response(_frontend_index)
    return {
        "name": "LightShowPi Neo API",
        "version": API_VERSION,
        "docs": "/docs",
        "health": "/api/health"
    }


def _resolve_initial_web_dist() -> str:
    if os.getenv("SYNCHRONIZED_LIGHTS_HOME"):
        try:
            return get_api_config().web_dist
        except Exception:
            pass
    return os.getenv("LIGHTSHOWPI_WEB_DIST", "")


_frontend_index = add_frontend_routes(app, resolve_dist_dir(_resolve_initial_web_dist()))


async def _serve_dual_ports(host: str, api_port: int, web_port: int):
    """Run one FastAPI app on both the API port and web UI port in one process."""
    import uvicorn

    api_server = uvicorn.Server(
        uvicorn.Config(app, host=host, port=api_port, log_level="info", access_log=False)
    )
    web_server = uvicorn.Server(
        uvicorn.Config(
            app,
            host=host,
            port=web_port,
            log_level="info",
            access_log=False,
            lifespan="off",
        )
    )

    # Let api_server own OS signal handling and propagate shutdown to web_server
    web_server.install_signal_handlers = lambda: None
    orig_handle_exit = api_server.handle_exit

    def _handle_both_exit(sig, frame):
        orig_handle_exit(sig, frame)
        web_server.handle_exit(sig, frame)

    api_server.handle_exit = _handle_both_exit
    await asyncio.gather(api_server.serve(), web_server.serve())


if __name__ == "__main__":
    import uvicorn

    config = get_api_config()

    if not config.enabled:
        print("ERROR: API is not enabled in configuration")
        print("Set api.enabled=true in config/overrides.cfg to use the API")
        sys.exit(1)

    print(f"Starting LightShowPi Neo API on {config.host}:{config.port}")
    if _frontend_index is not None and config.web_port > 0 and config.web_port != config.port:
        print(f"Serving Web UI on {config.host}:{config.web_port} and {config.host}:{config.port}")
    print(f"Docs available at: http://{config.host}:{config.port}/docs")

    if config.web_port > 0 and config.web_port != config.port:
        asyncio.run(_serve_dual_ports(config.host, config.port, config.web_port))
    else:
        uvicorn.run(
            app,
            host=config.host,
            port=config.port,
            reload=False,
            log_level="info",
            access_log=False,
        )
