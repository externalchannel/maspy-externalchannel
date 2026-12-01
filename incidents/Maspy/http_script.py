# -*- coding: utf-8 -*-
"""Runs the whole demonstration script over HTTP, without the six windows.

Sends the calls and the roster command in the order of the script and waits for each expected
event in the boundary log before going on.

Usage: python http_script.py [--step 1|2|3|5] [--timeout 180]
"""
import argparse
import glob
import json
import os
import socket
import sys
import time

import requests

# Reuses the scenario's real configuration instead of duplicating any address: if the
# channel's port or jacamo-rest's IP change there, this script follows.
import boundary_report
import incident_coordinator as C
from staff_roster import _jacamo_ip

CHANNEL_PORT = C.CHANNEL_PORT
CALL_URL = f"http://localhost:{CHANNEL_PORT}/call"

# The same texts as the script, so that what is seen here is what the document describes.
TEXT_STEP_1 = "there is a branch touching the wiring in the square"
TEXT_STEP_3 = "there is a fallen pole blocking the main street"
TEXT_STEP_4 = "the wiring near the school is throwing sparks"
TEXT_STEP_5 = "good morning, what are your opening hours?"

# 2 s between the pair's two calls: close enough for the 2nd to arrive while the 1st is
# being executed, and far enough not to compete for the same Gemini call.
PAIR_INTERVAL_S = 2.0

PORTS = {8080: "JaCaMo (jacamo-rest)", 7778: "JADE (HTTP-MTP)",
         CHANNEL_PORT: "MASPY coordinator", 5222: "SPADE (XMPP server)"}

# What each step REALLY needs. Always requiring the four platforms would be convenient and
# wrong: step 5 touches neither JaCaMo, SPADE nor JADE -- the guard refuses the message
# before any external call. Whoever wants to demonstrate only the guard should not need to
# start the whole stack.
REQUIREMENTS = {
    1: [CHANNEL_PORT, 8080],              # call + the organization's authorization
    2: [8080],                            # the roster talks directly to the work order system
    3: [CHANNEL_PORT, 8080, 5222, 7778],  # pair: in-house team and market
    5: [CHANNEL_PORT],                    # the guard acts before the boundary
}


# ----------------------------------------------------------------------
# Watching the boundary log
# ----------------------------------------------------------------------
def log_path() -> str:
    """The boundary log the coordinator IS writing.

    Without `BOUNDARY_LOG` in the environment, it looks for the most recent one in
    `logs/demo_*/`. That is the normal case: `start_demo.bat` sets the variable only in ITS
    OWN environment, and this script runs in another terminal.
    """
    explicit = os.environ.get("BOUNDARY_LOG")
    if explicit:
        return explicit
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    candidates = glob.glob(os.path.join(root, "logs", "demo_*", "boundary_log.jsonl"))
    if candidates:
        return max(candidates, key=os.path.getmtime)
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "boundary_log.jsonl")


def read_events(since: int = 0) -> "tuple[list, int]":
    """Reads the log from a byte position; returns (events, new position).

    Reads by OFFSET, and not the whole file on every round: in a long run the log grows, and
    rereading everything every second would turn waiting into the bottleneck.
    """
    path = log_path()
    if not os.path.isfile(path):
        return [], since
    events = []
    with open(path, "r", encoding="utf-8") as fh:
        fh.seek(since)
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                # Line still being written: it comes back on the next read.
                continue
        return events, fh.tell()


def wait_for(condition, timeout: float, description: str, pos: int = 0) -> "tuple[bool, list, int]":
    """Waits until `condition(accumulated_events)` is true, or the timeout.

    Returns (happened, events, position). Never raises: a demonstration that dies halfway is
    worse than one that says what did not happen and moves on.
    """
    limit = time.time() + timeout
    accumulated = []
    last_notice = 0.0
    while time.time() < limit:
        new, pos = read_events(pos)
        accumulated.extend(new)
        if condition(accumulated):
            return True, accumulated, pos
        now = time.time()
        if now - last_notice >= 15:
            remaining = int(limit - now)
            print(f"      ... waiting for {description} ({remaining}s left)")
            last_notice = now
        time.sleep(0.5)
    return False, accumulated, pos


def _values(ev) -> str:
    return json.dumps(ev.get("values", ""), ensure_ascii=False, default=str)


def has_confirmation(events, containing: str) -> bool:
    """Was there a `ticket_confirmed` whose content matches `containing`?"""
    return any(e.get("direction") == "inbound"
               and e.get("name") == "ticket_confirmed"
               and containing in _values(e)
               for e in events)


def keys_with(events, name: str) -> set:
    return {e.get("key") for e in events
            if e.get("name") == name and e.get("key")}


def new_ticket_keys(events) -> set:
    """Incidents that opened a ticket in these events -- i.e., that were born in them."""
    return {e.get("key") for e in events
            if e.get("direction") == "outbound" and e.get("name") == "new_ticket"
            and e.get("key")}


def outbound_to_work_order(events) -> int:
    return sum(1 for e in events
               if e.get("direction") == "outbound" and e.get("name") == "new_ticket")


# ----------------------------------------------------------------------
# Actions
# ----------------------------------------------------------------------
def send_call(text: str) -> bool:
    try:
        r = requests.post(CALL_URL, json={"text": text}, timeout=15)
        print(f"      POST /call -> HTTP {r.status_code}")
        return r.status_code in (200, 202)
    except requests.RequestException as exc:
        print(f"      ERROR sending: {exc}")
        return False


def register_electrician() -> bool:
    """Goes STRAIGHT to the work order system, without going through the coordinator.
    """
    url = f"http://{_jacamo_ip()}:8080/agents/work_order_agent/inbox"
    payload = {"performative": "tell", "sender": "roster@utility",
               "content": "electrician_available"}
    try:
        r = requests.post(url, json=payload, timeout=10)
        print(f"      POST {url} -> HTTP {r.status_code}")
        return True
    except requests.RequestException as exc:
        print(f"      ERROR registering the electrician: {exc}")
        return False


# ----------------------------------------------------------------------
# Prerequisites
# ----------------------------------------------------------------------
def check_ports(steps) -> bool:
    """Checks only what the chosen steps require."""
    needed = sorted({p for n in steps for p in REQUIREMENTS[n]})
    print("Checking the platforms needed for "
          f"{', '.join('step ' + str(n) for n in steps)}...")
    missing = []
    for port in needed:
        name = PORTS[port]
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(2)
        target = _jacamo_ip() if port == 8080 else "127.0.0.1"
        ok = s.connect_ex((target, port)) == 0
        s.close()
        print(f"  {'OK ' if ok else 'X  '} {port:5}  {name}")
        if not ok:
            missing.append(f"{port} ({name})")
    if missing:
        print()
        print("  Missing: " + ", ".join(missing))
        print("  Start the platforms first (start_demo.bat, or the .bat files in scripts/)")
        print("  and run this script again.")
        return False
    return True


# ----------------------------------------------------------------------
# Steps
# ----------------------------------------------------------------------
def step_1(timeout, pos):
    print("\nSTEP 1 - a call before the electrician: it must be DENIED")
    print(f'  text: "{TEXT_STEP_1}"')
    if not send_call(TEXT_STEP_1):
        return False, pos
    ok, ev, pos = wait_for(lambda e: has_confirmation(e, "denied"),
                           timeout, "JaCaMo's denial", pos)
    if ok:
        keys = keys_with(ev, "ticket_confirmed")
        print(f"  -> DENIED by the organization. Incident: {', '.join(sorted(keys))}")
        print("     The incident was NOT closed: it stays on hold waiting for authorization.")
    else:
        print("  -> the denial did not show up in the log in time.")
    return ok, pos


def step_2(timeout, pos):
    print("\nSTEP 2 - the electrician comes on shift (directly in the work order system)")
    if not register_electrician():
        return False, pos
    ok, ev, pos = wait_for(lambda e: has_confirmation(e, "authorized"),
                           timeout, "the organization's reassessment", pos)
    if ok:
        print("  -> the organization REASSESSED on its own and AUTHORIZED.")
        print("     Nobody retyped the call: the initiative came from the other end.")
    else:
        print("  -> the authorization did not show up in the log in time.")
    return ok, pos


def step_3_4(timeout, pos):
    print("\nSTEPS 3 and 4 - two close calls: one ties up the team, the other is refused")
    print(f'  1) "{TEXT_STEP_3}"')
    if not send_call(TEXT_STEP_3):
        return False, pos
    time.sleep(PAIR_INTERVAL_S)
    print(f'  2) "{TEXT_STEP_4}"')
    if not send_call(TEXT_STEP_4):
        return False, pos

    # Waits for BOTH to finish. The one that goes to JADE closes in seconds; the one that
    # stays with the team takes ~60 s (or whatever SPADE_EXECUTION_TIME_S says). Waiting on
    # an event, and not on time, is what avoids closing early and losing the second report.
    #
    # "Both" means the two incidents born HERE, identified by their `new_ticket`.
    def completed(events):
        return (keys_with(events, "service_completed_spade")
                | keys_with(events, "service_completed_jade"))

    def two_completed(events):
        born = new_ticket_keys(events)
        return len(born) >= 2 and born <= completed(events)

    ok, ev, pos = wait_for(two_completed, timeout, "the two jobs", pos)
    born = new_ticket_keys(ev)
    spade = keys_with(ev, "service_completed_spade") & born
    jade = keys_with(ev, "service_completed_jade") & born
    refusals = keys_with(ev, "service_refused_spade") & born
    earlier = completed(ev) - born
    print(f"  -> incidents of this step: {', '.join(sorted(born)) or '-'}")
    print(f"  -> in-house team (SPADE): {', '.join(sorted(spade)) or '-'}")
    print(f"  -> market (JADE)        : {', '.join(sorted(jade)) or '-'}")
    print(f"  -> refusals, team busy  : {', '.join(sorted(refusals)) or 'none'}")
    if earlier:
        print(f"  -> meanwhile, earlier incidents completed: {', '.join(sorted(earlier))}")
    if not ok:
        print("  -> not every incident of this step completed in time"
              f" ({int(timeout)} s); see the coordinator window.")
    if not refusals:
        print()
        print("     THE REFUSAL DID NOT HAPPEN. It is not a defect: it means the 2nd call")
        print("     arrived after the team freed up. The cause is usually Gemini's latency")
        print("     (already measured at 69 s in a fallback). To give it slack, raise")
        print("     SPADE_EXECUTION_TIME_S (and FIELD_TEAM_DEADLINE_S with it, above it) and")
        print("     repeat.")
    return ok, pos


def step_5(timeout, pos):
    print("\nSTEP 5 - input that is NOT an incident: the guard must refuse it")
    print(f'  text: "{TEXT_STEP_5}"')
    # The check here is NEGATIVE -- no ticket opened --, and absence only proves anything
    # under two conditions.
    if not send_call(TEXT_STEP_5):
        return False, pos

    # (1) The file watched is the one the coordinator is writing. The call itself crosses the
    #     boundary as `call_text`: if it does not show up, any "no ticket opened" would be
    #     reading a file nobody writes.
    def arrived(events):
        return any(e.get("direction") == "inbound" and e.get("name") == "call_text"
                   for e in events)
    ok, _, pos = wait_for(arrived, 30, "the call to show up in the log", pos)
    if not ok:
        print("  -> the call did NOT show up in the watched log. Nothing can be concluded:")
        print("     the coordinator is probably writing to another file (BOUNDARY_LOG).")
        return False, pos

    # (2) The wait covers Gemini. A refusal generates no event -- precisely because nothing
    #     crosses the boundary --, so it can only be concluded after the window runs out.
    #     one record, 125 s in a fallback), and a ticket opened late would go unnoticed.
    def opened(events):
        return outbound_to_work_order(events) > 0
    was_opened, _, pos = wait_for(opened, timeout, "a possible ticket opening", pos)
    if was_opened:
        print("  -> a ticket WAS opened -- the guard did NOT refuse.")
        print("     See the coordinator window: Gemini may have marked is_incident=true.")
        return False, pos
    print(f"  -> NO ticket opened in {int(timeout)} s. No team dispatched, no auction.")
    print("     (Until 09/09 this same input opened a work order and went to auction.)")
    print()
    print("     CHECK in the coordinator window for the line")
    print('         "[INC-...] NOT a power-grid incident"')
    print("     The boundary only shows the ABSENCE of a ticket. If Gemini is down, the")
    print("     ticket does not open either -- and that would look the same from here. The")
    print("     proof with a verdict of the guard is P7 in validate.py, which does not")
    print("     depend on Gemini.")
    return True, pos


# ----------------------------------------------------------------------
def main() -> None:
    ap = argparse.ArgumentParser(description="Demonstration script over HTTP.")
    ap.add_argument("--step", type=int, choices=[1, 2, 3, 5],
                    help="runs a single step (3 covers steps 3 and 4)")
    ap.add_argument("--timeout", type=float, default=180.0,
                    help="seconds to wait for an event (default 180)")
    args = ap.parse_args()

    print("=" * 78)
    print("  DEMONSTRATION SCRIPT OVER HTTP -- no windows, no typing")
    print(f"  log watched: {os.path.abspath(log_path())}")
    print("  This is a driven DEMONSTRATION, not a test: what has a verdict is")
    print("  validate.py.")
    print("=" * 78)

    steps = {1: step_1, 2: step_2, 3: step_3_4, 5: step_5}
    sequence = [args.step] if args.step else [1, 2, 3, 5]

    if not check_ports(sequence):
        sys.exit(1)

    # Without the file, every wait from here on would be about nothing -- and step 5's
    # negative check would pass by itself. Better to stop here, with the cause on screen.
    if not os.path.isfile(log_path()):
        print()
        print(f"  Boundary log not found: {log_path()}")
        print("  The coordinator is writing somewhere else. Point to the right file:")
        print("      set BOUNDARY_LOG=<path>\\boundary_log.jsonl")
        print("  (start_demo.bat writes to logs\\demo_<date>\\)")
        sys.exit(1)

    # Starts reading from the END of the log: an earlier run in the same file must not be
    # mistaken for this one.
    _, pos = read_events(0)

    results = []
    for n in sequence:
        ok, pos = steps[n](args.timeout, pos)
        results.append((n, ok))

    print()
    print("=" * 78)
    print("  SUMMARY")
    for n, ok in results:
        label = {1: "1   organizational denial",
                 2: "2   reassessment after the electrician",
                 3: "3+4 pair (team and market)",
                 5: "5   non-incident guard"}[n]
        print(f"    {'ok     ' if ok else 'NO     '} {label}")
    print()
    print(f"  Full log: {os.path.abspath(log_path())}")
    # The same log as plain text, one entry per message. It covers the whole file —
    # every run the coordinator wrote into it, not only this script's steps.
    try:
        print(f"  Report  : {boundary_report.write_report([log_path()])}")
    except Exception as exc:
        print(f"  Report not written: {exc}")
    print("=" * 78)


if __name__ == "__main__":
    main()
