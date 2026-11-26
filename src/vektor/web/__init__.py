"""M2-A local FastAPI projection and web dashboard layer over frozen M1 seams."""

from vektor.web.app import create_app
from vektor.web.projections import ProjectionService

__all__ = ["ProjectionService", "create_app"]
