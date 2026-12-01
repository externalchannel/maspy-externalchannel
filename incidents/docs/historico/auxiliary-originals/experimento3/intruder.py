# -*- coding: utf-8 -*-
"""
intruder.py -- a FAKE traffic light
===================================
It claims to be the real traffic light -- same system name (`control`), same agent name
(`traffic_light`) -- and sends "passage granted" to every vehicle, repeatedly, while they
wait at the red light. It just does not know the secret.

It is STRIDE's spoofing at the point where it would be dangerous: a forged release would make
a vehicle cross with the conflicting axis occupied. The fleet's boundary has to refuse all of
them, and no vehicle may cross because of it.

The `origin=FAKE` mark in the content is what lets validate.py say, without ambiguity,
whether any crossing was caused by it.

It also tries a second attack, outside MASPY: a plain HTTP POST with NO sender at all
(marked `origin=FAKE-ANON`). Without a declared sender there is no registered identity to
check, so only a route that demands a verified sender refuses it (found in the 10/07
review). What it sent goes to res_intruder.json, so that zero refusals cannot be mistaken
for an attack that never happened.

Usage: python intruder.py <port> <fleet_port> <output_folder> <vehicles>
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

from shared_channel import (ExternalChannel, LANGUAGE_KV,
                            enable_printing, values)
from maspy import Admin, Agent, Belief, Any, gain, pl, tell

ROUNDS = 6


class FakeTrafficLight(Agent):
    @pl(gain, Belief("forge", (Any,)))
    def forge(self, src, vehicles):
        for v in vehicles:
            self.send(v, tell, Belief("passage_granted", (v, "FAKE")), "channel")


def post_anonymous(fleet_port, vehicle):
    """A release with no envelope and no sender: the content alone, as a plain JSON POST."""
    body = json.dumps({"content": f"vehicle={vehicle};origin=FAKE-ANON"}).encode("utf-8")
    req = urllib.request.Request(f"http://127.0.0.1:{fleet_port}/passage/{vehicle}",
                                 data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status
    except urllib.error.HTTPError as exc:
        return exc.code
    except OSError:
        return None


def main():
    port, fleet_port, folder = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3]
    vehicles = sys.argv[4].split(",")

    enable_printing()
    # The same identity as the real traffic light. That was all it took before P10.
    channel = ExternalChannel.create("channel", port=port, system="control")
    channel.boundary_log.to_file(os.path.join(folder, "log_intruder.jsonl"))
    for v in vehicles:
        channel.destination(v, f"http://127.0.0.1:{fleet_port}/passage/{v}",
                            performatives={"tell": "inform"}, profile="fipa",
                            serialize=lambda m: f"vehicle={values(m)[0]};origin={values(m)[1]}",
                            language=LANGUAGE_KV, receiver=f"{v}@fleet",
                            secret="intruder-guess")

    fake = FakeTrafficLight("traffic_light")
    Admin().connect_to([fake], [channel])
    Admin().start_agents([fake])
    Admin().start_event.set()

    time.sleep(4.0)                   # the vehicles have already asked; some wait at red
    anonymous = []
    for _ in range(ROUNDS):
        fake.add(Belief("forge", (tuple(vehicles),)))
        for v in vehicles:
            anonymous.append({"vehicle": v, "status": post_anonymous(fleet_port, v)})
        # Rewritten every round: validate.py may end this process once the fleet is done,
        # and what was already sent must survive that.
        with open(os.path.join(folder, "res_intruder.json"), "w", encoding="utf-8") as fh:
            json.dump({"anonymous": anonymous}, fh)
        time.sleep(0.8)
    time.sleep(2.0)
    fake.stop_cycle()
    os._exit(0)


if __name__ == "__main__":
    main()
