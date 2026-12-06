#!/bin/sh
# Run straight from source (no Flatpak build needed).
cd "$(dirname "$0")/src" && exec python3 main.py
