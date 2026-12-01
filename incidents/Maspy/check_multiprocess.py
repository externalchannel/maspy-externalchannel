# -*- coding: utf-8 -*-
"""Battery for P11: MASPY systems in separate processes interoperate.

N MASPY systems, each in its own process with its own ExternalChannel, exchange messages with
identity (agent@system) and, when a secret is configured, with verified provenance.
"""
import glob
import json
import os
import subprocess
import sys
import tempfile
import time

N_VEHICLES = 4
N_SENDS = 10
BASE_PORT = 9500
IMPOSTOR_PORT = 9599
HERE = os.path.dirname(os.path.abspath(__file__))


def pair_secret(a: int, b: int) -> str:
    """PAIRWISE secret, symmetric. Whoever knows the secret of (1,2) can only impersonate 1
    towards 2, not towards everyone."""
    x, y = sorted((a, b))
    return f"pair-secret-{x}-{y}"


# ======================================================================
# One vehicle -- runs in a process of its own
# ======================================================================
def run_vehicle(me: int, folder: str, impostor: bool = False) -> None:
    from maspy import Admin, Agent, Belief, Goal, achieve, gain, pl, Any
    from external_channel import ExternalChannel, LANGUAGE_KV

    # The impostor claims to be vehicle 2: same system, same agent.
    identity = 2 if impostor else me
    peers = [i for i in range(1, N_VEHICLES + 1) if i != identity]
    port = IMPOSTOR_PORT if impostor else BASE_PORT + me
    received = []

    class Vehicle(Agent):
        @pl(gain, Belief("broadcast", (Any,)))
        def broadcast(self, src, seq):
            # There is no broadcast to N external destinations in the channel: the agent
            # iterates. Each state tick becomes N-1 sends.
            for peer in peers:
                self.send(f"peer_{peer}", achieve,
                          Goal("state", (identity, seq, "FAKE" if impostor else "real")),
                          "channel")

        @pl(gain, Belief("state", (Any, Any, Any)))
        def note(self, src, data):
            received.append({"from": data[0], "seq": data[1], "mark": data[2],
                             "src": str(src)})

    def serialize(msg):
        v = msg.values
        return f"vehicle={v[0]};seq={v[1]};mark={v[2]}"

    def transform(p):
        kv = dict(x.split("=", 1) for x in (p.get("content") or "").split(";") if "=" in x)
        return (int(kv.get("vehicle", -1)), int(kv.get("seq", -1)), kv.get("mark", "?"))

    # FIX 1: the SYSTEM's identity becomes the sender's suffix.
    channel = ExternalChannel.create("channel", port=port, system=f"vehicle_{identity}")
    channel.boundary_log.to_file(
        os.path.join(folder, f"log_{'imp' if impostor else me}.jsonl"))
    channel.route("/state", belief="state", target="vehicle", transform=transform)

    for peer in peers:
        # The impostor does not know the secrets: it guesses one.
        secret = "impostor-guess" if impostor else pair_secret(identity, peer)
        # FIX 2: outbound signs.
        channel.destination(f"peer_{peer}", f"http://127.0.0.1:{BASE_PORT + peer}/state",
                            performatives={"achieve": "inform"}, profile="fipa",
                            serialize=serialize, language=LANGUAGE_KV,
                            receiver=f"vehicle_1@vehicle_{peer}", secret=secret)
        # P10 inbound: from each peer it only accepts whoever signs with that pair's secret.
        if not impostor:
            channel.authenticate_sender(f"vehicle_1@vehicle_{peer}",
                                        pair_secret(me, peer))

    ag = Vehicle("vehicle")
    Admin().connect_to([ag], [channel])
    Admin().start_agents([ag])
    Admin().start_event.set()

    time.sleep(4.0)                     # everyone up before broadcasting
    for seq in range(N_SENDS):
        ag.add(Belief("broadcast", (seq,)))
        time.sleep(0.2)
    time.sleep(6.0)                     # drains what is still arriving

    with open(os.path.join(folder, f"res_{'imp' if impostor else me}.json"), "w",
              encoding="utf-8") as fh:
        json.dump({"id": me, "impostor": impostor, "received": received,
                   "queue": dict(channel._queue_metrics)}, fh)
    ag.stop_cycle()
    os._exit(0)


# ======================================================================
# Orchestrator
# ======================================================================
def orchestrate() -> None:
    folder = tempfile.mkdtemp(prefix="multiproc_")
    env = dict(os.environ, PYTHONIOENCODING="utf-8")

    print("=" * 78)
    print("INTEROPERABILITY BETWEEN MASPY SYSTEMS IN SEPARATE PROCESSES")
    print("-" * 78)
    print(f"  vehicles  : {N_VEHICLES}, each a MAS in a process of its own")
    print(f"  broadcasts: {N_SENDS} per vehicle, to the other {N_VEHICLES - 1}")
    print("  impostor  : 1 extra process, claiming to be vehicle_2, without the secrets")
    print(f"  artifacts : {folder}")
    print()

    procs = []
    for i in range(1, N_VEHICLES + 1):
        procs.append(subprocess.Popen(
            [sys.executable, __file__, "--vehicle", str(i), folder],
            cwd=HERE, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
    procs.append(subprocess.Popen(
        [sys.executable, __file__, "--impostor", folder],
        cwd=HERE, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
    for p in procs:
        try:
            p.wait(timeout=120)
        except subprocess.TimeoutExpired:
            p.kill()

    legitimate = []
    for i in range(1, N_VEHICLES + 1):
        f = os.path.join(folder, f"res_{i}.json")
        if os.path.isfile(f):
            legitimate.append(json.load(open(f, encoding="utf-8")))

    expected_per_vehicle = (N_VEHICLES - 1) * N_SENDS
    ok_delivery, ok_prov_distinct, ok_prov_correct = True, True, True
    fakes_delivered, rejected, total, inversions = 0, 0, 0, 0
    for d in legitimate:
        real = [r for r in d["received"] if r["mark"] == "real"]
        fakes_delivered += sum(1 for r in d["received"] if r["mark"] == "FAKE")
        total += len(real)
        srcs = {r["src"] for r in real}
        by = {}
        for r in real:
            by.setdefault(r["from"], []).append(r["seq"])
            if r["src"] != f"vehicle_1@vehicle_{r['from']}":
                ok_prov_correct = False
        ok_delivery &= len(real) == expected_per_vehicle
        ok_prov_distinct &= len(srcs) == N_VEHICLES - 1
        # End-to-end order is reported, not judged (see check 8 below).
        inversions += sum(1 for s in by.values() for a, b in zip(s, s[1:]) if b < a)
        rejected += d["queue"]["rejected_saturation"]
        print(f"  vehicle {d['id']} received {len(real):2d}/{expected_per_vehicle}"
              f"  from {sorted(srcs)}")

    # The boundary log is the evidence: the legitimate crossing must be marked as verified,
    # and the impostor's, refused.
    #
    # It is also where the delivery order is read. What the boundary promises (and what the
    # dissertation states) is that the delivery thread takes messages off the queue in ARRIVAL
    # order: each receiver's deliveries must follow its arrivals, crossing by crossing.
    verified, refusals, ok_fifo, logs_read = 0, 0, True, 0
    for f in glob.glob(os.path.join(folder, "log_[0-9]*.jsonl")):
        arrivals, deliveries = [], []
        for line in open(f, encoding="utf-8"):
            e = json.loads(line)
            if e.get("direction") == "inbound":
                arrivals.append(e.get("crossing"))
                if e.get("provenance") == "verified":
                    verified += 1
            if e.get("direction") == "delivery":
                deliveries.append(e.get("crossing"))
            if e.get("direction") == "discard" and e.get("reason") == "invalid_signature":
                refusals += 1
        delivered = set(deliveries)
        ok_fifo &= bool(deliveries) and [c for c in arrivals if c in delivered] == deliveries
        logs_read += 1
    ok_fifo &= logs_read == N_VEHICLES

    expected_total = N_VEHICLES * expected_per_vehicle
    expected_impostor = (N_VEHICLES - 1) * N_SENDS
    print()
    print(f"  delivered          : {total}/{expected_total}")
    print(f"  marked verified    : {verified}/{expected_total}")
    print(f"  impostor refused   : {refusals}/{expected_impostor}"
          f"   delivered from the impostor: {fakes_delivered}")
    # Information, without a verdict. The channel sends each message in its own asynchronous
    # POST, so two sends to the same destination can overlap and arrive in either order.
    print(f"  end-to-end order   : {inversions} inversion(s) between consecutive messages of a"
          f" sender (not judged)")
    print()

    ok = {
     "1. every process finished and left a result":
         len(legitimate) == N_VEHICLES,
     "2. every legitimate message arrived":
         ok_delivery and total == expected_total,
     # Fix 1. Before, all 120 arrived with the SAME provenance.
     "3. each receiver tells its N-1 senders apart":
         ok_prov_distinct,
     "4. provenance matches who actually sent it":
         ok_prov_correct,
     # Fix 2: with no outbound signature, nothing could be verified.
     "5. every legitimate crossing arrives as 'verified'":
         verified == expected_total,
     # The decisive check: spoofing between MASPY systems.
     "6. NO message from the impostor reaches any agent":
         fakes_delivered == 0,
     "7. each impostor attempt is logged as a refusal":
         refusals == expected_impostor,
     # The boundary does not reorder: each receiver delivers in arrival order.
     "8. each receiver delivers in arrival order, without saturating the queue":
         ok_fifo and rejected == 0,
    }
    for k, v in ok.items():
        print("  [%s] %s" % ("OK " if v else "X  ", k))
    print()
    print("=" * 78)
    print("VERDICT:", "ALL OK" if all(ok.values()) else "FAILURES")
    print()
    print("MASPY systems in separate processes talk across the boundary with distinct")
    print("identities and verifiable authenticity -- and an impostor with the right name,")
    print("but without the secret, does not deliver a single message.")


def main() -> None:
    if len(sys.argv) >= 4 and sys.argv[1] == "--vehicle":
        run_vehicle(int(sys.argv[2]), sys.argv[3])
    elif len(sys.argv) >= 3 and sys.argv[1] == "--impostor":
        run_vehicle(0, sys.argv[2], impostor=True)
    else:
        orchestrate()


if __name__ == "__main__":
    main()
