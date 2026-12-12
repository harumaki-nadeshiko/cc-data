#!/usr/bin/env python3
"""Docker-only postprocessing of already completed single-variable experiments."""
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
E = ROOT / "apps/phase3/transparent-evidence"
assert Path("/.dockerenv").exists()
rows = []
for folder in sorted((E / "timeout-campaign").iterdir()):
    if not (folder / "result.json").exists():
        continue
    report = json.loads((folder / "result.json").read_text())
    samples = [json.loads(line) for line in (folder / "progress.jsonl").read_text().splitlines()]
    row = dict(tag=folder.name, parameters=report["parameters"], passed=report["passed"],
               sample_count=len(samples), stages={}, blocker=report.get("blocker"))
    if "init" not in report:
        row["classification"] = "OBSERVATION_ERROR_ABORT_NOT_A_TIMEOUT_RESULT"
        row["last_sample"] = {k: v for k, v in samples[-1].items() if k != "redo_files"}
    for name in ("init", "server", "client"):
        if name not in report:
            continue
        stage = report[name]
        logfile = folder / ("mysql-" + name + ".log")
        text = logfile.read_text(errors="replace")
        exits = re.findall(r"P3-SE-EXIT (.*?) code (\d+) tick (\d+)", text)
        end = dict(returncode=stage["returncode"], device_completions=stage["device_completions"],
                   fsync=stage["fsync"], fdatasync=stage["fdatasync"],
                   unexpected_denials=len(stage["denials"]),
                   unknown_instructions=text.count("unknown instruction"),
                   exit_cause=exits[-1][0] if exits else None,
                   exit_tick=int(exits[-1][2]) if exits else None,
                   guest=stage["guest"], stderr=stage["stderr"])
        if name == "init":
            final = stage.get("progress_final", {})
            end.update(wall_seconds=final.get("wall_seconds"),
                       last_device_tick=final.get("last_device_tick"),
                       last_queue_outstanding=final.get("last_queue_outstanding"),
                       queue_peak=final.get("queue_peak"),
                       lsn_last_warning=final.get("checkpoint_lsn_last_warning"))
        # Current stage stats available for last experiment; preserve only
        # compact final summary, not the many repeated SIGUSR1 dumps.
        if folder.name == "timeout7200-redo64M-cores64":
            stats = ROOT / ("apps/phase3/transparent/chain-" + name + "/stats.txt")
            textstats = stats.read_text() if stats.exists() else ""
            values = {}
            for key in ("finalTick", "hostSeconds", "simInsts"):
                matches = re.findall(r"^" + key + r"\s+(\S+)", textstats, re.M)
                if matches:
                    values[key] = matches[-1]
            end["final_gem5_stats"] = values
        row["stages"][name] = end
    if row["stages"].get("init", {}).get("exit_cause") == "simulate() limit reached":
        row["classification"] = "SIMULATION_LIMIT_NOT_WALL_TIMEOUT"
    elif row["stages"].get("init", {}).get("returncode") == 0:
        row["classification"] = "INIT_PASS_CLIENT_AUTH_FAIL"
    row["evidence"] = str(folder.relative_to(ROOT))
    rows.append(row)
summary = dict(passed=False, experiments=rows,
               selected_init_profile=dict(init_wall_timeout=7200, redo_log_capacity="64M",
                                          log_buffer_size="1M", cores=64),
               sql_passed=False,
               final_blocker="server ppoll=-EINVAL during authorization; client ERROR 2013, no SQL executed",
               skipped=["redo128M", "log-buffer16M", "cores8", "cores16"],
               skip_reason="64M init passed; proceeded directly to server/client per instructions")
(E / "timeout-campaign-summary.json").write_text(json.dumps(summary, indent=2) + "\n")
print(json.dumps(summary, indent=2))
