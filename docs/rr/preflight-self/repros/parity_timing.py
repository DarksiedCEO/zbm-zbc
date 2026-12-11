"""Self-found during the build (not a red-team finding): the parity summary kept pytest's timing ("1 passed in
0.03s"), so two runs on the same refs wrote different reports. Prints BREAK-PARITY-TIMING while that is so."""
import importlib.util
import sys
from pathlib import Path

spec = importlib.util.spec_from_file_location("preflight", Path("devtools/preflight.py"))
pf = importlib.util.module_from_spec(spec)
sys.modules["preflight"] = pf
spec.loader.exec_module(pf)
for line in ("1 passed, 1 deselected in 0.03s", "2 passed in 61.20s (0:01:01)"):
    kept = pf.TIMING.sub("", line)
    print(repr(kept))
    if " in " in kept:
        print("BREAK-PARITY-TIMING")
