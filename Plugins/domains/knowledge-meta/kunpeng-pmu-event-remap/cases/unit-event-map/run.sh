#!/usr/bin/env bash
# tier-A unit-event-map case entrypoint
set -u
cd "$(dirname "$0")/../.."
exec python3 cases/unit-event-map/test_event_map.py
