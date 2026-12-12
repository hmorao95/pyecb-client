"""
Run the command-line interface as ``python -m pyecb``.

The ``pyecb-client`` console script runs the same :func:`pyecb.cli.cli`.
"""

from pyecb.cli import cli

if __name__ == "__main__":
    cli()
