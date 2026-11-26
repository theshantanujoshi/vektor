"""M2-A local FastAPI projection and web dashboard layer over frozen M1 seams."""

from runlens.web.app import create_app
from runlens.web.projections import ProjectionService

__all__ = ["ProjectionService", "create_app"]
