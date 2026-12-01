# -*- coding: utf-8 -*-
"""The MASPY control system: a traffic light at an intersection.

Runs in its own process, with its own ExternalChannel, and talks to the fleet system only across
the boundary. Vehicles ask for passage stating their axis (NS or EW); the traffic light lets
through whoever is on the green axis and holds the others.
"""
import json
import os
import sys
import threading
import time

from shared_channel import (ExternalChannel, LANGUAGE_KV,
                            enable_printing, values)
from maspy import Admin, Agent, Belief, Goal, Any, gain, pl, tell

OTHER = {"NS": "EW", "EW": "NS"}


class TrafficLight(Agent):
    """Knows no URL, port, format nor protocol: only MASPY's `self.send()`."""

    def __init__(self, name):
        super().__init__(name)
        self.phase = "NS"
        self.crossing = set()
        self.queue = {"NS": [], "EW": []}
        self.diary = []
        self._lock = threading.Lock()

    def _release(self, vehicle):
        self.crossing.add(vehicle)
        self.diary.append({"t": time.time(), "event": "released", "vehicle": vehicle,
                           "phase": self.phase})
        self.send(vehicle, tell, Belief("passage_granted", (vehicle, "traffic_light")),
                  "channel")

    @pl(gain, Belief("passage_request", (Any, Any)))
    def receive_request(self, src, data):
        vehicle, axis = data
        with self._lock:
            self.diary.append({"t": time.time(), "event": "asked", "vehicle": vehicle,
                               "axis": axis, "from": str(src)})
            # Empty intersection and nobody waiting: the traffic light switches at no cost.
            if not self.crossing and axis != self.phase and not self.queue[self.phase]:
                self.phase = axis
                self.diary.append({"t": time.time(), "event": "phase", "phase": axis})
            # Releases if the axis is the green one AND the other axis has nobody waiting --
            # if it does, holds this request to force the switch (fairness).
            if axis == self.phase and not self.queue[OTHER[axis]]:
                self._release(vehicle)
            else:
                self.queue[axis].append(vehicle)

    @pl(gain, Belief("crossing_completed", (Any,)))
    def receive_completion(self, src, vehicle):
        with self._lock:
            self.crossing.discard(vehicle)
            self.diary.append({"t": time.time(), "event": "completed",
                               "vehicle": vehicle, "from": str(src)})
            if self.crossing:
                return
            # Empty intersection: switches to the waiting axis, if any.
            turn = OTHER[self.phase] if self.queue[OTHER[self.phase]] else self.phase
            if self.queue[turn]:
                if turn != self.phase:
                    self.phase = turn
                    self.diary.append({"t": time.time(), "event": "phase", "phase": turn})
                waiting, self.queue[turn] = self.queue[turn], []
                for v in waiting:
                    self._release(v)


def _kv(p):
    return dict(x.split("=", 1) for x in (p.get("content") or "").split(";") if "=" in x)


def configure(port, fleet_port, secret, folder, vehicles):
    """The control's boundary. It is HERE -- and not in the agent -- that URLs and secrets live."""
    channel = ExternalChannel.create("channel", port=port, system="control")
    channel.boundary_log.to_file(os.path.join(folder, "log_control.jsonl"))

    # verified_only: only the fleet, signing, may ask or report. Without it, a POST that
    # declares no sender would get in as self-declared and reach the same plans.
    channel.route("/request", belief="passage_request", target="traffic_light",
                  transform=lambda p: (_kv(p).get("vehicle", "?"), _kv(p).get("axis", "?")),
                  verified_only=True)
    channel.route("/completed", belief="crossing_completed", target="traffic_light",
                  transform=lambda p: (_kv(p).get("vehicle", "?"),), verified_only=True)

    for v in vehicles:
        # One destination per vehicle: the traffic light answers whoever asked, by name.
        channel.destination(v, f"http://127.0.0.1:{fleet_port}/passage/{v}",
                            performatives={"tell": "inform"}, profile="fipa",
                            serialize=lambda m: f"vehicle={values(m)[0]};origin={values(m)[1]}",
                            language=LANGUAGE_KV, receiver=f"{v}@fleet", secret=secret)
        # Only accepts requests from who the fleet really is -- and signs.
        channel.authenticate_sender(f"{v}@fleet", secret)
    return channel


def main():
    port, fleet_port = int(sys.argv[1]), int(sys.argv[2])
    secret, folder, vehicles = sys.argv[3], sys.argv[4], sys.argv[5].split(",")

    enable_printing()
    channel = configure(port, fleet_port, secret, folder, vehicles)
    light = TrafficLight("traffic_light")
    Admin().connect_to([light], [channel])
    Admin().start_agents([light])
    Admin().start_event.set()

    # Runs until the orchestrator ends it; writes the diary every second, so that an abrupt
    # shutdown does not take the evidence with it.
    output = os.path.join(folder, "res_control.json")
    while True:
        time.sleep(1.0)
        with light._lock:
            state = {"diary": list(light.diary), "phase": light.phase,
                     "queue": {k: list(v) for k, v in light.queue.items()},
                     "crossing": sorted(light.crossing)}
        with open(output, "w", encoding="utf-8") as fh:
            json.dump(state, fh)


if __name__ == "__main__":
    main()
