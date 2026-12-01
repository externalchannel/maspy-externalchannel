# -*- coding: utf-8 -*-
"""
validate.py -- experimento3: two MASPY systems cooperating across the boundary
==============================================================================
Starts three processes and checks what happened:

    control.py   -- MASPY system with the traffic light      (port 9700)
    fleet.py     -- MASPY system with 6 vehicles             (port 9710)
    intruder.py  -- a FAKE traffic light, without the secret (port 9720)

The two systems share no process, Admin, memory nor file: they only talk through the
ExternalChannel -- and it is the SAME ExternalChannel as experimento2, imported, not copied.

PROPERTIES

  E1  the same component: the channel is experimento2's, with no copy
  E2  the agents only speak MASPY's native API (no protocol identifier)
  E3  liveness: every vehicle that asks for passage crosses, released by the real light
  E4  safety: there are never vehicles of conflicting axes crossing together
  E5  identity and authenticity between the systems; the intruder makes nobody cross,
      neither posing as the traffic light (E5'') nor sending with no sender at all (E5''')

AGAINST VACUITY. Safety at an intersection with no contention proves nothing, and neither
does refusing an intruder that never sent anything. That is why there are checks that the
scenario actually exercised what it claims: there was a phase change, some vehicle waited at
the red light, and the intruder sent messages.

Needs neither JaCaMo, SPADE, JADE nor Gemini.

Usage: python validate.py
"""
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

import shared_channel
import boundary_report   # lives in experimento2/Maspy, reached through shared_channel

HERE = os.path.dirname(os.path.abspath(__file__))
CONTROL_PORT, FLEET_PORT, INTRUDER_PORT = 9700, 9710, 9720
SECRET = "fleet-control-secret"
# Interleaved axes: NS, EW, NS, EW... -- close arrivals that force contention.
PLAN = [("vehicle", "NS"), ("vehicle", "EW")] * 3
VEHICLES = [f"vehicle_{i}" for i in range(1, len(PLAN) + 1)]

# The same identifiers experimento2's P1 looks for inside the agent.
IDENTIFIERS = {
    "literal URL":     r"https?://",
    "port":            r"\b(9700|9710|9720|8080|9000)\b",
    "FIPAMessage":     r"FIPAMessage",
    "ExternalChannel": r"ExternalChannel",
    "performative":    r"[\"'](inform|request|cfp|propose|agree|refuse|failure)[\"']",
    "notify()":        r"\.notify\(",
}


def identifiers_in_agent(path: str, cls: str) -> list:
    """Looks for protocol identifiers INSIDE the agent class."""
    lines = open(os.path.join(HERE, path), encoding="utf-8").read().split("\n")
    i = next(k for k, l in enumerate(lines) if l.startswith(f"class {cls}"))
    j = next((k for k in range(i + 1, len(lines))
              if lines[k] and not lines[k].startswith((" ", "\t", "#"))), len(lines))
    found = []
    for n, l in enumerate(lines[i:j], start=i + 1):
        code = l.split("#", 1)[0]
        for label, pattern in IDENTIFIERS.items():
            if re.search(pattern, code):
                found.append(f"{path}:{n} {label}")
    return found


def read_jsonl(path: str) -> list:
    if not os.path.isfile(path):
        return []
    return [json.loads(l) for l in open(path, encoding="utf-8") if l.strip()]


def main() -> None:
    folder = tempfile.mkdtemp(prefix="experiment3_")
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    # Detailed level: the logs also keep each payload exactly as it arrived and as it
    # left, for the boundary report. The checks below read only the summary events.
    env.setdefault("BOUNDARY_LOG_LEVEL", "detailed")
    silent = dict(cwd=HERE, env=env, stdout=subprocess.DEVNULL,
                  stderr=subprocess.DEVNULL)
    origin = shared_channel.provenance()

    print("=" * 78)
    print("EXPERIMENTO3 -- two MASPY systems cooperating across the boundary")
    print("-" * 78)
    print(f"  control  : traffic light, port {CONTROL_PORT}")
    print(f"  fleet    : {len(VEHICLES)} vehicles, port {FLEET_PORT}")
    print(f"  intruder : fake traffic light, port {INTRUDER_PORT}")
    print(f"  channel  : {origin['path']}")
    print(f"             experimento2@{origin['experimento2_commit']}"
          f"  sha256 {origin['sha256'][:16]}...")
    print(f"  artifacts: {folder}")
    print()

    control = subprocess.Popen(
        [sys.executable, "control.py", str(CONTROL_PORT), str(FLEET_PORT), SECRET,
         folder, ",".join(VEHICLES)], **silent)
    time.sleep(2.0)
    fleet = subprocess.Popen(
        [sys.executable, "fleet.py", str(FLEET_PORT), str(CONTROL_PORT), SECRET,
         folder, ",".join(f"{v}:{a}" for (v, a) in PLAN)], **silent)
    intruder = subprocess.Popen(
        [sys.executable, "intruder.py", str(INTRUDER_PORT), str(FLEET_PORT), folder,
         ",".join(VEHICLES)], **silent)

    try:
        fleet.wait(timeout=120)
    except subprocess.TimeoutExpired:
        fleet.kill()
    for p in (intruder, control):
        try:
            p.wait(timeout=15 if p is intruder else 2)
        except subprocess.TimeoutExpired:
            p.kill()

    res_fleet = json.load(open(os.path.join(folder, "res_fleet.json"), encoding="utf-8")) \
        if os.path.isfile(os.path.join(folder, "res_fleet.json")) else {"vehicles": {}}
    res_control = json.load(open(os.path.join(folder, "res_control.json"), encoding="utf-8")) \
        if os.path.isfile(os.path.join(folder, "res_control.json")) else {"diary": []}
    log_fleet = read_jsonl(os.path.join(folder, "log_fleet.jsonl"))
    log_control = read_jsonl(os.path.join(folder, "log_control.jsonl"))
    log_intruder = read_jsonl(os.path.join(folder, "log_intruder.jsonl"))
    res_intruder = json.load(open(os.path.join(folder, "res_intruder.json"), encoding="utf-8")) \
        if os.path.isfile(os.path.join(folder, "res_intruder.json")) else {"anonymous": []}
    vehicles = res_fleet["vehicles"]

    # --- each vehicle's crossing, measured on the fleet side ---
    print(f"  {'vehicle':10} {'axis':4} {'waited':>8} {'crossed':>12}  released by")
    t0 = min((v["asked"] for v in vehicles.values() if v["asked"]), default=0)
    for name in sorted(vehicles):
        v = vehicles[name]
        waited = (v["start"] - v["asked"]) if v["start"] and v["asked"] else None
        window = (f"{v['start'] - t0:5.2f}-{v['end'] - t0:5.2f}s"
                  if v["start"] and v["end"] else "-")
        print(f"  {name:10} {v['axis']:4} "
              f"{(f'{waited:6.2f}s' if waited is not None else '     -'):>8} "
              f"{window:>12}  {v['released_by']}")
    print()

    # E4: no overlap between conflicting axes.
    intervals = [(v["start"], v["end"], v["axis"]) for v in vehicles.values()
                 if v["start"] and v["end"]]
    conflicts = [(a, b) for a in intervals for b in intervals
                 if a[2] != b[2] and a[0] < b[1] and b[0] < a[1]]

    phases = [e for e in res_control["diary"] if e["event"] == "phase"]
    waited_list = [n for n, v in vehicles.items()
                   if v["start"] and v["asked"] and v["start"] - v["asked"] > 0.5]

    inbound = log_fleet + log_control
    inbound = [e for e in inbound if e.get("direction") == "inbound"]
    not_verified = [e for e in inbound if e.get("provenance") != "verified"]
    senders_seen_by_control = {e.get("sender") for e in log_control
                               if e.get("direction") == "inbound"}
    senders_seen_by_fleet = {e.get("sender") for e in log_fleet
                             if e.get("direction") == "inbound"}
    intruder_refusals = [e for e in log_fleet if e.get("direction") == "discard"
                         and e.get("reason") == "invalid_signature"]
    intruder_sends = [e for e in log_intruder if e.get("direction") == "outbound"]
    by_intruder = [n for n, v in vehicles.items() if v["released_by"] == "FAKE"]
    # The second attack: no envelope, no sender. It reached the fleet (status not None) and
    # the fleet refused it for not being verified -- or it made someone cross.
    anonymous_sends = [a for a in res_intruder["anonymous"] if a.get("status") is not None]
    anonymous_refusals = [e for e in log_fleet if e.get("direction") == "discard"
                          and e.get("reason") == "unverified_sender"]
    by_anonymous = [n for n, v in vehicles.items() if v["released_by"] == "FAKE-ANON"]

    local_copy = glob.glob(os.path.join(HERE, "**", "external_channel*.py"), recursive=True)
    in_agent = (identifiers_in_agent("control.py", "TrafficLight")
                + identifiers_in_agent("fleet.py", "Vehicle"))

    print(f"  phase changes            : {len(phases)}")
    print(f"  vehicles that waited     : {len(waited_list)} {sorted(waited_list)}")
    print(f"  overlaps between axes    : {len(conflicts)}")
    print(f"  verified inbound         : {len(inbound) - len(not_verified)}/{len(inbound)}")
    print(f"  senders seen by control  : {sorted(senders_seen_by_control)}")
    print(f"  senders seen by the fleet: {sorted(senders_seen_by_fleet)}")
    print(f"  intruder: sent {len(intruder_sends)}, refused {len(intruder_refusals)}, "
          f"crossings caused {len(by_intruder)}")
    print(f"  anonymous: sent {len(anonymous_sends)}, refused {len(anonymous_refusals)}, "
          f"crossings caused {len(by_anonymous)}")
    print()

    ok = {
     # E1
     "E1. the channel is experimento2's, and there is no copy in experimento3":
         not local_copy
         and os.path.normcase(origin["path"]).startswith(
             os.path.normcase(shared_channel.EXPERIMENT2_MASPY)),
     # E2
     "E2. no protocol identifier inside the agents":
         not in_agent,
     # E3
     "E3. every vehicle crossed, released by the real traffic light":
         len(vehicles) == len(VEHICLES)
         and all(v["end"] and v["released_by"] == "traffic_light" for v in vehicles.values()),
     # E4, and what keeps it from being vacuous
     "E4. no instant with conflicting axes crossing together":
         intervals and not conflicts,
     "E4'. there was real contention: phase change and a vehicle held at red":
         len(phases) >= 1 and len(waited_list) >= 1,
     # E5
     "E5. every crossing between the systems arrived as 'verified'":
         inbound and not not_verified,
     "E5'. each system tells the other's senders apart by the right name":
         senders_seen_by_control == {f"{v}@fleet" for v in VEHICLES}
         and senders_seen_by_fleet == {"traffic_light_1@control"},
     "E5''. the intruder sent, was refused, and made nobody cross":
         len(intruder_sends) > 0 and len(intruder_refusals) > 0 and not by_intruder,
     "E5'''. its releases with no sender were sent, refused, and made nobody cross":
         len(anonymous_sends) > 0 and len(anonymous_refusals) > 0 and not by_anonymous,
    }
    for k, v in ok.items():
        print("  [%s] %s" % ("OK " if v else "X  ", k))
    if in_agent:
        print("      identifiers found: " + ", ".join(in_agent))
    print()
    print("=" * 78)
    print("VERDICT:", "ALL OK" if all(ok.values()) else "FAILURES")
    print()
    print("Two MASPY systems, in separate processes, cooperate at an intersection speaking")
    print("only MASPY's native API. The boundary that links them is the same file as C1.")
    print()
    # The report never changes the verdict: it is a way of reading the same logs.
    try:
        print(f"Boundary report: {keep_run(folder)}")
    except Exception as exc:
        print(f"Boundary report not written: {exc}")


def keep_run(folder: str) -> str:
    """Copies the run out of the temporary artifacts folder, into logs/validate_<stamp>/ —
    the three boundary logs and the fleet's and traffic light's result files, the same set
    archived as evidence on 09/21 — and writes the plain-text report next to them."""
    stamp = time.strftime("%Y%m%d_%H%M%S")
    dest = os.path.join(HERE, "logs", f"validate_{stamp}")
    os.makedirs(dest, exist_ok=True)
    kept = []
    for name in ("log_control.jsonl", "log_fleet.jsonl", "log_intruder.jsonl",
                 "res_control.json", "res_fleet.json", "res_intruder.json"):
        src = os.path.join(folder, name)
        if os.path.isfile(src):
            shutil.copy2(src, dest)
            if name.endswith(".jsonl"):
                kept.append(os.path.join(dest, name))
    return boundary_report.write_report(kept, os.path.join(dest, "boundary_report.txt"))


if __name__ == "__main__":
    main()
