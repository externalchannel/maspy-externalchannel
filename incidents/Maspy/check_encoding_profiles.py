# -*- coding: utf-8 -*-
"""Battery for P3 and P5: encoding profiles change without changing the agent.

The same goal, serializer and agent code produce different envelopes depending on the profile
declared in the destination, with the same domain content, and the source and correlation key
are preserved in every profile.
"""
import http.server, socketserver, threading, json, time

from maspy import Admin, Agent, Belief, Goal, Any, pl, gain, achieve
from external_channel import (ExternalChannel, CanonicalMessage, PROFILES,
                              profile_for, LANGUAGE_KV, LANGUAGE_JASON)

# ------------------------------------------------------------------ capture
received = []


class H(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        received.append((self.path, json.loads(self.rfile.read(n) or b"{}")))
        self.send_response(200); self.end_headers(); self.wfile.write(b"{}")

    def log_message(self, *a):
        pass


srv = socketserver.TCPServer(("127.0.0.1", 6100), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()

# -------------------------------------------------------------------- agent
delivered = []


class Coord(Agent):
    @pl(gain, Belief("echo", (Any, Any)))
    def echo(self, src, data):
        delivered.append(("echo", data, src))

    @pl(gain, Belief("text", (Any,)))
    def text(self, src, v):
        delivered.append(("text", v, src))


channel = ExternalChannel.create("verif", port=9340)

# SAME serializer, SAME content: only the profile changes.
serialize = lambda msg: f"incident_id={msg.values[0]};status={msg.values[1]}"

channel.destination("via_fipa", "http://127.0.0.1:6100/fipa",
                    performatives={"achieve": "inform"}, profile="fipa",
                    serialize=serialize, correlation=lambda m: m.values[0],
                    language=LANGUAGE_KV, receiver="peer@spade")
channel.destination("via_jacamo", "http://127.0.0.1:6100/jacamo",
                    performatives={"achieve": "inform"}, profile="jacamo-rest",
                    serialize=serialize, correlation=lambda m: m.values[0],
                    language=LANGUAGE_JASON, receiver="ag@jacamo")

channel.route("/back", belief="echo", target="coord",
              transform=lambda p: (p.get("conversation_id"), p.get("content")))
channel.route("/plain", belief="text", target="coord",
              transform=lambda p: (p.get("text", ""),), source="operator")

ag = Coord("coord")
Admin().connect_to([ag], [channel])
Admin().start_agents([ag])
Admin().start_event.set()
time.sleep(1.2)

# ------------------------------------------------- 1 and 2) outbound, both profiles
ag.send("via_fipa", achieve, Goal("x", ("INC-1", "authorized")), "verif")
ag.send("via_jacamo", achieve, Goal("x", ("INC-1", "authorized")), "verif")
time.sleep(1.5)

# ------------------------------- 3) inbound with a FIPA envelope (provenance)
import requests
r_env = requests.post("http://localhost:9340/back", timeout=5, json={
    "performative": "inform", "sender": "work_order_agent@jacamo",
    "receiver": "coord@maspy", "conversation_id": "INC-1",
    "content": "status=authorized"})

# ------------------------------------- 4) inbound without an envelope (operator P0)
r_plain = requests.post("http://localhost:9340/plain", timeout=5,
                        json={"text": "there is a fallen pole"})
time.sleep(2)
srv.shutdown()

# ------------------------------------------------------------------ report
print("=" * 72)
print("OUTBOUND - the SAME Goal, the SAME serializer, different profiles")
for path, p in received:
    print(f"  {path:9} -> {json.dumps(p, ensure_ascii=False)[:150]}")

fipa   = dict(received).get("/fipa", {})
jacamo = dict(received).get("/jacamo", {})

print()
print("INBOUND - decoded by the profile, delivered to the agent")
for name, values, source in delivered:
    print(f"  {name:6} {values}  source={source}")

print()
print("INBOUND PROFILE SELECTION")
for example, expected in (
        ({"performative": "inform", "sender": "a", "content": "c"}, "fipa"),
        ({"performative": "tell", "content": "c"}, "jacamo-rest"),
        ({"text": "free"}, "plain")):
    print(f"  {str(example)[:52]:54} -> {profile_for(example).name}")

print()
print("=" * 72)
ok = {
 "1. the fipa profile produces a FIPA-ACL based envelope, with the profile's fields":
     fipa.get("performative") == "inform" and fipa.get("receiver") == "peer@spade"
     and fipa.get("conversation_id") == "INC-1",
 "2. the fipa profile declares the content's real language":
     fipa.get("language") == LANGUAGE_KV,
 "3. the jacamo profile produces another format (tell, no envelope)":
     jacamo.get("performative") == "tell" and "receiver" not in jacamo
     and "conversation_id" not in jacamo,
 "4. the domain content is identical in both profiles":
     fipa.get("content") == jacamo.get("content") == "incident_id=INC-1;status=authorized",
 "5. inbound with an envelope preserves provenance (D8)":
     any(s == "work_order_agent@jacamo" for _, _, s in delivered),
 "6. inbound with an envelope preserves the domain key (D1)":
     any(n == "echo" and v[0] == "INC-1" for n, v, _ in delivered),
 "7. inbound without an envelope works through the plain profile":
     any(n == "text" and v == "there is a fallen pole" for n, v, _ in delivered),
 "8. inbound profile selection gets the three cases right":
     profile_for({"performative": "inform", "sender": "a", "content": "c"}).name == "fipa"
     and profile_for({"performative": "tell", "content": "c"}).name == "jacamo-rest"
     and profile_for({"text": "free"}).name == "plain",
 "9. inbound answers 202, not an error":
     (r_env.status_code, r_plain.status_code) == (202, 202),
 "10. the response says which profile translated":
     r_env.json().get("profile") == "fipa" and r_plain.json().get("profile") == "plain",
 "11. every profile is symmetric (encode AND decode)":
     all(type(p).encode is not type(p).__mro__[1].encode
         and type(p).decode is not type(p).__mro__[1].decode
         for p in PROFILES.values()),
}
for k, v in ok.items():
    print(f"  [{'OK ' if v else 'X  '}] {k}")
print()
print("VERDICT:", "ALL OK" if all(ok.values()) else "FAILURES")
ag.stop_cycle()
channel.stop()
