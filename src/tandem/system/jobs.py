"""Background jobs (downloads, installs, sign-ins) with progress the UI and CLI can poll."""
from __future__ import annotations

import threading
import traceback
from dataclasses import asdict, dataclass, field

from ..db import new_id


@dataclass
class Job:
    id: str
    kind: str
    title: str
    status: str = "running"  # running | done | error
    done: int = 0
    total: int = 0
    message: str = ""
    error: str = ""
    result: dict = field(default_factory=dict)
    cancelled: bool = False

    def view(self) -> dict:
        return asdict(self)


JOBS: dict[str, Job] = {}


def start(kind: str, title: str, fn) -> Job:
    """Run fn(job) in a thread. One running job per (kind, title) at a time."""
    for j in JOBS.values():
        if j.kind == kind and j.title == title and j.status == "running":
            return j
    job = Job(new_id(), kind, title)
    JOBS[job.id] = job

    def run():
        try:
            out = fn(job)
            if isinstance(out, dict):
                job.result = out
            job.status = "done"
        except Exception as e:  # surfaced to the user verbatim
            job.status, job.error = "error", f"{e}"
            job.message = traceback.format_exception_only(type(e), e)[-1].strip()
    threading.Thread(target=run, daemon=True, name=f"job-{kind}").start()
    return job
