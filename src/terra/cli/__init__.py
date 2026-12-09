"""`terra` entry point.

With no arguments in a terminal it opens the guided flow (wizard). Any argument,
or a non-interactive shell, goes straight to the importer so every existing
invocation such as `terra -t vpc -r eu-west-1` behaves as before.
"""
import sys


def main() -> None:
    from terra.cli.ui import is_interactive

    if len(sys.argv) == 1 and is_interactive():
        from terra.cli.wizard import run_wizard
        sys.exit(run_wizard())

    from terra.main import main as engine_main  # heavy import (boto3 patches, logging)
    engine_main()
