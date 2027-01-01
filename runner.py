"""Local two-stage launcher. The board server never executes submitted commands."""

import argparse
import signal
import subprocess
import sys
import time

import activity
import hardware
import swarm


def check_claim(agent, work, minutes):
    with swarm.transaction(False) as c:
        row = c.execute(
            "SELECT task FROM work WHERE id=? AND agent=? AND state='working'",
            (work, agent),
        ).fetchone()
        if not row:
            raise ValueError("An active claim owned by this label is required")
        budget = swarm.timing(c, row["task"], int(time.time()))["remaining_seconds"]
        if minutes <= 0 or (budget is not None and minutes * 60 > budget):
            raise ValueError("Choose a positive booking that fits the remaining time")


def execute(command):
    """Forward cancellation to the supervisor and wait for its lock cleanup."""
    with subprocess.Popen(command) as child:

        def cancel(sig, frame):
            child.send_signal(sig)

        previous = {
            sig: signal.signal(sig, cancel) for sig in (signal.SIGINT, signal.SIGTERM)
        }
        try:
            return child.wait()
        finally:
            for sig, handler in previous.items():
                signal.signal(sig, handler)


def run(agent, work, device, workload, minutes, prepare, command):
    agent = swarm.actor(agent)
    check_claim(agent, work, minutes)
    if prepare:
        activity.launcher_stage(work, "preparing", device)
        try:
            status = execute(prepare)
        finally:
            activity.launcher_stage(work, None, device)
        if status:
            return status
    booking = hardware.gpu_reserve(
        agent, work, device, workload, minutes, exclusive=True
    )
    if not booking["granted"]:
        print(
            f"Skipped run: {booking['reason']}. Check resource_status for alternatives.",
            file=sys.stderr,
        )
        return 75
    if booking.get("existing"):
        raise ValueError(
            "This claim already has a booking. Check the original job before retrying."
        )
    outcome = "cancelled"
    try:
        activity.launcher_stage(work, "running", device, minutes * 60)
        status = execute(command)
        if status >= 0:
            outcome = "valid" if status == 0 else "invalid"
        return status
    finally:
        # The command may include lock wait and validation. Do not invent runtime.
        hardware.gpu_finish(agent, booking["booking"], outcome)


def main():
    parser = argparse.ArgumentParser(
        description=__doc__,
        usage="lab-run AGENT WORK DEVICE WORKLOAD MINUTES [CPU_PREP ...] --run SUPERVISOR ...",
    )
    parser.add_argument("agent")
    parser.add_argument("work", type=int)
    parser.add_argument("device")
    parser.add_argument("workload")
    parser.add_argument("minutes", type=int)
    parser.add_argument("commands", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    commands = vars(args).pop("commands")
    if "--run" not in commands or commands[-1] == "--run":
        parser.error("Provide --run followed by a foreground supervisor command")
    split = commands.index("--run")
    try:
        result = run(
            **vars(args), prepare=commands[:split], command=commands[split + 1 :]
        )
        return 128 - result if result < 0 else result
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    sys.exit(main())
