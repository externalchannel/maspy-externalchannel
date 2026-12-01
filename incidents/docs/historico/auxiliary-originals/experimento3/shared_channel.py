# -*- coding: utf-8 -*-
"""
shared_channel.py
=================
The ONLY place in experimento3 that knows where the ExternalChannel lives.

experimento3 has NO copy of `external_channel.py`: it imports experimento2's, the same file,
without a single line changed. That is the point of the thesis -- one component that gives
MASPY interoperability in more than one scenario -- and a copy would weaken it at the first
fix, when the two started to diverge.

If the channel ever becomes an installable package, this is the only file that changes.
"""
import hashlib
import os
import subprocess
import sys

EXPERIMENT2_MASPY = os.path.normpath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "experimento2", "Maspy"))

if not os.path.isfile(os.path.join(EXPERIMENT2_MASPY, "external_channel.py")):
    raise SystemExit(
        "ExternalChannel not found at:\n  " + EXPERIMENT2_MASPY + "\n"
        "experimento3 uses experimento2's channel, in the neighbouring folder.")

if EXPERIMENT2_MASPY not in sys.path:
    sys.path.insert(0, EXPERIMENT2_MASPY)

from external_channel import ExternalChannel, LANGUAGE_KV   # noqa: E402,F401
import external_channel as _module                          # noqa: E402


def enable_printing() -> None:
    """Makes what MASPY and the ExternalChannel print show up on screen.

    MASPY does not print directly: `Admin.print()` ENQUEUES into `print_queue`, and what
    drains that queue is the `print_buffer` thread -- started **only** by `start_system()`.
    Since these processes use `start_agents()` + `start_event.set()`, which do not start it,
    everything the channel said (registered routes, INBOUND, OUTBOUND, DELIVERY) fell into a
    queue nobody read, and the processes stayed mute.

    Found on 09/12, while trying to watch the scenario running in separate windows:
    `control.py` produced ZERO bytes of output with the process alive. It does not affect
    `validate.py`, which silences the children on purpose -- it affects whoever wants to SEE
    the two systems talking.
    """
    import threading
    from maspy import Admin
    threading.Thread(target=Admin().print_buffer, daemon=True).start()


def values(msg) -> tuple:
    """The values of a Belief/Goal, always as a tuple.

    MASPY stores a belief with ONE value as the bare value:
    ``Belief('x', ('vehicle_1',)).values == 'vehicle_1'``. Indexing that with ``[0]``
    returns the first CHARACTER, 'v' -- and that is exactly what hung the first run of this
    scenario: the traffic light got "completed: v", did not find the vehicle among those
    crossing and never changed phase again. The serializers here all go through this
    function.
    """
    v = msg.values
    return v if isinstance(v, tuple) else (v,)


def provenance() -> dict:
    """Where the running channel came from: path, hash and experimento2 commit.

    It is the evidence that experimento3 uses the SAME file, and not a version of its own.
    """
    path = os.path.abspath(_module.__file__)
    with open(path, "rb") as fh:
        sha = hashlib.sha256(fh.read()).hexdigest()
    try:
        commit = subprocess.run(
            ["git", "-C", os.path.dirname(EXPERIMENT2_MASPY), "log", "-1",
             "--format=%h", "--", "Maspy/external_channel.py"],
            capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        commit = ""
    return {"path": path, "sha256": sha, "experimento2_commit": commit or "?"}
