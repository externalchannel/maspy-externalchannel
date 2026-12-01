# -*- coding: utf-8 -*-
"""A fake traffic light.

Claims to be the real traffic light (system 'control', agent 'traffic_light') without knowing
the secret, and also sends releases with no sender. The fleet must refuse both.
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
