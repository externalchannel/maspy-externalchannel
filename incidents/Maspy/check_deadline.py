# -*- coding: utf-8 -*-
"""Battery for P15: a declared reply deadline is kept.

When a destination declares a deadline, the boundary waits for a message with the same
correlation key; if none arrives in time, the sender receives the belief no_reply. A refused
reply does not end the wait.
"""
import json
import os
import sys
import tempfile
import time

# Before importing the channel: the bound is read from the environment in __init__.
os.environ["EXTERNAL_CHANNEL_QUEUE_MAX"] = "2"

import requests                                   # noqa: E402
from maspy import Admin, Agent, Belief, tell      # noqa: E402

from external_channel import ExternalChannel      # noqa: E402

PORT = 9490
DEADLINE = 1.0
WAIT = DEADLINE + 0.8
LOG = os.path.join(tempfile.mkdtemp(prefix="deadline_"), "boundary_log.jsonl")
NOWHERE = f"http://127.0.0.1:{PORT + 1}/inbox"   # nothing listens: the send fails, the wait
                                                  # is registered before it, as in the real path


class Asker(Agent):
    """No plans: what matters here is the boundary, not the reasoning."""


def _missing_key(msg):
    raise IndexError("the message carries no incident id")


ch = ExternalChannel.create("deadline_channel", port=PORT)
ch.boundary_log.to_file(LOG)
ch.route("/reply", belief="reply", target="asker",
         transform=lambda p: (p.get("conversation_id"), p.get("content")))
ch.destination("peer", NOWHERE, correlation=lambda m: m.values[0], deadline_s=DEADLINE)
ch.destination("peer_2", NOWHERE, correlation=lambda m: m.values[0], deadline_s=DEADLINE)
ch.destination("peer_failing_key", NOWHERE, correlation=_missing_key, deadline_s=DEADLINE)
ch.destination("peer_none_key", NOWHERE, correlation=lambda m: None, deadline_s=DEADLINE)

ag = Asker("asker")
Admin().connect_to([ag], [ch])
Admin().start_agents([ag])
Admin().start_event.set()
time.sleep(1.5)

BASE = f"http://127.0.0.1:{PORT}"


def ask(destination, key):
    ag.send(destination, tell, Belief("request", (key, 0)), "deadline_channel")
    time.sleep(0.3)


def reply(key, text):
    return requests.post(f"{BASE}/reply", timeout=5, json={
        "performative": "inform", "sender": "peer@elsewhere", "receiver": "asker@maspy",
        "conversation_id": key, "content": text})


def waiting(key, destination="peer"):
    return (key, destination) in ch._awaited


def no_reply(key, destination="peer"):
    return ag.get(Belief("no_reply", (key, destination)), ck_src=False) is not None


def got_reply(key, text):
    return ag.get(Belief("reply", (key, text)), ck_src=False) is not None


# ---------------------------------------------- A) no reply at all
ask("peer", "K-A")
a_waiting = waiting("K-A")
time.sleep(WAIT)
a_no_reply = no_reply("K-A")

# ---------------------------------------------- B) reply accepted in time
ask("peer", "K-B")
b_status = reply("K-B", "ok").status_code
time.sleep(0.3)
b_waiting_after = waiting("K-B")
time.sleep(WAIT)
b_no_reply = no_reply("K-B")
b_delivered = got_reply("K-B", "ok")

# ---------------------------------------------- C) reply refused for saturation
ch._worker_stop.set()                       # no consumer: the queue really fills up
time.sleep(0.5)
fill = [reply(None, f"filler {i}").status_code for i in range(2)]
ask("peer", "K-C")
c_status = reply("K-C", "too late for the queue").status_code
c_waiting_after = waiting("K-C")
ch._worker_stop.clear()                     # delivery resumes; the worker also watches deadlines
ch._start_worker()
time.sleep(WAIT)
c_no_reply = no_reply("K-C")
c_delivered = got_reply("K-C", "too late for the queue")

# ---------------------------------------------- D) deadline declared, key not available
ask("peer_failing_key", "K-D1")
ask("peer_none_key", "K-D2")
d_waits = [k for k in ch._awaited if k[1] in ("peer_failing_key", "peer_none_key")]

# ---------------------------------------------- E) reply after the deadline
ask("peer", "K-E")
time.sleep(WAIT)
e_no_reply_before = no_reply("K-E")
e_status = reply("K-E", "late").status_code
time.sleep(0.6)
e_delivered = got_reply("K-E", "late")
e_no_reply_after = no_reply("K-E")

# ---------------------------------------------- F) two destinations waiting on the same key
ask("peer", "K-F")
ask("peer_2", "K-F")
f_both_waiting = waiting("K-F", "peer") and waiting("K-F", "peer_2")
f_status = reply("K-F", "only peer answered").status_code
time.sleep(0.3)
f_waiting_after = [d for d in ("peer", "peer_2") if waiting("K-F", d)]
time.sleep(WAIT)
f_no_reply_peer_2 = no_reply("K-F", "peer_2")

time.sleep(0.5)
ev = [json.loads(l) for l in open(LOG, encoding="utf-8") if l.strip()]
expired = [e.get("key") for e in ev if e.get("direction") == "deadline_expired"]
ignored = [(e.get("destination"), e.get("reason")) for e in ev
           if e.get("direction") == "deadline_ignored"]
outbound_to = [e.get("destination") for e in ev if e.get("direction") == "outbound"]

print("=" * 78)
print("REPLY DEADLINE (P15)")
print("-" * 78)
print(f"  deadline                         : {DEADLINE} s")
print(f"  A no reply      : waiting={a_waiting} no_reply={a_no_reply}")
print(f"  B accepted reply: status={b_status} waiting after={b_waiting_after} "
      f"no_reply={b_no_reply} delivered={b_delivered}")
print(f"  C refused reply : fill={fill} status={c_status} waiting after={c_waiting_after} "
      f"no_reply={c_no_reply} delivered={c_delivered}")
print(f"  D missing key   : waits={d_waits} logged={ignored}")
print(f"  E late reply    : no_reply before={e_no_reply_before} status={e_status} "
      f"delivered={e_delivered} no_reply after={e_no_reply_after}")
print(f"  F same key, two : both waiting={f_both_waiting} status={f_status} "
      f"still waiting={f_waiting_after} no_reply(peer_2)={f_no_reply_peer_2}")
print(f"  deadline_expired in the log     : {expired}")
print()

ok = {
 "1. without a reply, the agent receives no_reply after the deadline":
     a_waiting and a_no_reply,
 "2. the expiry is recorded in the boundary log":
     "K-A" in expired,
 "3. an accepted reply ends the wait":
     b_status == 202 and not b_waiting_after,
 "4. after an accepted reply there is no no_reply, and the reply reaches the agent":
     not b_no_reply and b_delivered,
 # Non-vacuity: check 6 only means something if the reply was in fact refused.
 "5. the reply in case C was really refused for saturation (503)":
     fill == [202, 202] and c_status == 503,
 "6. a refused reply does NOT end the wait":
     c_waiting_after,
 "7. after the refused reply, the agent still receives no_reply":
     c_no_reply,
 "8. the refused reply never reaches the agent":
     not c_delivered,
 "9. a deadline without an extractable key registers no wait":
     d_waits == [],
 "10. the ignored deadline is recorded in the boundary log, for both causes":
     ("peer_failing_key", "key_extraction_failed") in ignored
     and ("peer_none_key", "no_key") in ignored,
 "11. the message is still sent when the key is missing":
     "peer_failing_key" in outbound_to and "peer_none_key" in outbound_to,
 "12. a late reply is delivered, and the no_reply already given stays":
     e_no_reply_before and e_status == 202 and e_delivered and e_no_reply_after,
 # Declared restriction, not a promise: the wait ends by key, for every destination.
 "13. [restriction] one accepted reply ends the waits of all destinations on that key":
     f_both_waiting and f_status == 202 and f_waiting_after == []
     and not f_no_reply_peer_2,
}
for k, v in ok.items():
    print("  [%s] %s" % ("OK " if v else "X  ", k))

print()
print("=" * 78)
print("VERDICT:", "ALL OK" if all(ok.values()) else "FAILURES")
print()
print("A refused message has no effect on the agent -- not even the effect of silencing the")
print("notice that its reply never came.")
sys.stdout.flush()
ag.stop_cycle()
os._exit(0 if all(ok.values()) else 1)
