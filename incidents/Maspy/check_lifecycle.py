# -*- coding: utf-8 -*-
"""Battery for P17: starting and stopping the channel are explicit.

A start that fails says so, a stop leaves nothing of the channel running, and the name of a
stopped channel can be used by a new one.
"""
import json
import os
import socket
import sys
import tempfile
import threading
import time

import requests                                   # noqa: E402
from maspy import Admin, Agent, Belief            # noqa: E402

import external_channel as ec                     # noqa: E402
from external_channel import ExternalChannel      # noqa: E402

PORT_BUSY = 9540
PORT_A = 9541
PORT_B = 9542
LOG = os.path.join(tempfile.mkdtemp(prefix="lifecycle_"), "boundary_log.jsonl")


class Receiver(Agent):
    """No plans: what matters here is the boundary, not the reasoning."""


def channel_threads(name):
    return sorted(t.name for t in threading.enumerate()
                  if t.name.startswith(f"ExternalChannel-{name}-") and t.is_alive())


def listening(port):
    s = socket.socket()
    s.settimeout(0.5)
    try:
        s.connect(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def post(port, content):
    try:
        return requests.post(f"http://127.0.0.1:{port}/in", json={"content": content},
                             timeout=5).status_code
    except requests.RequestException:
        return None


def with_receiver(channel, name):
    channel.route("/in", belief="msg", target=name, transform=lambda p: (p.get("content"),))
    agent = Receiver(name)
    Admin().connect_to([agent], [channel])
    Admin().start_agents([agent])
    Admin().start_event.set()
    time.sleep(0.8)
    return agent


def has(agent, content):
    return agent.get(Belief("msg", (content,)), ck_src=False) is not None


# ------------------------------------------------ 1-3) a start that fails
blocker = socket.socket()
blocker.bind(("0.0.0.0", PORT_BUSY))
blocker.listen()
try:
    ExternalChannel.create("life", port=PORT_BUSY)
    raised = None
except Exception as exc:
    raised = exc
time.sleep(0.5)
failed_threads = channel_threads("life")

retry = ExternalChannel.create("life", port=PORT_A)       # same name, a free port
keeper = with_receiver(retry, "keeper")
retry_status = post(PORT_A, "retry")
time.sleep(0.5)
retry_delivered = has(keeper, "retry")

# ------------------------------------------------ 4) create() on a live channel's name
same = ExternalChannel.create("life", port=PORT_B)
leaked = {d: getattr(ExternalChannel, d).get("life") for d in
          ("_pending_ports", "_pending_api_keys", "_pending_transports", "_pending_systems")
          if "life" in getattr(ExternalChannel, d)}

# ------------------------------------------------ 5-7) stop, twice
retry.boundary_log.to_file(LOG, "detailed")
live_threads = channel_threads("life")
retry.stop()
second_stop = None
try:
    retry.stop()
except Exception as exc:
    second_stop = exc
time.sleep(0.3)
port_released = not listening(PORT_A)
stopped_threads = channel_threads("life")
loop_closed = retry._loop.is_closed()
stop_events = [json.loads(l) for l in open(LOG, encoding="utf-8")
               if '"event": "stop"' in l]

# ------------------------------------------------ 8) the name gives a NEW channel
fresh = ExternalChannel.create("life", port=PORT_A)        # same name, same port
fresh_is_new = fresh is not retry
keeper2 = with_receiver(fresh, "keeper")
fresh_status = post(PORT_A, "fresh")
time.sleep(0.5)
fresh_delivered = has(keeper2, "fresh")

# ------------------------------------------------ 9) the same in memory
mem = ExternalChannel.create("life_mem", transport="memory")
mem_keeper = with_receiver(mem, "mem_keeper")
sender = ExternalChannel.create("life_sender", transport="memory")


def mem_send(content):
    future = sender.notify("mem://life_mem/in", {"content": content}, profile="plain")
    return (future.result(timeout=5) or {}).get("status") if future else None


mem_before = mem_send("one")
mem.stop()
mem_registered_after_stop = "life_mem" in ec._IN_MEMORY_CHANNELS
mem_after_stop = mem_send("two")
mem2 = ExternalChannel.create("life_mem", transport="memory")
mem_keeper2 = with_receiver(mem2, "mem_keeper")
mem_new = mem_send("three")
time.sleep(0.5)
mem_new_delivered = has(mem_keeper2, "three")

print("=" * 78)
print("STARTING AND STOPPING THE CHANNEL (P17)")
print("-" * 78)
print(f"  busy port   : raised={raised!r}")
print(f"                threads left={failed_threads} retry: status={retry_status} "
      f"delivered={retry_delivered}")
print(f"  live name   : same object={same is retry} leaked parameters={leaked}")
print(f"  stop        : threads before={live_threads} after={stopped_threads} "
      f"loop closed={loop_closed} port released={port_released}")
print(f"                second stop raised={second_stop!r} stop records={len(stop_events)}")
print(f"  stopped name: new object={fresh_is_new} status={fresh_status} "
      f"delivered={fresh_delivered}")
print(f"  memory      : before={mem_before} registered after stop={mem_registered_after_stop} "
      f"after stop={mem_after_stop} new={mem_new} delivered={mem_new_delivered}")
print()

ok = {
 "1. a busy port makes create() raise, naming the port":
     raised is not None and str(PORT_BUSY) in str(raised),
 "2. a failed start leaves no thread of the channel behind":
     raised is not None and failed_threads == [],
 "3. after a failed start the name is free: create() on a free port works":
     retry_status == 202 and retry_delivered,
 "4. create() with a live channel's name hands it back and stores nothing":
     same is retry and leaked == {},
 # Non-vacuity of 5-6: the channel did have its two threads and a listening port.
 "5. stop() releases the port":
     len(live_threads) == 2 and port_released,
 "6. stop() ends the channel's threads and closes its loop":
     stopped_threads == [] and loop_closed,
 "7. stop() a second time does nothing: no exception, one stop record":
     second_stop is None and len(stop_events) == 1,
 "8. create() with a stopped channel's name builds a new channel, on the same port":
     fresh_is_new and fresh_status == 202 and fresh_delivered,
 "9. in memory: a stopped channel is no longer addressable, a new one under its name is":
     mem_before == "accepted" and not mem_registered_after_stop and mem_after_stop is None
     and mem_new == "accepted" and mem_new_delivered,
}
for k, v in ok.items():
    print("  [%s] %s" % ("OK " if v else "X  ", k))

print()
print("=" * 78)
print("VERDICT:", "ALL OK" if all(ok.values()) else "FAILURES")
print()
print("A channel that could not start says so, and one that stopped leaves nothing running.")
sys.stdout.flush()
for a in (keeper, keeper2, mem_keeper, mem_keeper2):
    a.stop_cycle()
for c in (fresh, mem2, sender):
    c.stop()
blocker.close()
os._exit(0 if all(ok.values()) else 1)
