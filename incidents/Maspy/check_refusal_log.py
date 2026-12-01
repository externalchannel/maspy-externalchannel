# -*- coding: utf-8 -*-
"""Battery for P13: every refusal by the boundary is declared and logged.

Invalid channel token, invalid JSON, unknown route, payload invalid for the profile, processing
failure, provenance and saturation: each refusal is written to the boundary log with its reason.
"""
import json
import os
import sys
import tempfile
import time

import requests
from maspy import Admin, Agent, Belief, tell, Any

from external_channel import ExternalChannel

PORT = 9480
TOKEN = "channel-secret"
LOG = os.path.join(tempfile.mkdtemp(prefix="refusals_"), "boundary_log.jsonl")


class Receiver(Agent):
    pass


channel = ExternalChannel.create("refusals_channel", port=PORT, api_key=TOKEN)
channel.boundary_log.to_file(LOG)
channel.route("/inbound", belief="state", target="receiver",
              transform=lambda p: (p.get("content", ""),))
# a route naming an agent this channel does not have
channel.route("/ghost", belief="state", target="nobody_here",
              transform=lambda p: (p.get("content", ""),))
# destination with a profile that only accepts inform/propose: a `tell` mapped to "agree"
# has no defined effect and fails at encoding.
channel.destination("fake_work_order", f"http://127.0.0.1:{PORT + 1}/inbox",
                    performatives={"tell": "agree"}, profile="jacamo-rest")
# destination with a nonexistent address scheme
channel.destination("destination_without_transport", "zmq://127.0.0.1:1/inbox",
                    performatives={"tell": "inform"})

agent = Receiver("receiver")
Admin().connect_to([agent], [channel])
Admin().start_agents([agent])
Admin().start_event.set()
time.sleep(1.5)

base = f"http://127.0.0.1:{PORT}"
auth = {"Authorization": f"Bearer {TOKEN}"}

r1 = requests.post(f"{base}/inbound", json={"content": "x"}, timeout=5)
r2 = requests.post(f"{base}/inbound", data="{not json", headers=auth, timeout=5)
r3 = requests.post(f"{base}/nonexistent_route", json={"content": "x"}, headers=auth, timeout=5)
r4 = requests.post(f"{base}/inbound", headers=auth, timeout=5,
                   json={"performative": "does_not_exist", "sender": "a", "receiver": "b",
                         "content": "c"})
r_list = requests.post(f"{base}/inbound", data="[1, 2, 3]", headers=auth, timeout=5)
r5 = requests.post(f"{base}/inbound", json={"content": "ok"}, headers=auth, timeout=5)


def fipa(**over):
    m = {"performative": "inform", "sender": "a@x", "receiver": "receiver@maspy",
         "content": "v=1"}
    m.update(over)
    return m


def post(path, body):
    return requests.post(f"{base}{path}", json=body, headers=auth, timeout=5)


# fields of the wrong type, in each of the three profiles
r_types_fipa = [post("/inbound", fipa(sender=42)),
                post("/inbound", fipa(performative=["inform"])),
                post("/inbound", fipa(reply_by=42))]
r_content_number = post("/inbound", fipa(content=42))
r_types_other = [post("/inbound", {"content": "x", "priority": [1]}),            # plain
                 # a Jason performative: read by the jacamo-rest profile
                 post("/inbound", {"performative": "tell", "content": 42})]      # jacamo-rest
# a valid message on a route whose agent does not exist, with an empty queue
r_ghost = post("/ghost", fipa())


def post_raw(body: bytes):
    headers = dict(auth, **{"Content-Type": "application/json"})
    try:
        return requests.post(f"{base}/inbound", data=body, headers=headers, timeout=10)
    except requests.RequestException:
        return None


# bodies the HTTP adapter must refuse before any profile (checks 16-18)
r_big = post_raw(b'{"content": "' + b"x" * (1024 ** 2) + b'"}')
r_not_text = post_raw(bytes([0x7B, 0xFF, 0xFE, 0x7D]))
r_deep = post_raw(("[" * 200000 + "]" * 200000).encode())
# near-valid envelopes: each is FIPA-shaped and misses something (check 19)
r_near = [post("/inbound", {"performative": "inform", "receiver": "receiver@maspy",
                            "content": "x"}),                                   # no sender
          post("/inbound", {"sender": "a@x", "receiver": "receiver@maspy",
                            "content": "x"}),                                   # no performative
          post("/inbound", {"performative": "bogus", "content": "x"})]          # unknown act
# priority in the envelope-less profile, held to the FIPA rule (check 20)
r_priority = [post("/inbound", {"content": "x", "priority": 7}),
              post("/inbound", {"content": "x", "priority": True})]
# a sender made of spaces, in the jacamo-rest profile (check 21)
r_blank = post("/inbound", {"performative": "tell", "sender": "   ", "content": "x"})


def status(r):
    return r.status_code if r is not None else None


def error(r):
    try:
        return r.json().get("error", "")
    except Exception:
        return ""

agent.send("fake_work_order", tell, Belief("state", ("x",)), "refusals_channel")
agent.send("destination_without_transport", tell, Belief("state", ("x",)), "refusals_channel")
time.sleep(1.5)

ev = [json.loads(l) for l in open(LOG, encoding="utf-8") if l.strip()]
reasons = [e.get("reason") for e in ev if e.get("direction") == "discard"]
print("HTTP status:", r1.status_code, r2.status_code, r3.status_code, r4.status_code,
      r5.status_code)
print("reasons logged:", reasons)
types_status = [r.status_code for r in r_types_fipa + [r_content_number] + r_types_other]
ghost_body = r_ghost.json() if r_ghost.headers.get("Content-Type", "").startswith(
    "application/json") else {}
print("wrong types:", types_status, "| ghost route:", r_ghost.status_code, ghost_body)
print("bodies (big, not text, deep):", status(r_big), status(r_not_text), status(r_deep))
print("near-valid envelopes:", [(status(r), error(r)[:45]) for r in r_near])
print("priority 7 / true:", [status(r) for r in r_priority], "| blank sender:", status(r_blank))
delivered = sorted({str(b.values) for b in
                    (agent.get(Belief("state", Any), all=True, ck_src=False) or [])})
print("delivered to the agent:", delivered)

ok = {
 "1. invalid token logged":                  "invalid_channel_token" in reasons,
 "2. invalid json logged":                   "invalid_json" in reasons,
 "3. nonexistent route logged":              "route_not_registered" in reasons,
 "4. payload invalid for the profile":       "payload_invalid_for_profile" in reasons,
 "5. encoding failure outbound":             reasons.count("encoding_failure") >= 1,
 "6. address without transport outbound":    reasons.count("encoding_failure") >= 2,
 "7. a JSON body that is not an object is refused with 400":
     r_list.status_code == 400 and "body_not_json_object" in reasons,
 "8. the valid message still gets in":       r5.status_code == 202,
 # 7 above + 6 wrong-type payloads + 1 missing agent + 3 bodies + 3 near-valid envelopes
 # + 2 priorities + 1 blank sender
 "9. no more discards than expected":        len(reasons) == 23,
 "10. FIPA fields of the wrong type are refused with 400, not a bare 500":
     [r.status_code for r in r_types_fipa] == [400, 400, 400],
 "11. a content that is neither text nor a JSON object is refused with 400":
     r_content_number.status_code == 400,
 "12. wrong types in the envelope-less and jacamo-rest profiles are refused with 400":
     [r.status_code for r in r_types_other] == [400, 400],
 # 1 (check 4) + 6 wrong types + 6 of checks 19-21
 "13. every wrong-type refusal is logged with its reason":
     reasons.count("payload_invalid_for_profile") == 1 + 6 + 6,
 "14. a route to a missing agent answers 404 agent_not_found, not 503 saturation":
     r_ghost.status_code == 404 and ghost_body.get("reason") == "agent_not_found"
     and "agent_not_found" in reasons and "queue_saturated" not in reasons,
 "15. only the valid message reaches the agent":
     delivered == ["ok"],
 "16. a body over the size limit is refused with 413 and logged":
     status(r_big) == 413 and "body_too_large" in reasons,
 "17. a body that is not valid text is refused with 400 and logged":
     status(r_not_text) == 400 and "invalid_encoding" in reasons,
 "18. a JSON nested deeper than the parser goes is refused with 400 and logged":
     status(r_deep) == 400 and reasons.count("invalid_json") == 2,
 "19. a near-valid FIPA envelope is refused by the FIPA profile, not taken by another":
     [status(r) for r in r_near] == [400, 400, 400]
     and all("profile 'fipa'" in error(r) for r in r_near),
 "20. the envelope-less profile holds priority to the FIPA rule (7 and true refused)":
     [status(r) for r in r_priority] == [400, 400],
 "21. a blank sender is refused in the jacamo-rest profile too":
     status(r_blank) == 400 and "profile 'jacamo-rest'" in error(r_blank),
}
for k, v in ok.items():
    print(f"  [{'OK ' if v else 'X  '}] {k}")
print("VERDICT:", "ALL OK" if all(ok.values()) else "FAILURES")
channel.stop()
time.sleep(0.5)
# flush before _exit: without it the buffered output is lost when this test runs inside
# validate.py, which captures stdout -- and the property shows up as "no verdict".
sys.stdout.flush()
sys.stderr.flush()
os._exit(0 if all(ok.values()) else 1)
