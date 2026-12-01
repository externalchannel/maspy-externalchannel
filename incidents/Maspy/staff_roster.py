# -*- coding: utf-8 -*-
"""
staff_roster.py
===============
Terminal of the utility's STAFF ROSTER department.

It exists separately from the call input because rostering a team is not opening a call.
They used to be in the same window for my convenience, and that suggested the opposite of
what the design says: the qualified electrician's arrival on shift is a fact of the utility,
reported to the work order system, and it does **not** go through the MASPY coordinator —
which does not roster teams, it only asks whether it may intervene.

Note the address: this script talks DIRECTLY to JaCaMo
(``POST /agents/work_order_agent/inbox``), without touching the coordinator's port 9200. It
is the same separation the work order system's `.asl` makes on the other side, where
`+electrician_available` is a plan distinct from `+new_ticket`.

Effect on the organizational model: the `qualified_electrician` role becomes filled, the
Moise group becomes well formed (`formationStatus(ok)`) and only then can tickets be
authorized. Before that they are denied — intervening without a qualified electrician is a
safety impediment, commented in `power_grid.xml`.

Usage: python staff_roster.py
"""

import os
import socket

import requests

WORK_ORDER_AGENT = "work_order_agent"   # Jason agent of the work order system


def _jacamo_ip() -> str:
    """jacamo-rest publishes on the machine's network IP, not on localhost."""
    if os.environ.get("JACAMO_IP"):
        return os.environ["JACAMO_IP"]
    # exp2_nativo (I6): the same address jacamo-rest publishes on (getLocalHost()).
    try:
        return socket.gethostbyname(socket.gethostname())
    except OSError:
        return "127.0.0.1"


def register_electrician() -> None:
    """Tells the work order system that the qualified electrician came on shift."""
    url = f"http://{_jacamo_ip()}:8080/agents/{WORK_ORDER_AGENT}/inbox"
    payload = {"performative": "tell", "sender": "roster@utility",
               "content": "electrician_available"}
    try:
        resp = requests.post(url, json=payload, timeout=5)
        print(f"  Qualified electrician registered | status {resp.status_code}")
        print("  Check the JaCaMo window: 'Well-formed group - tickets can be")
        print("  AUTHORIZED'. Only from then on does the organization authorize.")
    except requests.RequestException as e:
        print(f"  ERROR registering the electrician: {e}")
        print(f"  (destination tried: {url})")


def main() -> None:
    print("=" * 62)
    print("  Staff roster - Urban Power Grid")
    print()
    print("  This terminal talks directly to the work order system")
    print("  (JaCaMo). It does not go through the coordinator: rostering")
    print("  teams is the utility's job, not MASPY's.")
    print()
    print("  Commands: 'electrician' - registers the qualified electrician on shift")
    print("            'quit'        - exits")
    print("=" * 62)
    while True:
        try:
            text = input("\nRoster: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            break
        if text in ("quit", "exit"):
            break
        if not text:
            continue
        if text in ("electrician", "qualified electrician"):
            register_electrician()
        else:
            print("  Unknown command. Use 'electrician' or 'quit'.")


if __name__ == "__main__":
    main()
