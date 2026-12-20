"""Tiny background job runner for the demo home page: one job per step, polled by the page.

A job either runs a real command (live) or replays saved output lines with a short delay (replay).
Lines are kept in memory; `after` runs only when the job succeeded.
"""

import subprocess
import threading
import time


class Job:
    def __init__(self, mode):
        self.mode = mode
        self.lines = []
        self.running = True
        self.ok = None

    def state(self):
        return {"mode": self.mode, "lines": self.lines[-300:], "running": self.running, "ok": self.ok}


JOBS = {}
_lock = threading.Lock()


def _finish(job, ok, after):
    try:
        if ok and after:
            after(job)
    except Exception as e:  # show the failure in the log instead of losing it
        job.lines.append(f"ERROR after run: {e}")
        ok = False
    job.ok, job.running = ok, False


def _run_command(job, cmd, env, after):
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            bufsize=1, env=env)
    for line in proc.stdout:
        job.lines.append(line.rstrip())
    _finish(job, proc.wait() == 0, after)


def _replay(job, lines, delay, after):
    for line in lines:
        job.lines.append(line)
        time.sleep(delay)
    _finish(job, True, after)


def start(name, mode, *, cmd=None, env=None, lines=None, delay=0.3, after=None):
    """Start a job unless one with this name is already running. Returns (job, started)."""
    with _lock:
        if name in JOBS and JOBS[name].running:
            return JOBS[name], False
        job = JOBS[name] = Job(mode)
    target, args = ((_run_command, (job, cmd, env, after)) if cmd
                    else (_replay, (job, lines, delay, after)))
    threading.Thread(target=target, args=args, daemon=True).start()
    return job, True


def any_running():
    return any(j.running for j in JOBS.values())
