"""
This module runs the command-line interface as ``python -m pyecb``.

The ``pyecb-client`` console script runs the same :func:`pyecb.cli.cli`.
"""

from pyecb.cli import cli  # For the console script that python -m runs

if __name__ == "__main__":
    cli()
