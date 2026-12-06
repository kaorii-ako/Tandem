import os
import shutil
import subprocess
import sys
import time

import pytest

from tandem.system.awake import Awake


def test_awake_holds_only_while_wanted():
    a = Awake([["no-such-inhibitor-xyz"], [sys.executable, "-c", "import time; time.sleep(60)"]])
    a.set(True)
    p = a.proc
    assert a.held
    a.set(True)
    assert a.proc is p  # one inhibitor, not one per tick
    a.set(False)
    assert not a.held and p.poll() is not None
    Awake([["no-such-inhibitor-xyz"]]).set(True)  # nothing installed: no crash


@pytest.mark.skipif(not shutil.which("tail") or sys.platform != "linux", reason="GNU tail --pid")
def test_the_inhibitor_ends_when_tandem_is_killed():
    """A service killed mid-task (crash, update, kill -9) must not leave the computer unable to sleep."""
    owner = subprocess.Popen([sys.executable, "-c", "import sys, time\n"
        "from tandem.system.awake import Awake\n"
        "a = Awake([['tail', '--pid={pid}', '-f', '/dev/null']]); a.set(True); print(a.proc.pid, flush=True); time.sleep(60)"],
        stdout=subprocess.PIPE, text=True)
    child = int(owner.stdout.readline())
    owner.kill()
    owner.wait()
    for _ in range(50):
        if not os.path.exists(f"/proc/{child}") or "Z" in open(f"/proc/{child}/stat").read().split()[2]:
            break
        time.sleep(0.1)
    else:
        raise AssertionError("the inhibitor outlived Tandem")
