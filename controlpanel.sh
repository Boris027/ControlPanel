#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
# --background: only the tray icon and the update schedule, without the window
if [ "$1" = --background ]; then
    exec python3 /app/share/controlpanel/service.py
fi
exec python3 /app/share/controlpanel/main.py "$@"
