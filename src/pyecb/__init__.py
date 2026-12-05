"""
Public package interface for :mod:`pyecb`.

This package wraps the ECB Data Portal, the European Central Bank's SDMX 2.1
web service: euro reference exchange rates, key interest rates and money
market rates, HICP inflation, monetary, banking, balance of payments and
financial-market statistics, each dataflow's series addressed by a
dot-separated key. The implementation lives in :mod:`pyecb.core`; the names
most callers need are re-exported here, so ``from pyecb import EcbClient`` is
enough.

Exports:
    EcbClient: The client for dataflows, dimensions, codes and series.
    KeySpec: What a series key argument accepts (a key string or a mapping
        of dimension values).
    build_key: Build a key from dimension values in key order.
    parse_period: Turn an ECB period label into the first day of the period.
    BASE_URL: Root of the ECB Data Portal web service.
    RATE_LIMIT: The request limit every client keeps to (one per second).
    RateLimitError: Raised when a client is asked to go faster than
        ``RATE_LIMIT``.
    DEFAULT_CACHE_DIR: Default ``cache_dir`` (``~/.cache/pyecb``); pass
        ``cache_dir=None`` instead to turn the on-disk cache off.
    main: Entry point for the ``python-fire`` command-line interface.
"""

from __future__ import annotations

from pyecb.core import (
    BASE_URL,
    DEFAULT_CACHE_DIR,
    RATE_LIMIT,
    EcbClient,
    KeySpec,
    RateLimitError,
    build_key,
    main,
    parse_period,
)

__all__ = [
    "BASE_URL",
    "DEFAULT_CACHE_DIR",
    "RATE_LIMIT",
    "EcbClient",
    "KeySpec",
    "RateLimitError",
    "build_key",
    "main",
    "parse_period",
]
