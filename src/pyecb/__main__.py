"""
Module entry point enabling ``python -m pyecb``.

Running the package as a module delegates to :func:`pyecb.core.main`, which
launches the Fire-generated command-line interface, the same as the
``pyecb-client`` console script.
"""

from __future__ import annotations

from pyecb.core import main

if __name__ == "__main__":
    main()
