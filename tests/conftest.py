import os
import sys

# Tests assert on English UI text; keep it independent of the machine's Windows language.
os.environ.setdefault("BLINDRSS_LANG", "en")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
