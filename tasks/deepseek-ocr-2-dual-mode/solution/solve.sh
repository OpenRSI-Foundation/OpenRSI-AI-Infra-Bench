#!/bin/bash
set -euo pipefail
# Put the stock source back; protected files are never repaired here.
exec /opt/sglang/bin/python3 -I -B /opt/ocr-reference/restore.py
