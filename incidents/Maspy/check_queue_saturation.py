# -*- coding: utf-8 -*-
"""Battery for P9: queue saturation is declared, not silent.

The delivery queue has a bound. When it is full, the message is refused, the refusal is logged
and, on HTTP, declared to the sender; refused messages never reach the agent.
"""
import os

# Before importing the channel: the bound is read from the environment in __init__.
os.environ["EXTERNAL_CHANNEL_QUEUE_MAX"] = "5"

import time                                    # noqa: E402

import requests                                # noqa: E402
from maspy import Admin, Agent, Belief, Any    # noqa: E402

from external_channel import ExternalChannel   # noqa: E402

PORT = 9450
LIMIT = 5
SENDS = 12


class Receiver(Agent):
    """No plans: what matters here is the boundary, not the reasoning."""


channel = ExternalChannel.create("saturation_channel", port=PORT)
channel.route("/ping", belief="ping", target="receiver",
              transform=lambda p: (p.get("n", 0),))

agent = Receiver("receiver")
Admin().connect_to([agent], [channel])
Admin().start_agents([agent])
Admin().start_event.set()
time.sleep(1.5)

# Stops the worker: with no consumer, the queue fills and the bound is actually exercised.
channel._worker_stop.set()
time.sleep(0.5)

print("=" * 78)
print("DELIVERY QUEUE SATURATION")
print("-" * 78)
print(f"  configured bound : {channel._queue_max}")
print(f"  sends            : {SENDS}")
print("  worker stopped, so that the queue really fills up")
print()

accepted, rejected, first_rejection = 0, 0, None
for n in range(SENDS):
    r = requests.post(f"http://localhost:{PORT}/ping", json={"n": n}, timeout=5)
    if r.status_code == 202:
        accepted += 1
    elif r.status_code == 503:
        rejected += 1
        if first_rejection is None:
            first_rejection = r.json()

print(f"  accepted (202)   : {accepted}")
print(f"  rejected (503)   : {rejected}")
print(f"  body of the 1st rejection: {first_rejection}")

info = requests.get(f"http://localhost:{PORT}/info", timeout=5).json()
m = info["queue_metrics"]
print()
print(f"  /info queue_size : {info['queue_size']}")
print(f"  /info queue_max  : {info['queue_max']}")
print(f"  /info metrics    : {m}")

# Resumes delivery and looks at the AGENT: which of the 12 numbered messages reached it?
channel._worker_stop.clear()
channel._start_worker()
time.sleep(1.5)
found = agent.get(Belief("ping", Any), all=True, ck_src=False) or []
delivered = sorted({b.values for b in found})
accepted_ns = list(range(LIMIT))            # the first LIMIT sends were the accepted ones
refused_ns = list(range(LIMIT, SENDS))
print(f"  delivered to the agent after resuming: {delivered}")

print()
ok = {
 "1. the queue never goes beyond the configured bound":
     info["queue_size"] == LIMIT,
 "2. the excess is rejected, not accepted":
     accepted == LIMIT and rejected == SENDS - LIMIT,
 # The decisive check: 503, not 202. A 202 would be lying about the enqueueing.
 "3. the rejection uses 503 and states the reason":
     first_rejection is not None
     and first_rejection.get("reason") == "queue_saturated"
     and first_rejection.get("queued") is False,
 "4. the sender gets the bound along with the refusal":
     first_rejection is not None and first_rejection.get("queue_max") == LIMIT,
 "5. the rejections are counted":
     m["rejected_saturation"] == SENDS - LIMIT,
 "6. the queue peak is recorded":
     m["peak"] == LIMIT,
 "7. what got in was counted as enqueued":
     m["enqueued"] == LIMIT,
 # No silent discard: every message sent had a declared outcome.
 "8. every send had an explicit outcome (202 or 503)":
     accepted + rejected == SENDS,
 "9. after delivery resumes, exactly the accepted messages reach the agent":
     delivered == accepted_ns,
 "10. none of the refused messages reaches the agent":
     not set(delivered) & set(refused_ns),
}
for k, v in ok.items():
    print("  [%s] %s" % ("OK " if v else "X  ", k))

print()
print("=" * 78)
print("VERDICT:", "ALL OK" if all(ok.values()) else "FAILURES")
print()
print("The boundary declares what it could not accept. It is the same discipline as the")
print("outbound discard (boundary log), applied to the inbound direction.")

agent.stop_cycle()
