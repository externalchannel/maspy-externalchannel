# -*- coding: utf-8 -*-
"""Battery for P18: the platforms' own transports carry the boundary's messages.

FIPA HTTP-MTP (JADE) and XMPP with spade:x:metadata (SPADE): route selected by metadata,
conversation kept, and transport identity counted only when it was proven. Runs without JADE,
SPADE or any network beyond 127.0.0.1; the peers are stand-ins (native_peers.py).
"""
import asyncio
import base64
import datetime
import email
import email.policy
import json
import os
import re
import socket
import ssl
import sys
import tempfile
import threading
import time
import uuid
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from xml.sax.saxutils import escape

import requests
from maspy import Admin, Agent, Belief, Goal, Any, pl, gain, achieve, tell

from external_channel import ExternalChannel
from fipa_mtp_transport import FipaMtpTransport, _acl_field, _aid_name
from xmpp_transport import XmppTransport, ensure_local_ca
from native_peers import FakeJade, FakeXmpp, jade_acl, jade_body

TMP = tempfile.mkdtemp(prefix="native_transports_")


def _crash(kind, value, tb):
    # An exception in the battery itself is a failure, and must not leave the process held
    # open by the agents' threads.
    import traceback
    traceback.print_exception(kind, value, tb)
    print("VERDICT: FAILURES (the battery raised)")
    sys.stdout.flush()
    os._exit(1)


sys.excepthook = _crash
ok = {}


def check(name, value):
    ok[name] = bool(value)


def wait_for(cond, timeout=8.0, step=0.05):
    end = time.time() + timeout
    while time.time() < end:
        try:
            if cond():
                return True
        except Exception:
            pass
        time.sleep(step)
    return False


def events(path):
    if not os.path.exists(path):
        return []
    return [json.loads(l) for l in open(path, encoding="utf-8") if l.strip()]


def start_agent(agent, channel):
    Admin().connect_to([agent], [channel])
    Admin().start_agents([agent])
    Admin().start_event.set()
    time.sleep(0.6)


# ---------------------------------------------------------------------------
# Certificates of THIS run (temporary folder, never the ones in ~/.maspy)
# ---------------------------------------------------------------------------
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
import ipaddress


def _write(path, data):
    with open(path, "wb") as f:
        f.write(data)
    return path


def make_ca(name):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(minutes=5))
            .not_valid_after(now + datetime.timedelta(days=2))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True,
                                         crl_sign=True, content_commitment=False,
                                         key_encipherment=False, data_encipherment=False,
                                         key_agreement=False, encipher_only=False,
                                         decipher_only=False), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()),
                           critical=False)
            .sign(key, hashes.SHA256()))
    path = _write(os.path.join(TMP, f"{name}_ca.pem"),
                  cert.public_bytes(serialization.Encoding.PEM))
    return {"key": key, "cert": cert, "path": path}


def issue(ca, cn):
    """Leaf certificate for 127.0.0.1/localhost, usable as server AND as client."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)]))
            .issuer_name(ca["cert"].subject).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(minutes=5))
            .not_valid_after(now + datetime.timedelta(days=2))
            .add_extension(x509.SubjectAlternativeName([
                x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
                critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH,
                                                  ExtendedKeyUsageOID.CLIENT_AUTH]),
                           critical=False)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()),
                           critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(
                ca["key"].public_key()), critical=False)
            .sign(ca["key"], hashes.SHA256()))
    tag = f"{ca['cert'].subject.rfc4514_string().split('=')[1]}_{cn}"
    return {
        "cert": _write(os.path.join(TMP, f"{tag}_cert.pem"),
                       cert.public_bytes(serialization.Encoding.PEM)),
        "key": _write(os.path.join(TMP, f"{tag}_key.pem"),
                      key.private_bytes(serialization.Encoding.PEM,
                                        serialization.PrivateFormat.TraditionalOpenSSL,
                                        serialization.NoEncryption())),
        "ca": ca["path"],
    }


# ---------------------------------------------------------------------------
# MASPY side: the agent only uses its native API (send / plans); nothing here knows
# about ACL, envelopes, JIDs or forms.
# ---------------------------------------------------------------------------
got = []


class Peerless(Agent):
    """Remembers its own name and the channel it speaks through -- configuration, not
    protocol."""

    def __init__(self, name, ch):
        super().__init__(name)
        self.tag, self.ch = name, ch


class Buyer(Peerless):
    @pl(gain, Belief("incident", (Any, Any)))
    def ask(self, src, data):
        self.send("jade_provider", achieve, Goal("handle_incident", data), self.ch)

    @pl(gain, Belief("proposal", (Any, Any)))
    def decide(self, src, data):
        got.append((self.tag, "proposal", data, src))
        self.send("jade_award", tell, Belief("proposal_accepted", (data[0], "alpha")),
                  self.ch)

    @pl(gain, Belief("secure_note", (Any, Any)))
    def note(self, src, data):
        got.append((self.tag, "secure_note", data, src))

    @pl(gain, Belief("stray", (Any, Any)))
    def stray(self, src, data):
        got.append((self.tag, "stray", data, src))


class Dispatcher(Peerless):
    @pl(gain, Belief("incident", (Any, Any)))
    def delegate(self, src, data):
        self.send("field_team", achieve, Goal("handle_incident", data), self.ch)

    @pl(gain, Belief("refused", (Any, Any)))
    def refused(self, src, data):
        got.append((self.tag, "refused", data, src))

    @pl(gain, Belief("completed", (Any, Any)))
    def completed(self, src, data):
        got.append((self.tag, "completed", data, src))


def has(agent_name, kind):
    return [g for g in got if g[0] == agent_name and g[1] == kind]


def kv_serialize(msg):
    return f"id={msg.values[0]};detail={msg.values[1]}"


def key_of(msg):
    return msg.values[0]


def split2(p):
    a, _, b = (p.get("content") or "").partition(";")
    return (a, b)


def mtp_channel(name, port, acc_port, jade_url, tls, agent_name, secure):
    ch = ExternalChannel.create(name, port=port, transports=[FipaMtpTransport(
        listen_host="127.0.0.1", listen_port=acc_port,
        params={"protocol": "fipa-contract-net"}, tls=tls)])
    log = os.path.join(TMP, f"{name}.jsonl")
    ch.boundary_log.to_file(log, "detailed")
    ch.route("/start", belief="incident", target=agent_name,
             transform=lambda p: (p["id"], p["kind"]), source="operator")
    for dest, act in (("jade_provider", ("achieve", "cfp")),
                      ("jade_award", ("tell", "accept-proposal"))):
        ch.destination(dest, jade_url, performatives={act[0]: act[1]},
                       receiver="provider@jade", ontology="power_grid", priority=0,
                       serialize=kv_serialize, correlation=key_of)
    ch.route("/jade/proposal", belief="proposal", target=agent_name, transform=split2,
             match={"sender": "provider@jade", "performative": "propose"},
             verified_only=secure)
    ch.route("/jade/secure", belief="secure_note", target=agent_name, transform=split2,
             match={"sender": "provider@jade", "performative": "inform"},
             verified_only=True)
    return ch, log


def start_incident(port, iid, kind="fire"):
    return requests.post(f"http://127.0.0.1:{port}/start", json={"id": iid, "kind": kind},
                         timeout=5).status_code


# ===========================================================================
# PART A -- HTTP-MTP, plain HTTP
# ===========================================================================
print("=" * 78)
print("PART A - FIPA HTTP-MTP (JADE's inter-platform transport), plain HTTP")
print("=" * 78)
jade = FakeJade(9553)
chA, logA = mtp_channel("nt_mtp", 9551, 9552, "fipa+http://127.0.0.1:9553/acc", None,
                        "buyer", secure=False)
buyer = Buyer("buyer", "nt_mtp")
start_agent(buyer, chA)

start_incident(9551, "INC-7")
wait_for(lambda: len(jade.received) >= 2, 10)
cfp = next((r for r in jade.received if r["acl"].lstrip().startswith("(CFP")), None)
acc = next((r for r in jade.received if r["acl"].lstrip().startswith("(ACCEPT-PROPOSAL")), None)

check("A1 the agent's achieve leaves as a FIPA HTTP-MTP POST: multipart, XML envelope "
      "then ACL string, addressed to provider@jade",
      cfp is not None and cfp["content_type"].startswith("multipart/mixed")
      and cfp["part_types"] == ["application/xml", "application/text"]
      and "<intended-receiver><agent-identifier><name>provider@jade</name>" in cfp["envelope"]
      and "fipa.acl.rep.string.std" in cfp["envelope"])
check("A2 the ACL is a CFP with the domain key as conversation-id, the configured protocol, "
      "a reply-with, and the content readable back",
      cfp is not None and _aid_name(cfp["acl"], "receiver") == "provider@jade"
      and _acl_field(cfp["acl"], "conversation-id") == "INC-7"
      and _acl_field(cfp["acl"], "protocol") == "fipa-contract-net"
      and bool(_acl_field(cfp["acl"], "reply-with"))
      and _acl_field(cfp["acl"], "content") == "id=INC-7;detail=fire")
props = has("buyer", "proposal")
inbound = [e for e in events(logA) if e.get("direction") == "inbound"
           and e.get("route") == "/jade/proposal"]
check("A3 a PROPOSE written in JADE's own layout reaches the agent through the route "
      "picked by match= (no path on the wire), with the sender and the key",
      props and props[0][2] == ("INC-7", "450") and "provider@jade" in str(props[0][3])
      and inbound and inbound[0].get("key") == "INC-7"
      and inbound[0].get("provenance") == "self_declared")
check("A4 the accept-proposal answers the proposal: its in-reply-to is the reply-with JADE "
      "put on the PROPOSE (what ContractNetResponder requires)",
      acc is not None and _acl_field(acc["acl"], "in-reply-to") == jade.sent_reply_with.get("INC-7")
      and _acl_field(acc["acl"], "conversation-id") == "INC-7")

# A performative of the subset, from the known sender, that no route matches.
st = jade.post("http://127.0.0.1:9552/acc", jade_acl(
    "REQUEST", "provider@jade", jade.url, "buyer@maspy", "http://127.0.0.1:9552/acc",
    "INC-7;x", [("conversation-id", "INC-7")]))
# A body that is not HTTP-MTP at all.
garbage = requests.post("http://127.0.0.1:9552/acc", data=b"not a multipart body",
                        headers={"Content-Type": "text/plain"}, timeout=5).status_code
time.sleep(0.8)
disc = [e for e in events(logA) if e.get("direction") == "discard"]
check("A5 a message no route matches is discarded and LOGGED (no_fipa_mtp_rule); the agent "
      "gets nothing",
      st == 200 and any(e.get("reason") == "no_fipa_mtp_rule" and "performative=request"
                        in e.get("detail", "") for e in disc) and not has("buyer", "stray"))
check("A6 an unreadable body gets 200 from the ACC (as JADE does: delivery is not "
      "understanding) and a logged discard, never a belief",
      garbage == 200 and sum(1 for e in disc if e.get("reason") == "no_fipa_mtp_rule") >= 2)

# Plain HTTP proves nobody's identity: a verified_only route refuses provider@jade here.
jade.post("http://127.0.0.1:9552/acc", jade_acl(
    "INFORM", "provider@jade", jade.url, "buyer@maspy", "http://127.0.0.1:9552/acc",
    "INC-7;done", [("conversation-id", "INC-7")]))
time.sleep(0.8)
check("A7 without TLS the sender name is only declared: a verified_only route refuses it "
      "(unverified_sender) and the agent gets nothing",
      any(e.get("reason") == "unverified_sender" and "route=/jade/secure" in e.get("detail", "")
          for e in events(logA)) and not has("buyer", "secure_note"))

# A send to an ACC nobody listens on: the failure is recorded, not lost.
chA.destination("jade_down", "fipa+http://127.0.0.1:9559/acc",
                performatives={"tell": "inform"}, receiver="provider@jade",
                serialize=kv_serialize, correlation=key_of)
buyer.send("jade_down", tell, Belief("ping", ("INC-8", "x")), "nt_mtp")
wait_for(lambda: any(e.get("direction") == "send" and "9559" in e.get("url", "")
                     for e in events(logA)), 15)
check("A8 a send to an unreachable ACC is recorded as a failure in the boundary log",
      any(e.get("direction") == "send" and "9559" in e.get("url", "")
          and e.get("outcome") == "failure" for e in events(logA)))

_body, _ctype = jade_body(jade_acl("INFORM", "provider@jade", jade.url, "buyer@maspy",
                                   "http://127.0.0.1:9552/acc", "INC-7;ka", []),
                          "provider@jade", jade.url, "buyer@maspy", "http://127.0.0.1:9552/acc")
_raw = socket.create_connection(("127.0.0.1", 9552), timeout=5)
_raw.sendall((f"POST /acc HTTP/1.1\r\nHost: 127.0.0.1:9552\r\nContent-Type: {_ctype}\r\n"
              f"Content-Length: {len(_body)}\r\nConnection: keep-alive\r\n\r\n").encode() + _body)
_answer, _closed = b"", False
_end = time.time() + 3
while time.time() < _end:
    try:
        _chunk = _raw.recv(4096)
    except socket.timeout:
        break
    if not _chunk:
        _closed = True
        break
    _answer += _chunk
_raw.close()
check("A9 the channel's ACC answers 'Connection: close' and closes the connection, even when the "
      "peer asked to keep it alive",
      _answer.startswith(b"HTTP/1.1 200") and b"connection: close" in _answer.lower() and _closed)


# The answer comes before any body is read.
def raw_acc(port, headers, body=b""):
    s = socket.create_connection(("127.0.0.1", port), timeout=5)
    s.sendall(("POST /acc HTTP/1.1\r\nHost: 127.0.0.1\r\n" + headers + "\r\n").encode() + body)
    answer = b""
    try:
        while True:
            chunk = s.recv(4096)
            if not chunk:
                break
            answer += chunk
    except socket.timeout:
        pass
    s.close()
    return answer


_big = raw_acc(9552, "Content-Type: text/plain\r\nContent-Length: %d\r\n" % (2 * 1024 ** 2))
time.sleep(0.3)
check("A10 a body over the channel's limit (1 MiB) is refused with 413 before it is read, and "
      "the refusal is LOGGED (body_too_large)",
      _big.startswith(b"HTTP/1.1 413") and any(
          e.get("reason") == "body_too_large" and "fipa-mtp" in e.get("detail", "")
          for e in events(logA)))
_bad = raw_acc(9552, "Content-Type: text/plain\r\nContent-Length: abc\r\n")
_none = raw_acc(9552, "Content-Type: text/plain\r\n")
time.sleep(0.3)
check("A11 a malformed or missing Content-Length is refused with 400 and LOGGED "
      "(fipa_mtp_bad_length)",
      _bad.startswith(b"HTTP/1.1 400") and _none.startswith(b"HTTP/1.1 400") and sum(
          e.get("reason") == "fipa_mtp_bad_length" for e in events(logA)) >= 2)

# ===========================================================================
# PART B -- HTTP-MTP with mutual TLS (S2, S3)
# ===========================================================================
print("=" * 78)
print("PART B - FIPA HTTP-MTP with mutual TLS")
print("=" * 78)
ca = make_ca("runca")
other_ca = make_ca("otherca")
maspy_c, jade_c = issue(ca, "maspy"), issue(ca, "jade")
intruder_c, foreign_c = issue(ca, "intruder"), issue(other_ca, "jade")

jadeS = FakeJade(9563, tls=jade_c, cost="380")
chB, logB = mtp_channel("nt_mtps", 9561, 9562, "fipa+https://127.0.0.1:9563/acc", maspy_c,
                        "buyer_tls", secure=True)
chB.trust_transport_identity("jade", ["provider@jade"])
buyer_tls = Buyer("buyer_tls", "nt_mtps")
start_agent(buyer_tls, chB)

start_incident(9561, "INC-21")
wait_for(lambda: len(jadeS.received) >= 2, 10)
cfpS = next((r for r in jadeS.received if r["acl"].lstrip().startswith("(CFP")), None)
accS = next((r for r in jadeS.received if r["acl"].lstrip().startswith("(ACCEPT-PROPOSAL")), None)
check("B1 over mutual TLS the CFP reaches the JADE ACC, which sees the channel's client "
      "certificate (CN maspy)",
      cfpS is not None and cfpS["peer_cn"] == "maspy")
inS = [e for e in events(logB) if e.get("direction") == "inbound"
       and e.get("route") == "/jade/proposal"]
check("B2 the proposal from the certificate the channel trusts for provider@jade is "
      "transport_authenticated, passes the verified_only route, and is answered",
      has("buyer_tls", "proposal") and inS and inS[0].get("provenance") == "transport_authenticated"
      and accS is not None
      and _acl_field(accS["acl"], "in-reply-to") == jadeS.sent_reply_with.get("INC-21"))

secure_acl = jade_acl("INFORM", "provider@jade", jadeS.url, "buyer_tls@maspy",
                      "https://127.0.0.1:9562/acc", "INC-21;done",
                      [("conversation-id", "INC-21")])


def refused(cert):
    try:
        jadeS.post("https://127.0.0.1:9562/acc", secure_acl, cert=cert)
        return False
    except requests.exceptions.RequestException:
        return True


no_cert = refused(())                                     # requests: () -> no client cert
wrong_ca = refused((foreign_c["cert"], foreign_c["key"]))
time.sleep(0.5)
check("B3 the channel's ACC refuses a client without a certificate and one from another CA "
      "(handshake fails; nothing reaches the agent)",
      no_cert and wrong_ca and not has("buyer_tls", "secure_note"))

status_intr = jadeS.post("https://127.0.0.1:9562/acc", secure_acl,
                         cert=(intruder_c["cert"], intruder_c["key"]))
time.sleep(0.8)
check("B4 a valid certificate whose name is not trusted for provider@jade (CN intruder) "
      "claiming to be provider@jade is only self_declared: refused by the verified_only route",
      status_intr == 200 and not has("buyer_tls", "secure_note")
      and any(e.get("reason") == "unverified_sender" and "route=/jade/secure" in e.get("detail", "")
              for e in events(logB)))

jadeS.post("https://127.0.0.1:9562/acc", secure_acl)      # the trusted certificate
wait_for(lambda: has("buyer_tls", "secure_note"), 5)
check("B5 the same message with the trusted certificate (CN jade) passes the verified_only "
      "route", bool(has("buyer_tls", "secure_note")))

_silent = socket.create_connection(("127.0.0.1", 9562))
time.sleep(0.3)
_t0 = time.time()
try:
    _st6 = jadeS.post("https://127.0.0.1:9562/acc", secure_acl)
except requests.exceptions.RequestException:
    _st6 = None
_dt6 = time.time() - _t0
_silent.close()
check("B6 while a client holds a TCP connection without starting TLS, a trusted peer is still "
      "answered at once", _st6 == 200 and _dt6 < 3)


# ===========================================================================
# PART C -- XMPP (SPADE's messaging), server verified (S2, S4)
# ===========================================================================
print("=" * 78)
print("PART C - XMPP with the spade:x:metadata form (SPADE's messaging)")
print("=" * 78)
ca_dir, ca_dir2 = os.path.join(TMP, "xmpp_ca"), os.path.join(TMP, "xmpp_ca_other")
ensure_local_ca(ca_dir, "localhost")
ensure_local_ca(ca_dir2, "localhost")
PW = uuid.uuid4().hex
server = FakeXmpp(9564, os.path.join(ca_dir, "localhost_cert.pem"),
                  os.path.join(ca_dir, "localhost_key.pem"),
                  {"maspy": PW, "maspy_nv": PW})


def xmpp_channel(name, port, agent_name, jid, verify, server_port=9564, keepalive_s=30.0,
                 session_timeout_s=5):
    t = XmppTransport(jid=jid, password=PW, host="127.0.0.1", port=server_port,
                      verify_tls=verify,
                      ca_file=os.path.join(ca_dir, "ca_cert.pem") if verify else None,
                      start_timeout_s=10, session_timeout_s=session_timeout_s,
                      keepalive_s=keepalive_s)
    ch = ExternalChannel.create(name, port=port, transports=[t])
    log = os.path.join(TMP, f"{name}.jsonl")
    ch.boundary_log.to_file(log, "detailed")
    ch.route("/start", belief="incident", target=agent_name,
             transform=lambda p: (p["id"], p["kind"]), source="operator")
    ch.destination("field_team", "xmpp://team@localhost", performatives={"achieve": "request"},
                   receiver="team@spade", ontology="power_grid", priority=0,
                   serialize=kv_serialize, correlation=key_of)
    ch.route("/spade/refusal", belief="refused", target=agent_name, transform=split2,
             match={"sender": "team@localhost", "performative": "refuse"})
    ch.route("/spade/completed", belief="completed", target=agent_name, transform=split2,
             match={"sender": "team@localhost", "performative": "inform",
                    "ontology": "power_grid"}, verified_only=True)
    return ch, log, t


# C0: a transport whose session never opened does not swallow a send.
lonely_ch = ExternalChannel.create("nt_lonely", port=9579)
lonely_log = os.path.join(TMP, "nt_lonely.jsonl")
lonely_ch.boundary_log.to_file(lonely_log, "detailed")
lonely = XmppTransport(jid="maspy@localhost", password=PW, host="127.0.0.1", port=9564)
lonely.send(lonely_ch, "xmpp://team@localhost", {"performative": "request", "content": "x"})
check("C0 a send while the XMPP session is not open is recorded as a failure, not lost",
      any(e.get("direction") == "send" and e.get("outcome") == "failure"
          and "not open" in e.get("detail", "") for e in events(lonely_log)))

chC, logC, tC = xmpp_channel("nt_xmpp", 9571, "dispatcher", "maspy@localhost", verify=True)
dispatcher = Dispatcher("dispatcher", "nt_xmpp")
start_agent(dispatcher, chC)
check("C1 the session opens (STARTTLS required, server certificate VERIFIED against the "
      "run's CA, SASL, binding)", tC.ready.is_set() and "maspy@localhost" in server.sessions)

requests.post("http://127.0.0.1:9571/start", json={"id": "INC-9", "kind": "flood"}, timeout=5)
wait_for(lambda: server.to_team, 8)
st_el = server.to_team[0] if server.to_team else None


def form_of(el):
    out = {}
    for x in el.findall("{jabber:x:data}x"):
        if (x.findtext("{jabber:x:data}title") or "") != "spade:x:metadata":
            continue
        for f in x.findall("{jabber:x:data}field"):
            out[f.get("var")] = f.findtext("{jabber:x:data}value")
    return out


form = form_of(st_el) if st_el is not None else {}
check("C2 the agent's achieve leaves as an XMPP message to team@localhost: content in the "
      "body, metadata in the spade:x:metadata form, key in _thread_node, nothing of the "
      "envelope duplicated in the form",
      st_el is not None and st_el.findtext("{jabber:client}body") == "id=INC-9;detail=flood"
      and form.get("performative") == "request" and form.get("ontology") == "power_grid"
      and form.get("priority") == "0" and form.get("_thread_node") == "INC-9"
      and not ({"sender", "receiver", "content", "conversation_id"} & set(form))
      and (st_el.get("from") or "").startswith("maspy@localhost/"))

server.from_team("maspy@localhost", "INC-9;busy",
                 {"performative": "refuse", "ontology": "power_grid", "priority": "0",
                  "language": form.get("language") or "kv"}, thread="INC-9")
wait_for(lambda: has("dispatcher", "refused"), 6)
inC = [e for e in events(logC) if e.get("direction") == "inbound"
       and e.get("route") == "/spade/refusal"]
check("C3 a refuse written as SPADE writes it (priority as text) reaches the agent through "
      "the route picked by match=, with the key from _thread_node",
      has("dispatcher", "refused") and has("dispatcher", "refused")[0][2] == ("INC-9", "busy")
      and inC and inC[0].get("key") == "INC-9")

server.from_team("maspy@localhost", "INC-9;done",
                 {"performative": "inform", "ontology": "power_grid", "priority": "0",
                  "language": form.get("language") or "kv"}, thread="INC-9")
wait_for(lambda: has("dispatcher", "completed"), 6)
inD = [e for e in events(logC) if e.get("direction") == "inbound"
       and e.get("route") == "/spade/completed"]
check("C4 with the server verified, the JID the server authenticated is "
      "transport_authenticated and passes a verified_only route",
      has("dispatcher", "completed") and inD
      and inD[0].get("provenance") == "transport_authenticated")

server.from_team("maspy@localhost", "?", {"performative": "inform", "ontology": "weather"})
time.sleep(1.0)
check("C5 metadata no route matches is discarded and LOGGED (no_xmpp_rule)",
      any(e.get("direction") == "discard" and e.get("reason") == "no_xmpp_rule"
          for e in events(logC)))

# C6: the server certificate is not the one the channel trusts.
server2 = FakeXmpp(9565, os.path.join(ca_dir2, "localhost_cert.pem"),
                   os.path.join(ca_dir2, "localhost_key.pem"), {"maspy": PW})
chX = ExternalChannel.create("nt_xmpp_wrong", port=9573, transports=[XmppTransport(
    jid="maspy@localhost", password=PW, host="127.0.0.1", port=9565, verify_tls=True,
    ca_file=os.path.join(ca_dir, "ca_cert.pem"), start_timeout_s=4, session_timeout_s=5)])
wrong_transport = chX._extra_transports[0]
check("C6 a server whose certificate is not from the trusted CA gets no session: the "
      "password is never sent", not wrong_transport.ready.is_set()
      and "maspy@localhost" not in server2.sessions)

# C7: an unverified server (the embedded-server setting) proves nobody's identity.
chN, logN, tN = xmpp_channel("nt_xmpp_nv", 9572, "dispatcher_nv", "maspy_nv@localhost",
                             verify=False)
dispatcher_nv = Dispatcher("dispatcher_nv", "nt_xmpp_nv")
start_agent(dispatcher_nv, chN)
if tN.ready.is_set():
    server.from_team("maspy_nv@localhost", "INC-10;done",
                     {"performative": "inform", "ontology": "power_grid", "priority": "0"},
                     thread="INC-10")
time.sleep(1.2)
check("C7 with verify_tls=False (as against SPADE's embedded server) the JID is only "
      "self_declared: the verified_only route refuses it",
      tN.ready.is_set() and not has("dispatcher_nv", "completed")
      and any(e.get("reason") == "unverified_sender" for e in events(logN)))

# Here the stand-in closes idle streams after 3 s.
server3 = FakeXmpp(9566, os.path.join(ca_dir, "localhost_cert.pem"),
                   os.path.join(ca_dir, "localhost_key.pem"),
                   {"maspy_ka": PW, "maspy_nk": PW}, idle_timeout=3)
chK, logK, tK = xmpp_channel("nt_xmpp_ka", 9574, "dispatcher_ka", "maspy_ka@localhost",
                             verify=True, server_port=9566, keepalive_s=1)
dispatcher_ka = Dispatcher("dispatcher_ka", "nt_xmpp_ka")
start_agent(dispatcher_ka, chK)
time.sleep(8)                                   # well past the server's idle limit
binds_ka = [b for b in server3.binds if b.startswith("maspy_ka@")]
delivered_ka = bool(binds_ka) and server3.from_team(
    None, "INC-11;busy", {"performative": "refuse", "ontology": "power_grid", "priority": "0"},
    thread="INC-11", to_full=binds_ka[0])
wait_for(lambda: has("dispatcher_ka", "refused"), 5)
check("C9 the keepalive keeps the session open past the server's idle limit (one binding "
      "in 8 s against a 3 s limit), so a reply to the request's full JID arrives",
      tK.ready.is_set() and len(binds_ka) == 1 and delivered_ka
      and has("dispatcher_ka", "refused"))

# session_timeout_s=4.8: the watchdog of the first connection fires at 4.8 s -- after the drop
# (3 s, the server's idle limit), before the reconnection (at 5 s) has opened -- and the second
# connection it scheduled (1 s later) would land on the already reopened session.
chNK, logNK, tNK = xmpp_channel("nt_xmpp_nk", 9575, "dispatcher_nk", "maspy_nk@localhost",
                                verify=True, server_port=9566, keepalive_s=600,
                                session_timeout_s=4.8)
dispatcher_nk = Dispatcher("dispatcher_nk", "nt_xmpp_nk")
start_agent(dispatcher_nk, chNK)
first_nk = next((b for b in server3.binds if b.startswith("maspy_nk@")), None)
wait_for(lambda: len([b for b in server3.binds if b.startswith("maspy_nk@")]) >= 2
         and tNK.ready.is_set(), 15)
time.sleep(2.5)     # long enough for a duplicate connection to show up, before the next drop
binds_nk = [b for b in server3.binds if b.startswith("maspy_nk@")]
times_nk = [t for b, t in zip(server3.binds, server3.bind_times) if b.startswith("maspy_nk@")]
gaps_nk = [b - a for a, b in zip(times_nk, times_nk[1:])]
delivered_nk = bool(first_nk) and server3.from_team(
    None, "INC-12;busy", {"performative": "refuse", "ontology": "power_grid", "priority": "0"},
    thread="INC-12", to_full=first_nk)
wait_for(lambda: has("dispatcher_nk", "refused"), 5)
check("C10 when the session does drop and reopen, it reopens once per drop with the same "
      "resource, so a reply to the full JID of a request sent before the drop still arrives",
      len(binds_nk) >= 2 and len(set(binds_nk)) == 1 and delivered_nk
      and has("dispatcher_nk", "refused")
      # one new session per drop: never two opened together (a stale session watchdog used
      # to start a second connection during the reconnection)
      and min(gaps_nk) >= 1.5)

for c in (chC, chN, chX, chK, chNK):
    c.stop()
time.sleep(1.5)
left = [t.name for t in threading.enumerate() if t.name == "xmpp-transport" and t.is_alive()]
check("C8 stopping the channels leaves no XMPP transport thread running", not left)

# ===========================================================================
print()
print("=" * 78)
print("  RESULT")
print("=" * 78)
for k, v in ok.items():
    print("  [%s] %s" % ("OK " if v else "X  ", k))
print()
print("=" * 78)
print("VERDICT:", "ALL OK" if all(ok.values()) else "FAILURES")
print()
print("The platforms' own transports carry the boundary's messages, tested without the "
      "platforms.")
sys.stdout.flush()
for a in (buyer, buyer_tls, dispatcher, dispatcher_nv, dispatcher_ka, dispatcher_nk):
    try:
        a.stop_cycle()
    except Exception:
        pass
for c in (chA, chB, lonely_ch):
    try:
        c.stop()
    except Exception:
        pass
for s in (jade, jadeS):
    s.stop()
server.stop()
server2.stop()
server3.stop()
os._exit(0 if all(ok.values()) else 1)
