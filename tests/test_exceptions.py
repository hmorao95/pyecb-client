"""This module tests :mod:`pyecb.exceptions`."""

from __future__ import annotations  # For postponed evaluation of annotations

from wrapkit import http  # For wrapkit's rate-limit error

from pyecb import RateLimitError, exceptions  # For the re-exported error and its module


def test_rate_limit_error_is_wrapkits() -> None:
    """This function checks that RateLimitError is re-exported from wrapkit."""
    assert RateLimitError is http.RateLimitError is exceptions.RateLimitError
