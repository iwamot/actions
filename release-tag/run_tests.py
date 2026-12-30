# /// script
# requires-python = ">=3.12"
# dependencies = ["pytest==9.2.0"]
# ///
"""Run the tests of the action."""

import sys
from pathlib import Path

import pytest

sys.exit(pytest.main([str(Path(__file__).parent), "-q", "-p", "no:cacheprovider"]))
