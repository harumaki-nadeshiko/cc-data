"""Read-only progress sampler. SIGUSR1 asks stock gem5 to dump simTick stats.

Tick/instruction growth alone is not accepted as database progress. Device
completions, queue state, warnings and redo-file header fingerprints accompany it.
"""
import hashlib
import json
from pathlib import Path
import re
import signal
import time


class Progress:
    def __init__(self, output, directory, rootfs, stage):
        self.output = Path(output)
        self.directory = Path(directory)
        self.rootfs = Path(rootfs)
        self.stage = stage
        self.started = time.monotonic()
        self.previous = None

    def sample(self, child=None):
        wall = time.monotonic() - self.started
        if child is not None and child.poll() is None:
            child.send_signal(signal.SIGUSR1)  # stats only, never signal reset
            time.sleep(.1)
        log = self.directory / "sim.log"
        text = log.read_text(errors="replace") if log.exists() else ""
        events = []
        for line in text.splitlines():
            if not line.startswith("[P3-DEVICE] "):
                continue
            event = dict(re.findall(r"(\w+)=(\S+)", line))
            # stdout may end mid-write. Only consume fully numeric completion
            # records; never let a partial peak=/complete= abort simulation.
            if all(event.get(key, "").isdigit()
                   for key in ("id", "complete", "outstanding", "peak")):
                events.append(event)
        stats = self.directory / "stats.txt"
        stattext = stats.read_text(errors="replace") if stats.exists() else ""
        ticks = re.findall(r"^simTicks\s+(\d+)", stattext, re.M)
        # finalTick is absolute; simTicks since last reset (no reset is used).
        absolute = re.findall(r"^finalTick\s+(\d+)", stattext, re.M)
        tick = int((absolute or ticks)[-1]) if absolute or ticks else 0
        complete_tick = max((int(e.get("complete", 0)) for e in events), default=0)
        tick = max(tick, complete_tick)
        errorfile = self.rootfs / ("tmp/p3-" + self.stage + ".err")
        errors = errorfile.read_text(errors="replace") if errorfile.exists() else ""
        warnings = [line for line in errors.splitlines() if "[Warning]" in line or "[ERROR]" in line]
        lsns = re.findall(r"LSN\s*=\s*(\d+)", errors)
        redo = {}
        for p in sorted((self.rootfs / "var/lib/mysql/#innodb_redo").glob("*")):
            if not p.is_file():
                continue
            with p.open("rb") as f:
                header = f.read(4096)
            st = p.stat()
            redo[p.name] = dict(size=st.st_size, mtime_ns=st.st_mtime_ns,
                                header_sha256=hashlib.sha256(header).hexdigest())
        instructions = re.findall(r"^simInsts\s+(\d+)", stattext, re.M)
        row = dict(stage=self.stage, wall_seconds=round(wall, 3), sim_tick=tick,
                   sim_seconds=tick / 1e12,
                   sim_seconds_per_wall_second=(tick / 1e12 / wall if wall else 0),
                   sim_instructions=int(instructions[-1]) if instructions else None,
                   device_completions=len(events),
                   fsync=sum(e.get("op") == "fsync" for e in events),
                   fdatasync=sum(e.get("op") == "fdatasync" for e in events),
                   last_device_tick=complete_tick,
                   last_queue_outstanding=int(events[-1]["outstanding"]) if events else None,
                   queue_peak=max((int(e["peak"]) for e in events), default=0),
                   checkpoint_lsn_last_warning=int(lsns[-1]) if lsns else None,
                   lsn_observation="warning only; no unobserved checkpoint/current LSN inferred",
                   warning_count=len(warnings), latest_warning=warnings[-1] if warnings else None,
                   redo_files=redo)
        if self.previous:
            row["delta_completions"] = len(events) - self.previous["device_completions"]
            row["delta_sim_ticks"] = tick - self.previous["sim_tick"]
            row["new_warnings"] = warnings[self.previous["warning_count"]:]
            row["changed_redo_headers"] = [k for k, v in redo.items()
                if v["header_sha256"] != self.previous["redo_files"].get(k, {}).get("header_sha256")]
        self.output.parent.mkdir(parents=True, exist_ok=True)
        with self.output.open("a") as f:
            f.write(json.dumps(row) + "\n")
        self.previous = row
        print(json.dumps({k: v for k, v in row.items() if k != "redo_files"}), flush=True)
        return row


def wait_monitored(child, timeout, progress, interval=120):
    started = time.monotonic()
    while True:
        remaining = timeout - (time.monotonic() - started)
        if remaining <= 0:
            child.kill()
            child.wait()
            safe_sample(progress)
            return "TIMEOUT"
        try:
            result = child.wait(timeout=min(interval, remaining))
            safe_sample(progress)
            return result
        except __import__("subprocess").TimeoutExpired:
            safe_sample(progress, child)


def safe_sample(progress, child=None):
    try:
        progress.sample(child)
    except Exception as error:
        # Observation must not kill a long-running guest. Preserve the error
        # separately and keep the original timeout/process completion contract.
        with progress.output.with_suffix(".errors.jsonl").open("a") as f:
            f.write(json.dumps(dict(wall_seconds=time.monotonic()-progress.started,
                                    error=repr(error))) + "\n")
