# -*- coding: utf-8 -*-
"""Battery for P10: sender authenticity, beyond the channel token.

A registered sender only produces structures in the agent with a valid HMAC-SHA256 signature;
routes that require verified provenance refuse messages without a verifiable sender.
"""
import json
import os
import tempfile
import time

import requests
from maspy import Admin, Agent

from external_channel import SIGNATURE_FIELD, ExternalChannel, sign_message

PORT = 9460
SECRET = "secret-of-sensor-7"
REGISTERED_SENDER = "sensor_7@field"
ANONYMOUS_SENDER = "any_passer_by"


class Receiver(Agent):
    """No plans: what matters here is the boundary."""


channel = ExternalChannel.create("auth_channel", port=PORT)
# The log goes to a file on purpose: provenance only counts as evidence if it survives in
# the ARTIFACT the dissertation cites, and not just in an in-memory list.
LOG = os.path.join(tempfile.mkdtemp(prefix="auth_"), "boundary_log.jsonl")
channel.boundary_log.to_file(LOG)
channel.route("/state", belief="state_via", target="receiver",
              transform=lambda p: (p.get("content", ""),))
channel.route("/secure", belief="secure_state_via", target="receiver",
              transform=lambda p: (p.get("content", ""),), verified_only=True)
channel.authenticate_sender(REGISTERED_SENDER, SECRET)

agent = Receiver("receiver")
Admin().connect_to([agent], [channel])
Admin().start_agents([agent])
Admin().start_event.set()
time.sleep(1.5)


def send(sender: str, content: str, secret: str = None, path: str = "/state") -> int:
    """Builds the envelope and, if there is a secret, signs it before sending.

    `sender=None` sends no envelope at all: the content alone, as a plain JSON POST."""
    if sender is None:
        payload = {"content": content}
    else:
        payload = {
            "performative": "inform",
            "sender": sender,
            "receiver": "receiver@maspy",
            "content": content,
        }
    if secret is not None:
        payload[SIGNATURE_FIELD] = sign_message(payload, secret)
    r = requests.post(f"http://localhost:{PORT}{path}", json=payload, timeout=5)
    return r.status_code


print("=" * 78)
print("SENDER AUTHENTICITY (opt-in, through a signature in the envelope)")
print("-" * 78)
print(f"  registered sender : {REGISTERED_SENDER}")
print(f"  anonymous sender  : {ANONYMOUS_SENDER} (no secret registered)")
print()

cases = [
    ("registered, correct signature", REGISTERED_SENDER, SECRET, 202),
    ("registered, NO signature", REGISTERED_SENDER, None, 401),
    ("registered, WRONG signature", REGISTERED_SENDER, "wrong-secret", 401),
    ("anonymous, no signature", ANONYMOUS_SENDER, None, 202),
    ("IMPOSTOR posing as the registered one", REGISTERED_SENDER, "impostor-guess", 401),
    ("NO sender at all, open route", None, None, 202),
    ("registered, correct signature, verified-only", REGISTERED_SENDER, SECRET, 202),
    ("NO sender at all, verified-only", None, None, 401),
    ("anonymous, verified-only", ANONYMOUS_SENDER, None, 401),
]
got = {}
for label, sender, secret, expected in cases:
    path = "/secure" if label.endswith("verified-only") else "/state"
    code = send(sender, f"case={label}", secret, path)
    got[label] = code
    mark = "" if code == expected else f"   <<< expected {expected}"
    print(f"  {label:40} HTTP {code}{mark}")
    time.sleep(0.3)

time.sleep(1.0)

# Provenance in the boundary log: it is what makes the distinction readable afterwards.
with open(LOG, encoding="utf-8") as _fh:
    events = [json.loads(l) for l in _fh if l.strip()]
inbound = [e for e in events if e.get("direction") == "inbound"]
verified = [e for e in inbound if e.get("provenance") == "verified"]
self_declared = [e for e in inbound if e.get("provenance") == "self_declared"]
unverified_refusals = [e for e in events if e.get("direction") == "discard"
                       and e.get("reason") == "unverified_sender"]

print()
print(f"  log                : {LOG}")
print(f"  inbound logged     : {len(inbound)}")
print(f"    verified         : {len(verified)}")
print(f"    self-declared    : {len(self_declared)}")

print()
ok = {
 "1. a registered sender with a correct signature is accepted":
     got["registered, correct signature"] == 202,
 "2. a registered sender WITHOUT a signature is refused":
     got["registered, NO signature"] == 401,
 "3. an invalid signature is refused":
     got["registered, WRONG signature"] == 401,
 # The point of opt-in: turning authentication on does not break whoever does not use it.
 "4. a sender without a registered secret is still accepted":
     got["anonymous, no signature"] == 202,
 "5. an impostor CANNOT pose as the registered sender":
     got["IMPOSTOR posing as the registered one"] == 401,
 # The declared limit, pinned on purpose: the guarantee is about the REGISTERED set.
 # Whoever claims to be a sender nobody registered gets in as self-declared -- and the log
 # says so, instead of faking authenticity.
 "6. what is NOT guaranteed stays visible: anonymous gets in as self-declared":
     len(self_declared) >= 1,
 "7. the authenticated crossing is marked as verified":
     len(verified) >= 1,
 "8. verified and self-declared live side by side in the same log":
     len(verified) >= 1 and len(self_declared) >= 1,
 "9. on a verified-only route, the registered sender with a valid signature is accepted":
     got["registered, correct signature, verified-only"] == 202,
 "10. on a verified-only route, a message with NO sender is refused":
     got["NO sender at all, verified-only"] == 401,
 "11. on a verified-only route, an unregistered sender is refused":
     got["anonymous, verified-only"] == 401,
 # Counter-proof: the same anonymous message gets in where the route does not demand it.
 "12. without verified_only, a message with NO sender still gets in":
     got["NO sender at all, open route"] == 202,
 "13. each verified-only refusal is logged as unverified_sender":
     len(unverified_refusals) == 2,
}
for k, v in ok.items():
    print("  [%s] %s" % ("OK " if v else "X  ", k))

print()
print("=" * 78)
print("VERDICT:", "ALL OK" if all(ok.values()) else "FAILURES")
print()
print("The guarantee is about the REGISTERED set of senders. An impostor claiming to be")
print("someone nobody registered still gets in -- and the log marks it as self-declared,")
print("instead of faking an authenticity that does not exist.")

agent.stop_cycle()
