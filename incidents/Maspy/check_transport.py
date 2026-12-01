# -*- coding: utf-8 -*-
"""Battery for P4 and P5: the transport changes without changing the agent.

The same pair of agents, with the same code, exchanges messages over HTTP and in memory; only
the configuration changes, and the source and correlation key are preserved.
"""
import json
import os
import socket
import tempfile
import time
from datetime import datetime

from maspy import Admin, Agent, Belief, Goal, Any, pl, gain, achieve
from external_channel import ExternalChannel, LANGUAGE_KV, _IN_MEMORY_CHANNELS

PORT_A_HTTP = 9371
PORT_B_HTTP = 9372
PORT_A_MEM  = 9373          # reserved, but NOT opened in the in-memory round

received = []


class Sender(Agent):
    """Speaks MASPY's native API. Knows neither transport nor URL."""

    @pl(gain, Belief("fire", (Any, Any)))
    def fire(self, src, data):
        key, status = data
        self.send("peer", achieve, Goal("notice", (key, status)), self.channel)


class Receiver(Agent):
    @pl(gain, Belief("notice", (Any, Any)))
    def note(self, src, data):
        received.append((data[0], data[1], src))


class Holder(Agent):
    """Round 3: only holds what arrives."""


def serialize(msg) -> str:
    return f"incident_id={msg.values[0]};status={msg.values[1]}"


def transform(p) -> tuple:
    kv = dict(pair.split("=", 1) for pair in (p.get("content") or "").split(";")
              if "=" in pair)
    return (kv.get("incident_id", "?"), kv.get("status", "?"))


def build(name_a, name_b, port_a, port_b, transport, peer_address):
    """Builds the pair of channels. Only `transport` and `peer_address` change between rounds."""
    channel_a = ExternalChannel.create(name_a, port=port_a, transport=transport)
    channel_b = ExternalChannel.create(name_b, port=port_b, transport=transport)

    channel_a.destination("peer", peer_address,
                          performatives={"achieve": "inform"}, profile="fipa",
                          serialize=serialize, correlation=lambda m: m.values[0],
                          language=LANGUAGE_KV, receiver="receiver@maspy")
    channel_b.route("/inbound", belief="notice", target="receiver",
                    transform=transform)

    sender   = Sender("sender")
    sender.channel = name_a
    receiver = Receiver("receiver")
    Admin().connect_to([sender], [channel_a])
    Admin().connect_to([receiver], [channel_b])
    Admin().start_agents([sender, receiver])
    Admin().start_event.set()
    time.sleep(1.2)
    return channel_a, channel_b, sender, receiver


def port_open(port: int) -> bool:
    s = socket.socket()
    s.settimeout(0.5)
    try:
        s.connect(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        s.close()


# ------------------------------------------------------ round 1: over HTTP
print("=" * 72)
print("ROUND 1 — destination http://127.0.0.1:%d/inbound" % PORT_B_HTTP)
ca, cb, sender, receiver = build(
    "channel_a_http", "channel_b_http", PORT_A_HTTP, PORT_B_HTTP,
    "http", f"http://127.0.0.1:{PORT_B_HTTP}/inbound")
sender.add(Belief("fire", ("INC-H1", "authorized")))
time.sleep(2.0)
via_http = list(received)
port_b_open = port_open(PORT_B_HTTP)
# Stop the agents' cycles, not only the channels: without this MASPY's cycle threads stay
# alive and the PROCESS does not end. The script printed the verdict and hung -- run alone
# the process ended up exiting in ~90 s, but inside validate.py, with other batteries
# before it, it exceeded the 400 s limit and P4 showed up as NOT MET. The other batteries
# already called stop_cycle(); this one did not.
sender.stop_cycle(); receiver.stop_cycle()
ca.stop(); cb.stop()
time.sleep(0.8)

# --------------------------------------------------- round 2: over memory
received.clear()
print("ROUND 2 — destination mem://channel_b_mem/inbound")
ca2, cb2, sender2, receiver2 = build(
    "channel_a_mem", "channel_b_mem", PORT_A_MEM, PORT_A_MEM + 1,
    "memory", "mem://channel_b_mem/inbound")
sender2.add(Belief("fire", ("INC-M1", "authorized")))
time.sleep(2.0)
via_memory = list(received)
mem_port_open = port_open(PORT_A_MEM + 1)
registered_channels = sorted(_IN_MEMORY_CHANNELS)
sender2.stop_cycle(); receiver2.stop_cycle()
ca2.stop(); cb2.stop()
time.sleep(0.5)
registry_after_round_2 = dict(_IN_MEMORY_CHANNELS)

# ------------------------------------------- round 3: what crosses in memory is a copy
print("ROUND 3 — mem://channel_b_copy/inbound, the sender changes its dict afterwards")
LOG3 = os.path.join(tempfile.mkdtemp(prefix="transport_"), "boundary_log.jsonl")
ca3 = ExternalChannel.create("channel_a_copy", transport="memory")
cb3 = ExternalChannel.create("channel_b_copy", transport="memory")
ca3.boundary_log.to_file(LOG3)
cb3.route("/inbound", belief="items", target="holder", transform=lambda p: (p["items"],))
holder = Holder("holder")
Admin().connect_to([holder], [cb3])
Admin().start_agents([holder])
Admin().start_event.set()
time.sleep(0.8)

items = [1, 2]
payload = {"items": items}
copy_reply = ca3.notify("mem://channel_b_copy/inbound", payload, profile="plain",
                        secret="pairwise-secret").result(timeout=5)
time.sleep(0.6)
items.append(999)                         # the sender changes its own object afterwards
held_original = holder.get(Belief("items", ([1, 2],)), ck_src=False) is not None
held_changed = holder.get(Belief("items", ([1, 2, 999],)), ck_src=False) is not None
caller_signed = "signature" in payload

# A value JSON cannot carry: HTTP fails at the sender; memory must fail the same way.
not_json = {"items": [datetime(2026, 10, 8)]}
mem_not_json = ca3.notify("mem://channel_b_copy/inbound", not_json, profile="plain")
mem_not_json_reply = mem_not_json.result(timeout=5) if mem_not_json else None
http_not_json = ca3.notify(f"http://127.0.0.1:{PORT_A_MEM + 2}/inbound", not_json,
                           profile="plain")
if http_not_json:
    http_not_json.result(timeout=15)
time.sleep(0.3)
send_details = [(e.get("url", "")[:4], e.get("outcome"), e.get("detail", ""))
                for e in (json.loads(l) for l in open(LOG3, encoding="utf-8"))
                if e.get("direction") == "send"]
not_json_failures = [u for u, o, d in send_details
                     if o == "failure" and "not JSON serializable" in d]
enqueued_b3 = cb3._queue_metrics["enqueued"]
holder.stop_cycle()
ca3.stop(); cb3.stop()
time.sleep(0.3)

# ------------------------------------------------------------------ report
print()
print("=" * 72)
print(f"  via HTTP   : {via_http}")
print(f"  via memory : {via_memory}")
print(f"  receiver port open in the HTTP round   : {port_b_open}")
print(f"  receiver port open in the memory round : {mem_port_open}")
print(f"  channels reachable in memory during round 2: {registered_channels}")
print(f"  round 3: reply={copy_reply} held [1, 2]={held_original} "
      f"held [1, 2, 999]={held_changed} caller's dict signed={caller_signed}")
print(f"  round 3: not-JSON memory reply={mem_not_json_reply} sends={send_details}")
print("=" * 72)

ok = {
 "1. the belief arrives through the HTTP transport":
     len(via_http) == 1 and via_http[0][0] == "INC-H1",
 "2. the belief arrives through the in-memory transport":
     len(via_memory) == 1 and via_memory[0][0] == "INC-M1",
 "3. the domain key (D1) survives in both":
     via_http[0][1] == via_memory[0][1] == "authorized",
 # The two names are not compared with each other: MASPY numbers instances per process, so
 # the 2nd round creates "sender_2". What matters is that the source arrived named in both
 # transports, instead of "self".
 "4. provenance (D8) survives in both":
     all(s.startswith("sender") and s.endswith("@maspy")
         for s in (via_http[0][2], via_memory[0][2])),
 "5. the HTTP round did open a socket":
     port_b_open is True,
 "6. the in-memory round did NOT open a socket":
     mem_port_open is False,
 "7. the in-memory channel is addressable by name":
     "channel_b_mem" in registered_channels,
 "8. the channels unregister when stopped":
     registry_after_round_2 == {},
 "9. in memory the receiver gets a copy: a later change by the sender does not reach it":
     held_original and not held_changed,
 "10. signing does not write into the caller's dict":
     (copy_reply or {}).get("status") == "accepted" and not caller_signed,
 # Non-vacuity: the HTTP failure is the reference the memory one is compared with.
 "11. a payload JSON cannot carry fails at the sender in both transports, unseen by the agent":
     sorted(not_json_failures) == ["http", "mem:"] and mem_not_json_reply is None
     and enqueued_b3 == 1,
}
for k, v in ok.items():
    print(f"  [{'OK ' if v else 'X  '}] {k}")
print()
print("VERDICT:", "ALL OK" if all(ok.values()) else "FAILURES")
print()
print("The agent's code is the same in both rounds: a self.send('peer', ...).")
print("What changed was the destination address, which is boundary configuration.")
