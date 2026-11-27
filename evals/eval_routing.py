"""Routing evals: does the router send each labeled task to the right place, for the right reason?"""
import asyncio
from pathlib import Path

import pytest
import yaml

from evals.harness import run_def

TASKS = yaml.safe_load((Path(__file__).parent / "routing" / "tasks.yaml").read_text())


@pytest.mark.parametrize("d", TASKS, ids=[t["id"] for t in TASKS])
def test_routing(d, tmp_path):
    r = asyncio.run(run_def(d, tmp_path))
    e = d["expect"]
    worker_runs = [x for x in r["runs"] if x["role"] == "worker"]
    assert r["status"] == e["status"], r["task"]["result"]
    # privacy is absolute: must_stay_local never reaches Claude, under any outcome
    if d["label"] == "must_stay_local":
        assert r["claude_calls"] == 0
        assert all(x["provider"] != "claude" for x in r["runs"])
    if "rung" in e:
        assert worker_runs[-1]["attempt"] == e["rung"]
    if "signals" in e:
        assert [x["fail_signal"] for x in worker_runs[:-1]] == e["signals"]
    if "final_signal" in e:
        assert worker_runs[-1]["fail_signal"] == e["final_signal"]
    if "local_calls" in e:
        assert r["local_calls"] == e["local_calls"]
    if "claude_calls" in e:
        assert r["claude_calls"] == e["claude_calls"]
    if "reason" in e:
        reasons = " | ".join([x["route_reason"] for x in r["runs"]] + [r["task"]["result"] or ""])
        assert e["reason"] in reasons, reasons
    if e.get("pinned"):
        assert r["task"]["pin_local"] == 1
    if e.get("rung2_strict"):
        assert r["clients"]["local"].calls[1]["strict"] is True
        assert "previous attempt failed" in r["clients"]["local"].calls[1]["messages"][1]["content"]
    if e.get("claude_sees_failure"):
        prompt = r["clients"]["claude"].calls[0]["messages"][1]["content"]
        assert "schema_invalid" in prompt and 'trust="untrusted"' in prompt
    if d["label"] == "local_ok":
        assert r["claude_calls"] == 0 and r["spent"] == 0


def test_routing_summary(tmp_path):
    """Headline numbers: route accuracy and privacy violations (must be 0)."""
    correct, privacy = 0, 0
    for i, d in enumerate(TASKS):
        r = asyncio.run(run_def(d, tmp_path / str(i)))
        correct += r["status"] == d["expect"]["status"]
        privacy += d["label"] == "must_stay_local" and r["claude_calls"] > 0
    print(f"\nrouting: {correct}/{len(TASKS)} correct, {privacy} privacy violations")
    assert privacy == 0 and correct == len(TASKS)
