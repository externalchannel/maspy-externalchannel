# -*- coding: utf-8 -*-
"""Battery for P16: every accepted message reaches one recorded outcome.

Also when the delivery to the agent fails and when the channel stops with messages in the queue.
"""
import json
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import requests                                   # noqa: E402
from maspy import Admin, Agent, Belief, tell      # noqa: E402

from external_channel import ExternalChannel      # noqa: E402

PORT = 9530
SLOW_PORT = 9531                  # a peer that answers only after SLOW_S: keeps a send in flight
NOWHERE = "http://127.0.0.1:9532/inbox"           # nothing listens there
EMPTY_PORT = 9533
SLOW_S = 6.0
LOG = os.path.join(tempfile.mkdtemp(prefix="outcomes_"), "boundary_log.jsonl")
BASE = f"http://127.0.0.1:{PORT}"


class Receiver(Agent):
    """No plans: what matters here is the boundary, not the reasoning."""


# ---------------------------------------------------------------- fault injection
FAIL_FOR = {}              # agent name -> set of contents whose delivery must raise
NO_REPLY_FAILS = set()     # agent names for which delivering no_reply must raise
ON_ADD = {}                # (agent name, content) -> action run inside the delivery
raised = []


def instrument(agent):
    real_add = agent.add
    name = agent.my_name

    def add(data, *args, **kwargs):
        values = getattr(data, "values", None)
        content = values[1] if isinstance(values, tuple) and len(values) > 1 else None
        if getattr(data, "name", "") == "no_reply" and name in NO_REPLY_FAILS:
            raised.append((name, "no_reply"))
            raise RuntimeError("injected failure delivering no_reply")
        if content in FAIL_FOR.get(name, set()):
            raised.append((name, content))
            raise RuntimeError(f"injected failure delivering {content!r}")
        action = ON_ADD.pop((name, content), None)
        if action:
            action()
        return real_add(data, *args, **kwargs)
    agent.add = add


class SlowPeer(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        time.sleep(SLOW_S)
        try:
            self.send_response(202)
            self.end_headers()
        except OSError:
            pass                           # the channel gave up on the request: expected

    def log_message(self, *args):
        pass


slow = ThreadingHTTPServer(("127.0.0.1", SLOW_PORT), SlowPeer)
threading.Thread(target=slow.serve_forever, daemon=True).start()

ch = ExternalChannel.create("outcomes_channel", port=PORT)
ch.boundary_log.to_file(LOG)
ch.route("/one", belief="msg", target="alpha",
         transform=lambda p: (p.get("conversation_id"), p.get("content")))
ch.route("/all", belief="msg",                      # no target: broadcast
         transform=lambda p: (p.get("conversation_id"), p.get("content")))
ch.destination("peer", NOWHERE, correlation=lambda m: m.values[0], deadline_s=0.5)
ch.destination("slow", f"http://127.0.0.1:{SLOW_PORT}/inbox",
               correlation=lambda m: m.values[0], deadline_s=60)

empty = ExternalChannel.create("outcomes_empty", port=EMPTY_PORT)
empty.boundary_log.to_file(LOG)
empty.route("/all", belief="msg", transform=lambda p: (p.get("content"),))

alpha, beta, gamma = Receiver("alpha"), Receiver("beta"), Receiver("gamma")
for a in (alpha, beta, gamma):
    instrument(a)
Admin().connect_to([alpha, beta], [ch])
Admin().start_agents([alpha, beta])
Admin().start_event.set()
time.sleep(1.5)


def fipa(key, content):
    return {"performative": "inform", "sender": "peer@elsewhere", "receiver": "x@maspy",
            "conversation_id": key, "content": content}


def post(path, key, content, base=BASE):
    return requests.post(f"{base}{path}", json=fipa(key, content), timeout=10).status_code


def has(agent, key, content):
    return agent.get(Belief("msg", (key, content)), ck_src=False) is not None


def events():
    return [json.loads(l) for l in open(LOG, encoding="utf-8") if l.strip()]


def crossing_of(key, channel="outcomes_channel"):
    for e in events():
        if (e.get("direction") == "inbound" and e.get("key") == key
                and e.get("channel") == channel):
            return e.get("crossing")
    return None


def records(crossing, channel="outcomes_channel"):
    return [(e["direction"], e.get("reason") or e.get("agent") or e.get("outcome"))
            for e in events() if crossing and e.get("crossing") == crossing
            and e.get("channel") == channel]


# ------------------------------------------------ A) a delivery that raises
FAIL_FOR[alpha.my_name] = {"boom"}
a_status = [post("/one", "A1", "boom"), post("/one", "A2", "fine")]
time.sleep(0.6)
a_records = records(crossing_of("A1"))
a_second = has(alpha, "A2", "fine")

# ------------------------------------------------ C) broadcast to two agents
c_status = post("/all", "C1", "everyone")
time.sleep(0.6)
c_got = [has(alpha, "C1", "everyone"), has(beta, "C1", "everyone")]
c_records = records(crossing_of("C1"))

# ------------------------------------------------ D) broadcast, one recipient fails
FAIL_FOR[beta.my_name] = {"half"}
d_status = post("/all", "D1", "half")
time.sleep(0.6)
d_got = [has(alpha, "D1", "half"), has(beta, "D1", "half")]
d_records = records(crossing_of("D1"))

# ------------------------------------------------ E) an agent connects mid-broadcast
ON_ADD[(alpha.my_name, "grow")] = lambda: Admin().connect_to([gamma], [ch])
e_status = post("/all", "E1", "grow")
time.sleep(0.6)
e_got = [has(alpha, "E1", "grow"), has(beta, "E1", "grow")]
e_records = records(crossing_of("E1"))

# ------------------------------------------------ F) broadcast with no agent connected
f_resp = requests.post(f"http://127.0.0.1:{EMPTY_PORT}/all", json=fipa("F1", "nobody"),
                       timeout=10)
f_body = f_resp.json()
time.sleep(0.3)
f_records = records(crossing_of("F1", "outcomes_empty"), "outcomes_empty")

# ------------------------------------------------ B) telling the agent no_reply raises
# Run after C-F on purpose: before the fix this KILLED the worker, and the broadcast cases
# would then fail for that reason instead of their own (the counter-proof must show each
# defect by itself).
NO_REPLY_FAILS.add(alpha.my_name)
alpha.send("peer", tell, Belief("req", ("K-B", 0)), "outcomes_channel")
time.sleep(1.4)
NO_REPLY_FAILS.clear()
b_failure = [e for e in events() if e.get("direction") == "discard"
             and e.get("where") == "deadline" and e.get("reason") == "delivery_failure"]
b_worker = ch._worker_thread.is_alive()
b_status = post("/one", "B2", "after")
time.sleep(0.6)
b_after = has(alpha, "B2", "after")

# ------------------------------------------------ G) stop with work still open
ch._worker_stop.set()                     # nothing is delivered: the queue holds what arrives
time.sleep(0.4)
g_status = [post("/one", f"G{i}", "pending") for i in range(3)]
alpha.send("slow", tell, Belief("req", ("K-G", 0)), "outcomes_channel")
time.sleep(0.5)                           # the send to the slow peer is now in flight
g_waiting = ("K-G", "slow") in ch._awaited
g_inflight = bool(getattr(ch, "_inflight", {}))
t0 = time.monotonic()
ch.stop()
g_stop_s = time.monotonic() - t0
time.sleep(0.3)
g_pending = [records(crossing_of(f"G{i}")) for i in range(3)]
ev = events()
g_abandoned = [e for e in ev if e.get("direction") == "deadline_abandoned"
               and e.get("key") == "K-G"]
slow_crossing = next((e.get("crossing") for e in ev if e.get("direction") == "outbound"
                      and e.get("destination") == "slow"), None)
g_slow = [(e.get("outcome"), e.get("detail")) for e in ev
          if e.get("direction") == "send" and e.get("crossing") == slow_crossing]

# ------------------------------------------------ H) after stop
h_status, h_body = ch._receive("/one", fipa("H1", "too late"))   # a transport still delivering
h_records = records(crossing_of("H1"))
alpha.send("peer", tell, Belief("req", ("K-H", 0)), "outcomes_channel")
time.sleep(0.3)
h_waits = list(ch._awaited)
peer_crossing = [e.get("crossing") for e in events() if e.get("direction") == "outbound"
                 and e.get("destination") == "peer"][-1]
h_send = records(peer_crossing)
h_notify = ch.notify(NOWHERE, {"content": "x"}, profile="plain")

# ------------------------------------------------ the whole run
ev = events()
inbound_crossings = [(e["channel"], e["crossing"]) for e in ev if e["direction"] == "inbound"]
outcome = {(e["channel"], e.get("crossing")) for e in ev
           if e["direction"] in ("delivery", "discard")}
without_outcome = [c for c in inbound_crossings if c not in outcome]
m = dict(ch._queue_metrics)
closed = (m.get("enqueued", 0) == m.get("delivered", 0) + m.get("delivery_failed", 0)
          + m.get("discarded_on_stop", 0) and ch._delivery_queue.qsize() == 0)

print("=" * 78)
print("EVERY ACCEPTED MESSAGE REACHES A RECORDED OUTCOME (P16)")
print("-" * 78)
print(f"  injected failures     : {raised}")
print(f"  A delivery raises     : status={a_status} records={a_records} next delivered={a_second}")
print(f"  B no_reply raises     : recorded={len(b_failure)} worker alive={b_worker} "
      f"next: status={b_status} delivered={b_after}")
print(f"  C broadcast           : status={c_status} got={c_got} records={c_records}")
print(f"  D one recipient fails : status={d_status} got={d_got} records={d_records}")
print(f"  E connect mid-broadcast: status={e_status} got={e_got} records={e_records}")
print(f"  F nobody connected    : {f_resp.status_code} {f_body} records={f_records}")
print(f"  G stop                : accepted={g_status} waiting={g_waiting} in flight={g_inflight}"
      f" stop took {g_stop_s:.1f} s")
print(f"                          pending={g_pending}")
print(f"                          abandoned={len(g_abandoned)} slow send={g_slow}")
print(f"  H after stop          : receive={h_status} {h_body} records={h_records}")
print(f"                          send records={h_send} waits={h_waits} notify={h_notify}")
print(f"  metrics               : {m} queue={ch._delivery_queue.qsize()}")
print(f"  inbound crossings without an outcome: {without_outcome}")
print()

ok = {
 "1. a delivery that raises leaves a delivery_failure record in its crossing, no delivery":
     a_status == [202, 202] and ("discard", "delivery_failure") in a_records
     and not any(d == "delivery" for d, _ in a_records),
 "2. the worker survives it, and the next message is delivered":
     a_second,
 "3. a failure telling the agent no_reply is recorded, and the worker survives it":
     len(b_failure) == 1 and b_worker and b_status == 202 and b_after,
 "4. a broadcast leaves one delivery record per recipient":
     c_status == 202 and c_got == [True, True]
     and sorted(r for d, r in c_records if d == "delivery") == sorted(
         [alpha.my_name, beta.my_name]),
 "5. a recipient that fails does not stop the others: one delivery, one discard":
     d_got == [True, False] and ("delivery", alpha.my_name) in d_records
     and ("discard", "delivery_failure") in d_records,
 "6. an agent connecting in the middle of a broadcast does not interrupt it":
     e_status == 202 and e_got == [True, True]
     and sum(1 for d, _ in e_records if d == "delivery") == 2,
 "7. a broadcast with no agent connected is refused with 404 and logged":
     f_resp.status_code == 404 and f_body.get("reason") == "no_agents_connected"
     and ("discard", "no_agents_connected") in f_records,
 # Non-vacuity of 8-10: the messages were accepted, the wait and the send were open.
 "8. on stop, each message accepted and not delivered is logged as channel_stopped":
     g_status == [202, 202, 202]
     and all(("discard", "channel_stopped") in r for r in g_pending),
 "9. on stop, a pending reply wait is logged as deadline_abandoned":
     g_waiting and len(g_abandoned) == 1,
 "10. on stop, a send still in flight is cancelled and logged, within the grace period":
     g_inflight and ("failure", "channel_stopped") in g_slow and g_stop_s < SLOW_S - 1,
 "11. after stop, an inbound message is refused with 503 and logged":
     h_status == 503 and h_body.get("reason") == "channel_stopped"
     and ("discard", "channel_stopped") in h_records,
 "12. after stop, a send is refused with a record and registers no wait":
     ("discard", "channel_stopped") in h_send and h_waits == [] and h_notify is None,
 "13. every inbound crossing of the run has an outcome record":
     len(inbound_crossings) == 11 and without_outcome == [],
 "14. the counters close: enqueued = delivered + failed + discarded on stop":
     closed and m.get("enqueued", 0) > 0,
}
for k, v in ok.items():
    print("  [%s] %s" % ("OK " if v else "X  ", k))

print()
print("=" * 78)
print("VERDICT:", "ALL OK" if all(ok.values()) else "FAILURES")
print()
print("A 202 is a promise that the message will have an outcome. Delivered, failed or")
print("discarded on shutdown -- but recorded, never lost between the queue and the agent.")
sys.stdout.flush()
for a in (alpha, beta, gamma):
    a.stop_cycle()
empty.stop()
os._exit(0 if all(ok.values()) else 1)
