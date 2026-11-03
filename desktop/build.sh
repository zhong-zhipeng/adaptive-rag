#!/bin/bash
# Backward-compatible entrypoint: build the native macOS window app.
exec "$(dirname "$0")/build-native.sh" "$@"
