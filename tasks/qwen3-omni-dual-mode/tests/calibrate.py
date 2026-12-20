"""Optional GPU recalibration; prints RSI_BASELINE_JSON=JSON and never writes reward.json."""
import sys

sys.path.insert(0, '/tests')

from evaluate import run_cli

sys.exit(run_cli(calibration=True))
