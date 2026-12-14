#!/bin/sh
# --background: only the tray icon and the update schedule, without the window
if [ "$1" = --background ]; then
    exec python3 /app/share/controlpanel/service.py
fi
exec python3 /app/share/controlpanel/main.py "$@"
