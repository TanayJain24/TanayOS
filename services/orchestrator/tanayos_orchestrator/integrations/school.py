"""school integration — see integrations/__init__.py for the plug-in contract."""
from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(prefix="/api/integrations/school", tags=["school"])
