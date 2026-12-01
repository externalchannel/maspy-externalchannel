# -*- coding: utf-8 -*-
"""Battery for P7: a message that is not an incident produces no action.

A free-text input marked as not an incident is recorded and closed without opening a work order
or contracting a provider.
"""
import http.server
import json
import sys
import os
import socketserver
import threading
import time

import requests
from maspy import Admin, Belief

import tempfile
import uuid
from native_peers import coordinator_peers
JADE_PORT, XMPP_PORT = 9431, 9433          # ACC of the channel: JADE_PORT + 1
_jade, _xmpp = coordinator_peers(tempfile.mkdtemp(prefix="p7_peers_"), JADE_PORT, XMPP_PORT,
                                 uuid.uuid4().hex)
import incident_coordinator as C
import gemini_adapter as G

CHANNEL_PORT = 9430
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


# 0.0.0.0 and not 127.0.0.1: the work order system's destination is resolved through the
# machine's IP (jacamo-rest does not publish on localhost). Same reason as check_inputs.py.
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


def submit(incident: dict, wait: float = 2.5) -> dict:
    """Posts to the structured route and returns what happened in the world."""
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
    rep = agent.reports.get(key, {}) if key else {}
    return {"key": key, "work_order": len(captured["work_order"]),
            "spade": len(_xmpp.to_team), "jade": len(_jade.received),
            "plan": rep.get("plan"), "events": rep.get("events", [])}


INCIDENT = {"type": "damaged_pole", "location": "main street", "urgency": "high"}

print("=" * 78)
print("PART 1 - NON-INCIDENT GUARD (/incident route, no Gemini)")
print("-" * 78)

# CONSISTENT non-incident: mark false and the empty fields that go with it, the shape
# Gemini returns.
NON_INCIDENT = {"type": "", "location": "", "description": "", "urgency": "low",
                "is_incident": False}

no = submit(NON_INCIDENT)
yes = submit(dict(INCIDENT, is_incident=True))
# The structured route is a machine-to-machine contract: whoever posts there has already
# asserted it is an incident. Requiring the field would break the existing deterministic
# batteries.
missing = submit(dict(INCIDENT))

for _label, _r in (("non-incident", no), ("is_incident=true", yes),
                   ("field missing", missing)):
    print("  %-22s id=%-9s work_order=%d spade=%d jade=%d  plan=%s"
          % (_label, _r["key"], _r["work_order"], _r["spade"], _r["jade"], _r["plan"]))

print()
ok = {
 "1. is_incident=false does NOT open a work order":
     no["work_order"] == 0,
 "2. is_incident=false does NOT dispatch the in-house team":
     no["spade"] == 0,
 "3. is_incident=false does NOT go to auction on the market":
     no["jade"] == 0,
 "4. the refused message still gets an identity and an outcome":
     no["key"] is not None and "does not report a power-grid incident" in (no["plan"] or ""),
 "5. the refusal is traceable in the report":
     any("is_incident=false" in e for e in no["events"]),
 "6. is_incident=true opens a work order normally":
     yes["work_order"] == 1,
 "7. a missing field is still treated as an incident (the route's contract)":
     missing["work_order"] == 1,
 # Aggregate check: the non-incident produces NO external effect at all, at any of the three
 # captures. It is the sum of the first three, stated at once.
 "8. no external effect, on any of the three platforms":
     (no["work_order"] + no["spade"] + no["jade"]) == 0,
}
for _k, _v in ok.items():
    print("  [%s] %s" % ("OK " if _v else "X  ", _k))

print()
print("=" * 78)
print("PART 2 - RECORD OF WHAT GEMINI MARKS (no verdict)")
print("-" * 78)

TEXTS = [
    ("real incident",     "there is a fallen pole blocking the main street"),
    ("greeting",          "good morning, what are your opening hours?"),
    ("billing complaint", "my electricity bill was very high this month, I want to dispute it"),
    ("nonsense",          "asdkjh asd 123 zxc qwe"),
    ("compliment",        "thanks for yesterday's service, you were very quick"),
]

G._load_dotenv()
if not os.environ.get("GEMINI_API_KEY"):
    print("  GEMINI_API_KEY missing - part 2 skipped (does not affect the verdict).")
else:
    print("  %-20s %-13s %-22s urgency" % ("text", "is_incident", "type"))
    for _label, _text in TEXTS:
        try:
            _r = G.structure_incident(_text)
            print("  %-20s %-13s %-22s %s"
                  % (_label, _r.get("is_incident"),
                     str(_r.get("type"))[:22], _r.get("urgency")))
        except G.GeminiUnavailableError as _e:
            print("  %-20s (unavailable: %s)" % (_label, str(_e)[:40]))
    print()
    print("  A record, not a criterion: the mark comes from a probabilistic service. The")
    print("  DECISION to refuse is the agent's, over a literal, and it is traceable; the")
    print("  CLASSIFICATION is the LLM's and it is fallible. Only part 1 has a verdict.")

print()
print("=" * 78)
print("VERDICT:", "ALL OK" if all(ok.values()) else "FAILURES")
print()
print("The decisive check is negative: with is_incident=false the work order system's")
print("capture receives NO POST at all. Absence proven, not absence of a log line.")

for _s in _servers:
    _s.shutdown()
_jade.stop()
_xmpp.stop()
# stop_cycle(), and not Admin().stop_agents(): without stopping the agent's CYCLE, MASPY's
# threads keep the process alive after the verdict is printed -- that is what hung this
# battery for hours on its first run, and it is the same defect check_transport.py had had.
agent.stop_cycle()
sys.stdout.flush()
os._exit(0 if all(ok.values()) else 1)
