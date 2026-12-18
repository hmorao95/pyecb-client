"""
This module defines the public package interface for :mod:`pyecb`.

This package wraps the ECB Data Portal, the European Central Bank's SDMX 2.1
web service: euro reference exchange rates, key interest rates and money
market rates, HICP inflation, monetary, banking, balance of payments and
financial-market statistics, each dataflow's series addressed by a
dot-separated key. The implementation lives in :mod:`pyecb.client` (the
client), :mod:`pyecb.exceptions`, :mod:`pyecb.keys`, :mod:`pyecb.periods`,
:mod:`pyecb.structure`, :mod:`pyecb.frames`, :mod:`pyecb.incremental` and
:mod:`pyecb.cli` (the command line); the names most callers need are
re-exported here, so ``from pyecb import EcbClient`` is enough.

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
    main: Entry point for the ``python-fire`` command-line interface.
"""

from __future__ import annotations  # For postponed evaluation of annotations

from pyecb.cli import main  # For re-exporting the console-script entry point
from pyecb.client import (
    BASE_URL,  # For re-exporting the base URL
    RATE_LIMIT,  # For re-exporting the request limit
    EcbClient,  # For re-exporting the client
)
from pyecb.exceptions import RateLimitError  # For re-exporting the rate-limit error
from pyecb.keys import (
    KeySpec,  # For re-exporting the key type
    build_key,  # For re-exporting the key builder
)
from pyecb.periods import parse_period  # For re-exporting the period label parser

#: The package version (also in pyproject.toml and CITATION.cff).
__version__ = "0.3.1"

__all__ = [
    "BASE_URL",
    "RATE_LIMIT",
    "EcbClient",
    "KeySpec",
    "RateLimitError",
    "build_key",
    "main",
    "parse_period",
]
