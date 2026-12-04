#!/usr/bin/env python3
# Managed by dogwatch: Herdr agent launcher.
"""Submit a Herdr agent prompt, holding it while the user has the target pane focused.

`herdr agent prompt` pastes into the target's input and presses Enter, so a prompt
sent while the user is typing there joins their draft and submits it.
"""

import json
import os
import shutil
import subprocess
import sys
import time


USAGE = "Usage: dogwatch-prompt <target> <text>"
POLL_SECONDS = 1
HOLD_SECONDS = 24 * 60 * 60


def agent_info(herdr, target):
    """Return the agent record and an error message for display."""
    result = subprocess.run([herdr, "agent", "get", target], capture_output=True,
                            text=True, timeout=5)
    if result.returncode:
        return None, result.stderr or f"herdr agent get {target} failed\n"
    payload = json.loads(result.stdout).get("result", {})
    if payload.get("type") != "agent_info" or not payload.get("agent"):
        return None, f"No agent found for {target}.\n"
    return payload["agent"], ""


def notify(herdr, title, body):
    try:
        subprocess.run([herdr, "notification", "show", title, "--body", body],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
    except (OSError, subprocess.SubprocessError):
        pass


def identity(agent):
    return agent.get("agent"), agent.get("agent_session")


def hold(herdr, agent, label, text):
    """Submit once the user leaves the pane; give up if the agent changes or after a day."""
    pane, expected = agent["pane_id"], identity(agent)
    deadline = time.monotonic() + HOLD_SECONDS
    while time.monotonic() < deadline:
        time.sleep(POLL_SECONDS)
        current, _ = agent_info(herdr, pane)
        if not current or identity(current) != expected:
            notify(herdr, f"Message for {label} dropped", "The agent is no longer in that pane.")
            return
        if current.get("focused") or current.get("agent_status") == "blocked":
            continue
        result = subprocess.run([herdr, "agent", "prompt", pane, text],
                                capture_output=True, text=True, timeout=30)
        if result.returncode == 0:
            return
        if "agent_blocked" not in result.stderr:
            notify(herdr, f"Message for {label} not delivered", result.stderr.strip()[:200])
            return
    notify(herdr, f"Message for {label} dropped", "It waited a day for you to leave the pane.")


def main():
    if len(sys.argv) != 3 or sys.argv[1].startswith("-"):
        sys.exit(USAGE)
    target, text = sys.argv[1:]
    herdr = shutil.which("herdr")
    if not herdr:
        sys.exit("dogwatch-prompt: herdr is not on PATH.")
    try:
        agent, error = agent_info(herdr, target)
    except (OSError, ValueError, subprocess.SubprocessError) as failure:
        sys.exit(f"dogwatch-prompt: {failure}")
    if not agent:
        sys.stderr.write(error)
        sys.exit(1)
    if not agent.get("focused"):
        os.execv(herdr, [herdr, "agent", "prompt", target, text])

    label = agent.get("name") or target
    sender = os.environ.get("HERDR_PANE_ID", "")
    if sender:
        try:
            sender = (agent_info(herdr, sender)[0] or {}).get("name") or sender
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    notify(herdr, f"Message waiting for {label}",
           (f"From {sender}. " if sender else "") + "Delivered when you leave that pane.")
    if os.fork():
        print(f"Held: the user has {label} focused. The prompt is submitted once "
              "they leave that pane; do not resend it.")
        return
    try:
        os.setsid()
        with open(os.devnull, "r+b", buffering=0) as null:
            for fd in (0, 1, 2):
                os.dup2(null.fileno(), fd)
        hold(herdr, agent, label, text)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    finally:
        os._exit(0)


if __name__ == "__main__":
    main()
