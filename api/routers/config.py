"""
Configuration Management API Router.

Exposes LightShowPi configuration settings (idle time between songs,
preshow/postshow, ambient mode, channel overrides, hardware/relay settings,
FFT/audio processing, custom sequence defaults, and buttons) to the Web UI.
"""

import logging

from fastapi import APIRouter, Depends, HTTPException, status

from api.core.auth import get_current_user, require_admin
from api.models.schemas import AppConfigResponse, AppConfigUpdate
from api.services.config_service import ConfigService, get_config_service

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/config", tags=["Configuration"])


def get_service() -> ConfigService:
    """Dependency to get ConfigService."""
    try:
        return get_config_service()
    except RuntimeError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Config service not initialized",
        )


@router.get("", response_model=AppConfigResponse)
async def get_configuration(
    service: ConfigService = Depends(get_service),
    current_user: dict = Depends(get_current_user),
):
    """Get current effective LightShowPi configuration."""
    return service.get_config()


@router.put("", response_model=AppConfigResponse)
async def update_configuration(
    payload: AppConfigUpdate,
    service: ConfigService = Depends(get_service),
    current_user: dict = Depends(require_admin),
):
    """Update LightShowPi configuration and persist to overrides.cfg."""
    try:
        updated = service.update_config(payload.model_dump(exclude_unset=True))
        log.info("Configuration updated by %s", current_user["username"])
        return updated
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except Exception as e:
        log.error("Failed to update configuration: %s", e)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to update configuration: {str(e)}",
        )
