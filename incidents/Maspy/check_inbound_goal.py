# -*- coding: utf-8 -*-
"""Battery for P14: an external message produces a goal that fires a plan.

A route declared with goal= turns the inbound message into a MASPY goal, which activates the
applicable plan through the native selection mechanism.
"""
import json
import os
import sys
import tempfile
import time

import requests
from maspy import Admin, Agent, Any, Goal, gain, pl

from external_channel import ExternalChannel

PORT = 9490
LOG = os.path.join(tempfile.mkdtemp(prefix="goal_"), "boundary_log.jsonl")

# What the plan saw, in the order it fired: (source, values).
ACTIVATIONS = []


class Operator(Agent):
    """An agent with nothing boundary-related: just a plan with a native trigger on a Goal."""

    @pl(gain, Goal("handle_request", (Any, Any)))
    def handle(self, src, data):
        ACTIVATIONS.append((src, tuple(data)))


channel = ExternalChannel.create("goal_channel", port=PORT)
channel.boundary_log.to_file(LOG)
# Route with an envelope: the sender comes from the message.
channel.route("/request", goal="handle_request", target="operator",
              transform=lambda p: (p.get("id", "?"), p.get("type", "?")))
# Route without an envelope: the route itself answers for the source.
channel.route("/plain_request", goal="handle_request", target="operator",
              transform=lambda p: (p.get("id", "?"), p.get("type", "?")),
              source="control_panel")

agent = Operator("operator")
Admin().connect_to([agent], [channel])
Admin().start_agents([agent])
Admin().start_event.set()
time.sleep(1.5)

base = f"http://127.0.0.1:{PORT}"

# 1) with a FIPA-ACL envelope: the content is a JSON object, and the sender is declared.
r_env = requests.post(f"{base}/request", timeout=5, json={
    "performative": "request",
    "sender":       "supervisor@plant",
    "receiver":     "operator@maspy",
    "content":      json.dumps({"id": "RQ-1", "type": "inspection"}),
    "conversation_id": "RQ-1",
})
time.sleep(1.2)

# 2) without an envelope: the payload IS the content, and the route declares the source.
r_plain = requests.post(f"{base}/plain_request", timeout=5,
                        json={"id": "RQ-2", "type": "repair"})
time.sleep(1.2)

ev = [json.loads(l) for l in open(LOG, encoding="utf-8") if l.strip()]
inbound = [e for e in ev if e.get("direction") == "inbound"]
deliveries = [e for e in ev if e.get("direction") == "delivery"]
sources = [s for s, _ in ACTIVATIONS]
values = [v for _, v in ACTIVATIONS]

print()
print("plan activations  :", ACTIVATIONS)
print("inbound in the log:", [(e.get("route"), e.get("structure"), e.get("sender"))
                              for e in inbound])
print()

ok = {
 "1. the goal with an envelope fired the native plan":
     len(ACTIVATIONS) >= 1,
 "2. the values came from the message content":
     ("RQ-1", "inspection") in values,
 "3. the source is the sender declared in the envelope":
     "supervisor@plant" in sources,
 "4. the goal without an envelope also fired the plan":
     len(ACTIVATIONS) == 2,
 "5. the values of the envelope-less message are correct":
     ("RQ-2", "repair") in values,
 "6. without an envelope, the source is the one declared in the route":
     "control_panel" in sources,
 "7. both crossings were logged as Goal":
     len(inbound) == 2 and all(e.get("structure") == "Goal" for e in inbound),
 "8. both were accepted and delivered":
     r_env.status_code == 202 and r_plain.status_code == 202 and len(deliveries) == 2,
}
for k, v in ok.items():
    print("  [%s] %s" % ("OK " if v else "X  ", k))

print()
print("=" * 78)
print("VERDICT:", "ALL OK" if all(ok.values()) else "FAILURES")
print()
channel.stop()
time.sleep(0.5)
sys.stdout.flush()
sys.stderr.flush()
os._exit(0 if all(ok.values()) else 1)
