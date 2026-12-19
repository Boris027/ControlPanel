#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
# Run straight from source (no Flatpak build needed).
cd "$(dirname "$0")/src" && exec python3 main.py
