"""ASGI entrypoint for Luma."""

from luma.api.app import app
from luma.runtime.logs import configure_logging

configure_logging()

__all__ = ["app"]
