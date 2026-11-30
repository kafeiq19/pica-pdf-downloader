import fcntl
import os
import sys
from pathlib import Path


data = Path("data")
data.mkdir(exist_ok=True)
with (data / ".download.lock").open("a") as lock:
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit(75)
    os.set_inheritable(lock.fileno(), True)
    os.execv(sys.executable, [sys.executable, "-u", "./src/main.py"])
