"""FastAPI transport shell; application dependencies are injected by the host."""

from .app import ApiServices, app, create_api_app

__all__ = ["ApiServices", "app", "create_api_app"]
