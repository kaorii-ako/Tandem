"""Keep the computer awake while Tandem works: hold an OS sleep inhibitor only while tasks run."""
import shutil
import subprocess

COMMANDS = [  # first one installed wins
    ["systemd-inhibit", "--what=idle:sleep", "--who=Tandem", "--why=Tandem is working on a task", "--mode=block",
     "sleep", "infinity"],
    ["caffeinate", "-i"],  # macOS
]


class Awake:
    def __init__(self, commands=COMMANDS):
        self.commands, self.proc = commands, None

    @property
    def held(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def set(self, want: bool) -> None:
        if want and not self.held:
            cmd = next((c for c in self.commands if shutil.which(c[0])), None)
            if cmd:
                self.proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                             stderr=subprocess.DEVNULL)
        elif not want and self.proc:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
            self.proc = None
