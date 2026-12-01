# -*- coding: utf-8 -*-
"""Battery for P8: an inconsistent structure does not tie up the standby team.

When the structure returned for a call contradicts itself, the coordinator proceeds as medium
urgency and does not dispatch the scarce standby team.
"""
import http.server
import json
import sys
import socketserver
import threading
import time

import requests
from maspy import Admin, Belief

import os
import tempfile
import uuid
from native_peers import coordinator_peers
JADE_PORT, XMPP_PORT = 9441, 9443          # ACC of the channel: JADE_PORT + 1
_jade, _xmpp = coordinator_peers(tempfile.mkdtemp(prefix="p8_peers_"), JADE_PORT, XMPP_PORT,
                                 uuid.uuid4().hex)
import incident_coordinator as C

CHANNEL_PORT = 9440
CAPTURES = {8080: "work_order"}
captured = {"work_order": []}


def _handler(bucket):
    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            n = int(self.headers.get("Content-Length", 0))
            raw = self.rfile.read(n) or b"{}"
            try:
                p = json.loads(raw)
            except json.JSONDecodeError:
                p = {"raw": raw.decode("utf-8", "replace")}
            captured[bucket].append(p.get("content", p))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *a):
            pass
    return H


socketserver.TCPServer.allow_reuse_address = True
_servers = []
for _port, _bucket in CAPTURES.items():
    _s = socketserver.TCPServer(("0.0.0.0", _port), _handler(_bucket))
    threading.Thread(target=_s.serve_forever, daemon=True).start()
    _servers.append(_s)

channel = C.configure_channel(port=CHANNEL_PORT)
# The coordinator's XMPP session must be open before anything is submitted: otherwise a
# delegation fails to leave and "spade == 0" would hold for the wrong reason.
_t0 = time.time()
while "maspy@localhost" not in _xmpp.sessions and time.time() - _t0 < 20:
    time.sleep(0.1)
if "maspy@localhost" not in _xmpp.sessions:
    print("  [X  ] the coordinator's XMPP session did not open against the stand-in")
    print("VERDICT: FAILURES")
    os._exit(1)
agent = C.IncidentCoordinator("coordinator")
Admin().connect_to([agent], [channel])
Admin().start_agents([agent])
Admin().start_event.set()
time.sleep(1.0)
agent.add(Belief("provider_available", ("team_alpha",), source="spade"))
time.sleep(0.4)


def submit(incident: dict, wait: float = 2.0) -> dict:
    """Posts, AUTHORIZES (what the organization would do) and returns what happened in the
        world.
    """
    for b in captured.values():
        b.clear()
    _xmpp.to_team.clear()
    _jade.received.clear()
    before = set(agent.reports)
    requests.post("http://localhost:%d/incident" % CHANNEL_PORT,
                  json=incident, timeout=10)
    time.sleep(wait)
    new = set(agent.reports) - before
    key = sorted(new)[-1] if new else None
    if key:
        agent.add(Belief("ticket_confirmed", (key, "authorized"),
                         source="work_order_agent@jacamo"))
        time.sleep(wait)
    rep = agent.reports.get(key, {}) if key else {}
    return {"key": key, "work_order": len(captured["work_order"]),
            "spade": len(_xmpp.to_team), "jade": len(_jade.received),
            "plan": rep.get("plan"), "events": rep.get("events", [])}


print("=" * 78)
print("PART 1 - THE GUARD CLASSIFIES THE STRUCTURE (no Gemini, no external network)")
print("-" * 78)
print("  %-46s %s" % ("structure", "literal"))
LITERAL_CASES = [
    ("consistent, it is an incident",
     {"type": "damaged_pole", "location": "street A", "urgency": "high"}, "yes"),
    ("consistent, it is not an incident",
     {"type": "", "location": "", "urgency": "low", "is_incident": False}, "no"),
    ("contradicts: non-incident WITH a type",
     {"type": "street_lighting", "location": "street B", "urgency": "low",
      "is_incident": False}, "review"),
    ("contradicts: incident WITHOUT a type",
     {"type": "", "location": "street C", "urgency": "high", "is_incident": True}, "review"),
    ("urgency outside the enum",
     {"type": "damaged_pole", "location": "street D", "urgency": "critical"}, "review"),
    ("urgency missing",
     {"type": "damaged_pole", "location": "street E"}, "review"),
]
literals = []
for _label, _d, _exp in LITERAL_CASES:
    _got = C.incident_literal(_d)
    literals.append((_label, _got, _exp))
    print("  %-46s %-8s %s" % (_label, _got, "" if _got == _exp else "<<< " + _exp))

print()
print("=" * 78)
print("PART 2 - WHAT HAPPENS IN THE WORLD")
print("-" * 78)

# Contradicts (non-incident with a type) and on top of that would ask for the team: high
# urgency. It is the case P7 alone does not cover -- it would discard it, and discarding is
# wrong.
contradicts_high = submit({"type": "exposed_wiring", "location": "street F",
                           "urgency": "high", "is_incident": False})
# Control: consistent and truly high -> the guard must NOT get in the way of the legitimate path.
consistent_high = submit({"type": "exposed_wiring", "location": "street G",
                          "urgency": "high", "is_incident": True})
# It is the emergency with no address.
high_without_location = submit({"type": "exposed_wiring", "location": "",
                                "urgency": "high", "is_incident": True})

for _label, _r in (("contradicts + high", contradicts_high),
                   ("consistent + high", consistent_high),
                   ("high without location", high_without_location)):
    print("  %-22s id=%-9s work_order=%d spade=%d jade=%d"
          % (_label, _r["key"], _r["work_order"], _r["spade"], _r["jade"]))

print()
ok = {
 "1. a structure that contradicts itself becomes the literal 'review'":
     all(g == e for _, g, e in literals),
 # Discarding would repeat the error P7 fixes, only from the other side: the incident
 # exists and disappears. The guard is only useful if it does NOT discard.
 "2. inconsistent is NOT discarded - it opens a ticket normally":
     contradicts_high["work_order"] == 1 and contradicts_high["key"] is not None,
 "3. inconsistent does NOT tie up the standby team":
     contradicts_high["spade"] == 0,
 "4. inconsistent is handled anyway, through the market":
     contradicts_high["jade"] == 1,
 "5. the downgrade is traceable in the report":
     any("urgency downgraded to medium" in e for e in contradicts_high["events"]),
 "6. the specific inconsistency is named in the report":
     any("inconsistent structure" in e for e in contradicts_high["events"]),
 # Without this control the battery would pass with a guard that blocks everything.
 "7. consistent + high STILL dispatches the standby team":
     consistent_high["spade"] == 1 and consistent_high["jade"] == 0,
 "8. an empty location does NOT downgrade - the emergency with no address still dispatches the team":
     high_without_location["spade"] == 1,
}
for _k, _v in ok.items():
    print("  [%s] %s" % ("OK " if _v else "X  ", _k))

print()
print("=" * 78)
print("VERDICT:", "ALL OK" if all(ok.values()) else "FAILURES")
print()
print("The guard does not read the free text and classifies nothing: it only checks whether")
print("the structure contradicts itself. It does not block (check 7) and does not discard")
print("(check 2) -- it downgrades, and leaves the reason written down (5 and 6).")

for _s in _servers:
    _s.shutdown()
_jade.stop()
_xmpp.stop()
agent.stop_cycle()
sys.stdout.flush()
os._exit(0 if all(ok.values()) else 1)
