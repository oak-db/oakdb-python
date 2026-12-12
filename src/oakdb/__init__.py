"""A Python client for OakDB."""

from .client import Client, Error, ErrorCode, Result, connect

__all__ = ["Client", "Error", "ErrorCode", "Result", "connect"]
