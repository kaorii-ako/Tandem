import sys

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
