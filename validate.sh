#!/bin/bash
set -e

# mise
eval "$(mise activate bash)"
mise fmt
mise install

# Release tag checks
mise run tables python
uv run --script release-tag/run_tests.py

# Shared lint tasks
mise run gha-lint
mise run shell-lint

# Check for uncommitted changes
git diff --exit-code
