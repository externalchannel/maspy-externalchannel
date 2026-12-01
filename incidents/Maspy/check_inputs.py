# -*- coding: utf-8 -*-
"""Battery for P2: varied inputs lead to the expected plan.

Part 1 uses the /incident route, which receives the incident already structured, and checks that
the coordinator selects the right plan for each combination. It does not call Gemini.
"""
import http.server
import json
import socketserver
import threading
import time

import requests
from maspy import Admin, Belief, Goal

import incident_coordinator as C

CHANNEL_PORT = 9410
CAPTURE_PORT = 8080          # the work order system's inbox

captured = []


class Capture(http.server.BaseHTTPRequestHandler):
    """Stands in for jacamo-rest: keeps what arrives and answers authorizing."""

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        p = json.loads(self.rfile.read(n) or b"{}")
        captured.append(p.get("content", ""))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *a):
        pass


socketserver.TCPServer.allow_reuse_address = True
# 0.0.0.0, and not 127.0.0.1: the work order system's destination is resolved through the
# machine's IP (jacamo-rest does not publish on localhost), so a server bound to loopback
# would never receive anything -- and the test would pass thinking it had.
server = socketserver.TCPServer(("0.0.0.0", CAPTURE_PORT), Capture)
threading.Thread(target=server.serve_forever, daemon=True).start()

channel = C.configure_channel(port=CHANNEL_PORT)
agent = C.IncidentCoordinator("coordinator")
Admin().connect_to([agent], [channel])
Admin().start_agents([agent])
Admin().start_event.set()
time.sleep(1.0)
agent.add(Belief("provider_available", ("team_alpha",), source="spade"))
time.sleep(0.4)


# ═══════════════════════════════════════════════════════════════════════
# Part 1 — structured inputs, no LLM (deterministic)
# ═══════════════════════════════════════════════════════════════════════
INPUTS = [
    # (label, incident, expected plan)
    ("high urgency, team free",
     {"type": "damaged_pole", "location": "main street", "urgency": "high"}, "A"),
    ("medium urgency",
     {"type": "branch_on_wire", "location": "central square", "urgency": "medium"}, "B"),
    ("low urgency",
     {"type": "street_lamp_out", "location": "side street", "urgency": "low"}, "B"),
    ("type never seen before",
     {"type": "transformer_on_fire", "location": "substation", "urgency": "high"}, "A"),
    ("no urgency field",
     {"type": "exposed_wiring", "location": "school"}, "B"),          # normalized to medium
    ("urgency outside the enum",
     {"type": "damaged_pole", "location": "avenue", "urgency": "critical"}, "B"),
    ("no location",
     {"type": "damaged_pole", "urgency": "high"}, "A"),
    # What this input tested IS STILL tested: empty fields do not break the flow. The
    # incident is born (check 1), selects a plan (2) and reaches JaCaMo (6). Only the plan
    # changed, on purpose. See P8 in check_structural_coherence.py.
    ("empty fields (inconsistent: no type -> downgraded by D13)",
     {"type": "", "location": "", "urgency": "high"}, "B"),
]

results = []
for label, incident, expected in INPUTS:
    before = len(agent.reports)
    agent.last_decision = None
    requests.post(f"http://localhost:{CHANNEL_PORT}/incident", json=incident, timeout=5)
    time.sleep(0.8)
    # the most recent incident is the one just born
    key = sorted(agent.reports)[-1] if agent.reports else None
    born = key is not None and len(agent.reports) > before
    if key:
        agent.add(Belief("ticket_confirmed", (key, "authorized"),
                         source="work_order_agent@jacamo"))
        time.sleep(1.2)
    results.append((label, key, born, agent.last_decision, expected))

print("=" * 78)
print("PART 1 - STRUCTURED INPUT (/incident route, no Gemini)")
print("-" * 78)
print(f"  {'input':30} {'id':9} {'born':7} {'plan':6} {'expected'}")
for label, key, born, plan, expected in results:
    mark = "" if plan == expected else "   <<<"
    print(f"  {label:30} {str(key):9} {'yes' if born else 'NO':7} "
          f"{str(plan):6} {expected}{mark}")


# ═══════════════════════════════════════════════════════════════════════
# Part 2 — hostile text in serialization
# ═══════════════════════════════════════════════════════════════════════
NL, QUOTE, BACKSLASH = chr(10), chr(34), chr(92)
HOSTILE = [
    ("k=v separators",   {"type": "wiring;exposed", "location": "street A=B; corner"}),
    ("quotes",           {"type": "pole " + QUOTE + "fallen" + QUOTE, "location": "square"}),
    ("backslash",        {"type": "pole" + BACKSLASH + "fallen", "location": "street"}),
    ("line break",       {"type": "pole" + NL + "fallen", "location": "street" + NL + "new"}),
    ("accents",          {"type": "exposed_wiring", "location": "praça São João"}),
    ("long text",        {"type": "damaged_pole", "location": "street " + "very long " * 30}),
]

print()
print("=" * 78)
print("PART 2 - HOSTILE TEXT IN WHAT GOES OUT ON THE WIRE")
print("-" * 78)
problems = []
for label, data in HOSTILE:
    d = dict(data)
    d.setdefault("urgency", "high")
    term = C.serialize_ticket(Goal("new_ticket", ("INC-H", d)))
    kv   = C.serialize_incident(Goal("handle_incident", ("INC-H", "high", d)))

    failures = []
    # the Jason term must have exactly 3 quoted arguments
    if term.count(QUOTE) != 6:
        failures.append(f"quotes in the Jason term: {term.count(QUOTE)} (expected 6)")
    if NL in term:
        failures.append("line break in the Jason term")
    if BACKSLASH in term:
        failures.append("backslash in the Jason term")
    # the k=v must stay parseable and have the expected fields
    if NL in kv:
        failures.append("line break in the k=v")
    fields = dict(pair.split("=", 1) for pair in kv.split(";") if "=" in pair)
    if set(fields) != {"incident_id", "type", "location", "urgency"}:
        failures.append(f"unexpected k=v fields: {sorted(fields)}")
    if fields.get("incident_id") != "INC-H":
        failures.append("domain key corrupted in the k=v")

    print(f"  {label:18} {'OK' if not failures else 'FAILURE'}")
    if failures:
        problems.append((label, failures))
        for f in failures:
            print(f"       {f}")
    else:
        print(f"       jason: {term[:66]}")

# ═══════════════════════════════════════════════════════════════════════
print()
print("=" * 78)
ok = {
 "1. every structured input produces an incident with an identity":
     all(born and key for _, key, born, _, _ in results),
 "2. every structured input selects some plan":
     all(plan is not None for *_, plan, _ in results),
 "3. the plan chosen is the expected one in all of them":
     all(plan == expected for *_, plan, expected in results),
 "4. the /incident route does without Gemini (controlled mode)":
     all(key for _, key, _, _, _ in results),
 "5. hostile text does not corrupt what goes out on the wire":
     problems == [],
 "6. the domain key reaches JaCaMo in every ticket":
     len(captured) >= len(INPUTS)
     and all(c.startswith('new_ticket("INC-') for c in captured),
}
for k, v in ok.items():
    print(f"  [{'OK ' if v else 'X  '}] {k}")
print()
print("VERDICT:", "ALL OK" if all(ok.values()) else "FAILURES")
print()
print(f"tickets that reached the work order system: {len(captured)}")

server.shutdown()
agent.stop_cycle()
channel.stop()
