"""Wait for the first immutable batch to finish, then launch the final candidate.

Run inside a <=2GiB Docker controller with /campaign and Docker socket mounts.
Never stops or replaces a running simulation.
"""
from pathlib import Path
import os
import time
assert Path('/.dockerenv').exists()
first=Path('/campaign/systematic-a03-4way48g-20261122/complete.json')
while not first.exists():
    time.sleep(30)
os.execv('/usr/bin/python3',['python3','/campaign/ru_systematic_20261122.py'])
