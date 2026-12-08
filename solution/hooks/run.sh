#!/bin/sh
# The one entry point for every hook. It never fails: with no python3, or on any error,
# it prints nothing and exits 0, so the person's work continues.
command -v python3 >/dev/null 2>&1 || exit 0
case "$0" in */*) here="${0%/*}" ;; *) here="." ;; esac
python3 -I -B "$here/../lib/hooks.py" "$@" 2>/dev/null
exit 0
