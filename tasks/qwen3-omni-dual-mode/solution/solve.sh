#!/bin/bash
set -euo pipefail
# Put the stock source back; the research notes stay.
exec /opt/sglang/bin/python3 -I -B /opt/omni-reference/restore.py
