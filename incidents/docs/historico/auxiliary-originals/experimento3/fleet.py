# -*- coding: utf-8 -*-
"""
fleet.py -- the MASPY FLEET system: vehicles that need to cross
===============================================================
The scenario's other system. One process, one ExternalChannel, SEVERAL agents -- each
vehicle is an agent of this system. It is what experimento2's P11 does not cover: there,
each process had a single agent; here the boundary has to deliver the traffic light's answer
to the RIGHT agent inside a system with several.

Each vehicle asks for passage stating its axis, waits for the release, crosses and reports
that it is done. It records when it started and when it finished -- those times, measured on
THIS side, are what allow checking the intersection's safety without trusting the traffic
light's own bookkeeping.

Usage: python fleet.py <port> <control_port> <secret> <output_folder> <vehicle:axis,...>
       (normally called by validate.py)
"""
import json
import os
import sys
import threading
import time

from shared_channel import (ExternalChannel, LANGUAGE_KV,
                            enable_printing, values)
from maspy import Admin, Agent, Belief, Goal, Any, achieve, gain, pl, tell

CROSSING_DURATION_S = 1.0


class Vehicle(Agent):
    """Knows no URL, port, format nor protocol: only MASPY's `self.send()`."""

    def __init__(self, name, axis):
        super().__init__(name)
        self.axis = axis
        self.crossing_record = {"axis": axis, "asked": None, "start": None,
                                "end": None, "released_by": None, "releases": 0}
        self._lock = threading.Lock()

    @pl(gain, Belief("depart", (Any,)))
    def depart(self, src, _):
        self.crossing_record["asked"] = time.time()
        self.send("light_request", achieve,
                  Goal("passage_request", (self.my_name, self.axis)), "channel")

    @pl(gain, Belief("passage_granted", (Any, Any)))
    def cross(self, src, data):
        _, origin = data
        with self._lock:
            self.crossing_record["releases"] += 1
            if self.crossing_record["start"] is not None:
                return                    # already crossed: a repeated release is ignored
            self.crossing_record["start"] = time.time()
            self.crossing_record["released_by"] = origin
        time.sleep(CROSSING_DURATION_S)
        self.crossing_record["end"] = time.time()
        self.send("light_completed", tell,
                  Belief("crossing_completed", (self.my_name,)), "channel")


def _kv(p):
    return dict(x.split("=", 1) for x in (p.get("content") or "").split(";") if "=" in x)


def configure(port, control_port, secret, folder, vehicles):
    """The fleet's boundary. URLs and secrets live here, not in the agents."""
    channel = ExternalChannel.create("channel", port=port, system="fleet")
    channel.boundary_log.to_file(os.path.join(folder, "log_fleet.jsonl"))

    for name in vehicles:
        # One route per vehicle: the release reaches the right agent, and only it. And only
        # from the real traffic light, verified -- an anonymous release is refused.
        channel.route(f"/passage/{name}", belief="passage_granted", target=name,
                      transform=lambda p: (_kv(p).get("vehicle", "?"),
                                           _kv(p).get("origin", "?")),
                      verified_only=True)

    base = f"http://127.0.0.1:{control_port}"
    common = dict(profile="fipa", language=LANGUAGE_KV, receiver="traffic_light_1@control",
                  secret=secret)
    channel.destination("light_request", f"{base}/request",
                        performatives={"achieve": "request"},
                        serialize=lambda m: f"vehicle={values(m)[0]};axis={values(m)[1]}",
                        **common)
    channel.destination("light_completed", f"{base}/completed",
                        performatives={"tell": "inform"},
                        serialize=lambda m: f"vehicle={values(m)[0]}", **common)

    # Only the real traffic light -- the one that knows the secret -- grants passage.
    channel.authenticate_sender("traffic_light_1@control", secret)
    return channel


def main():
    port, control_port = int(sys.argv[1]), int(sys.argv[2])
    secret, folder = sys.argv[3], sys.argv[4]
    plans = [x.split(":") for x in sys.argv[5].split(",")]

    enable_printing()
    agents = [Vehicle("vehicle", axis) for _, axis in plans]
    names = [a.my_name for a in agents]       # vehicle_1, vehicle_2, ... (MASPY numbers them)
    channel = configure(port, control_port, secret, folder, names)
    Admin().connect_to(agents, [channel])
    Admin().start_agents(agents)
    Admin().start_event.set()

    time.sleep(3.0)                            # control up before asking
    for a in agents:
        a.add(Belief("depart", (1,)))
        time.sleep(0.15)                       # close arrivals, but not simultaneous

    limit = time.time() + 60
    while time.time() < limit and any(a.crossing_record["end"] is None for a in agents):
        time.sleep(0.5)
    time.sleep(2.0)                            # receives whatever is still on its way

    with open(os.path.join(folder, "res_fleet.json"), "w", encoding="utf-8") as fh:
        json.dump({"vehicles": {a.my_name: a.crossing_record for a in agents},
                   "queue": dict(channel._queue_metrics)}, fh)
    for a in agents:
        a.stop_cycle()
    os._exit(0)


if __name__ == "__main__":
    main()
