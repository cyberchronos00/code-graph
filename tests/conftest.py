import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ["TZ"] = "UTC"  # timestamps in generated sample outputs do not depend on the machine's zone
time.tzset()
os.environ.setdefault("CG_NO_UPDATE_CHECK", "1")  # hide any cached newer-release notice; the check is opt-in anyway
