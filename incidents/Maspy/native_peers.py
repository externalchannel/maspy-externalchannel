# -*- coding: utf-8 -*-
"""Stand-ins for JADE and SPADE that speak each platform's own transport.

Used by the offline batteries. FakeJade is provider@jade behind an HTTP-MTP ACC (plain or mutual
TLS); FakeSpade is an XMPP server with team@localhost. Both listen on 127.0.0.1 only.
"""
import asyncio
import base64
import email
import email.policy
import re
import ssl
import threading
import time
import uuid
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from xml.sax.saxutils import escape

import requests

from fipa_mtp_transport import _acl_field, _aid_name


# ---------------------------------------------------------------------------
def jade_acl(perf, sender, sender_url, receiver, receiver_url, content, extra):
    """ACL text in JADE's layout (StringACLCodec), as captured in T3 (peer_run4.txt)."""
    tail = "".join(f" :{k}  {v} " for k, v in extra)
    return (f"({perf}\n"
            f" :sender  ( agent-identifier :name {sender}  :addresses (sequence {sender_url} ))\n"
            f" :receiver  (set ( agent-identifier :name {receiver}  :addresses (sequence {receiver_url} )) )\n"
            f" :content  \"{content}\" \n"
            f"{tail.rstrip()} )")


def jade_body(acl, sender, sender_url, receiver, receiver_url):
    boundary = uuid.uuid4().hex[:31]
    aid = lambda n, u: (f"<agent-identifier><name>{n}</name><addresses><url>{u}</url>"
                        f"</addresses></agent-identifier>")
    env = ('<?xml version="1.0"?>\n<envelope><params index="1">'
           f"<to>{aid(receiver, receiver_url)}</to><from>{aid(sender, sender_url)}</from>"
           "<acl-representation>fipa.acl.rep.string.std</acl-representation>"
           f"<payload-length>{len(acl.encode())}</payload-length>"
           f"<date>{time.strftime('%Y%m%dZ%H%M%S000', time.gmtime())}</date>"
           f"<intended-receiver>{aid(receiver, receiver_url)}</intended-receiver>"
           "</params></envelope>")
    body = (f"This is not part of the MIME multipart encoded message.\r\n--{boundary}\r\n"
            f"Content-Type: application/xml\r\n\r\n{env}\r\n--{boundary}\r\n"
            f"Content-Type: application/text\r\n\r\n{acl}\r\n--{boundary}--\r\n").encode()
    return body, f'multipart/mixed ; boundary="{boundary}"'


class FakeJade:
    """provider@jade behind its own ACC. On a CFP it proposes, on an accept it records."""

    def __init__(self, port, tls=None, cost="450", react=True):
        self.port, self.tls, self.cost, self.react = port, tls, cost, react
        scheme = "https" if tls else "http"
        self.url = f"{scheme}://127.0.0.1:{port}/acc"
        self.received = []          # dicts: content_type, parts, acl, envelope, peer_cn
        self.sent_reply_with = {}   # conversation -> reply-with of our propose
        fake = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self):
                cn = None
                if fake.tls:
                    for rdn in (self.connection.getpeercert() or {}).get("subject", ()):
                        for k, v in rdn:
                            if k == "commonName":
                                cn = v
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                ctype = self.headers.get("Content-Type", "")
                msg = email.message_from_bytes(b"Content-Type: " + ctype.encode() + b"\r\n\r\n"
                                               + body, policy=email.policy.HTTP)
                parts = list(msg.iter_parts()) if msg.is_multipart() else []
                text = lambda p: (p.get_payload(decode=True) or b"").decode("utf-8", "replace")
                rec = {"content_type": ctype, "peer_cn": cn,
                       "part_types": [p.get_content_type() for p in parts],
                       "envelope": text(parts[0]) if parts else "",
                       "acl": text(parts[1]) if len(parts) > 1 else ""}
                fake.received.append(rec)
                # JADE's ACC answers with a small HTML page and status 200.
                page = b"<html><body><h1>200 OK</h1></body></html>\r\n"
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(page)))
                self.end_headers()
                self.wfile.write(page)
                threading.Thread(target=fake._react, args=(rec,), daemon=True).start()

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", port), H)
        if tls:
            ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH, cafile=tls["ca"])
            ctx.load_cert_chain(tls["cert"], tls["key"])
            ctx.verify_mode = ssl.CERT_REQUIRED
            self.server.socket = ctx.wrap_socket(self.server.socket, server_side=True)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def _react(self, rec):
        acl = rec["acl"] or ""
        if not self.react:            # capture only, like the old HTTP capture servers
            return
        if not acl.lstrip().upper().startswith("(CFP"):
            return
        sender = _aid_name(acl, "sender")
        m = re.search(r":sender\s+\(agent-identifier.*?\(sequence\s+([^\s)]+)", acl)
        reply_to = m.group(1)
        conv = _acl_field(acl, "conversation-id")
        reply_with = f"provider@jade{int(time.time() * 1000)}"
        self.sent_reply_with[conv] = reply_with
        extra = [("reply-with", reply_with), ("in-reply-to", _acl_field(acl, "reply-with")),
                 ("language", _acl_field(acl, "language") or "kv"),
                 ("ontology", _acl_field(acl, "ontology") or "power_grid"),
                 ("protocol", "fipa-contract-net"), ("conversation-id", conv)]
        self.post(reply_to, jade_acl("PROPOSE", "provider@jade", self.url, sender, reply_to,
                                     f"{conv};{self.cost}", extra))

    def post(self, url, acl, cert=None, sender="provider@jade", receiver="buyer@maspy"):
        body, ctype = jade_body(acl, sender, self.url, receiver, url)
        kw = {}
        if url.startswith("https"):
            kw = {"verify": self.tls["ca"] if self.tls else False,
                  "cert": cert if cert is not None else (self.tls["cert"], self.tls["key"])}
        r = requests.post(url, data=body, timeout=5, headers={
            "Content-Type": ctype, "Cache-Control": "no-cache", "Mime-Version": "1.0"}, **kw)
        return r.status_code

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


class FakeXmpp:
    """The RFC 6120 subset slixmpp needs, on 127.0.0.1 only. team@localhost lives here."""

    def __init__(self, port, cert, key, accounts, idle_timeout=None):
        # idle_timeout: close a client stream that sends nothing for that many seconds, as
        # pyjabber does (connection_timeout, 60 s in SPADE's embedded server).
        self.idle_timeout = idle_timeout
        self.binds = []             # every full JID bound, in order
        self.bind_times = []        # when each of them was bound
        self.port, self.accounts = port, accounts
        self.ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        self.ctx.load_cert_chain(cert, key)
        self.sessions = {}          # bare jid -> (full jid, writer)
        self.to_team = []           # message elements addressed to team@localhost
        self.tls_failures = 0
        self.loop = asyncio.new_event_loop()
        self.ready = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()
        self.ready.wait(5)

    def _run(self):
        asyncio.set_event_loop(self.loop)
        self.server = self.loop.run_until_complete(
            asyncio.start_server(self._client, "127.0.0.1", self.port))
        self.ready.set()
        self.loop.run_forever()

    async def _client(self, reader, writer):
        stage, user, full = "plain", None, None
        parser = ET.XMLPullParser(events=("start", "end"))
        depth = 0

        def out(s):
            writer.write(s.encode())

        def header():
            out("<?xml version='1.0'?><stream:stream xmlns='jabber:client' "
                "xmlns:stream='http://etherx.jabber.org/streams' from='localhost' "
                f"id='{uuid.uuid4().hex}' version='1.0'>")
            if stage == "plain":
                out("<stream:features><starttls xmlns='urn:ietf:params:xml:ns:xmpp-tls'>"
                    "<required/></starttls></stream:features>")
            elif stage == "tls":
                out("<stream:features><mechanisms xmlns='urn:ietf:params:xml:ns:xmpp-sasl'>"
                    "<mechanism>PLAIN</mechanism></mechanisms></stream:features>")
            else:
                out("<stream:features><bind xmlns='urn:ietf:params:xml:ns:xmpp-bind'/>"
                    "</stream:features>")

        try:
            while True:
                try:
                    data = await asyncio.wait_for(reader.read(65536), self.idle_timeout)
                except asyncio.TimeoutError:
                    writer.close()          # idle stream: closed, like pyjabber
                    return
                if not data:
                    break
                parser.feed(data)
                restart = None
                for ev, el in parser.read_events():
                    if ev == "start":
                        depth += 1
                        if depth == 1:
                            header()
                        continue
                    depth -= 1
                    if depth != 1:
                        if depth == 0:
                            writer.close()
                            return
                        continue
                    tag = el.tag.split("}")[-1]
                    if tag == "starttls":
                        out("<proceed xmlns='urn:ietf:params:xml:ns:xmpp-tls'/>")
                        await writer.drain()
                        try:
                            await writer.start_tls(self.ctx)
                        except Exception:
                            self.tls_failures += 1
                            writer.close()
                            return
                        restart, stage = True, "tls"
                    elif tag == "auth":
                        raw = base64.b64decode(el.text or "")
                        _, u, p = raw.split(b"\x00", 2)
                        if self.accounts.get(u.decode()) == p.decode():
                            user = u.decode()
                            out("<success xmlns='urn:ietf:params:xml:ns:xmpp-sasl'/>")
                            restart, stage = True, "auth"
                        else:
                            out("<failure xmlns='urn:ietf:params:xml:ns:xmpp-sasl'>"
                                "<not-authorized/></failure>")
                    elif tag == "iq":
                        bind = el.find("{urn:ietf:params:xml:ns:xmpp-bind}bind")
                        if bind is not None and el.get("type") == "set":
                            res = bind.find("{urn:ietf:params:xml:ns:xmpp-bind}resource")
                            full = f"{user}@localhost/{(res.text if res is not None else None) or uuid.uuid4().hex[:8]}"
                            self.sessions[f"{user}@localhost"] = (full, writer)
                            self.binds.append(full)
                            self.bind_times.append(time.time())
                            out(f"<iq type='result' id='{el.get('id')}'>"
                                "<bind xmlns='urn:ietf:params:xml:ns:xmpp-bind'>"
                                f"<jid>{full}</jid></bind></iq>")
                        elif el.get("type") in ("get", "set"):
                            out(f"<iq type='result' id='{el.get('id')}' to='{full}'/>")
                    elif tag == "message":
                        if (el.get("to") or "").split("/")[0] == "team@localhost":
                            el.set("from", full)        # the server stamps the identity
                            self.to_team.append(el)
                    if restart:
                        break
                if restart:
                    parser = ET.XMLPullParser(events=("start", "end"))
                    depth = 0
                await writer.drain()
        except Exception:
            pass
        finally:
            for bare, (f, w) in list(self.sessions.items()):
                if w is writer:
                    del self.sessions[bare]

    def from_team(self, to_bare, body, meta, thread=None, to_full=None):
        """A stanza as SPADE writes it: body + spade:x:metadata form, all values as text.

        to_full: address a FULL JID, as SPADE's make_reply() does. Delivered only if a session
        with exactly that full JID is open (pyjabber drops it otherwise); returns whether it
        was delivered."""
        if to_full is not None:
            bare = to_full.split("/")[0]
            if bare not in self.sessions or self.sessions[bare][0] != to_full:
                return False
            to_bare = bare
        full, writer = self.sessions[to_bare]
        fields = "".join(f"<field var='{escape(k)}' type='text-single'><value>{escape(str(v))}"
                         "</value></field>" for k, v in meta.items())
        if thread:
            fields += f"<field var='_thread_node' type='text-single'><value>{escape(thread)}</value></field>"
        stanza = (f"<message from='team@localhost/spade' to='{full}' type='chat' "
                  f"id='{uuid.uuid4().hex[:8]}'><body>{escape(body)}</body>"
                  "<x xmlns='jabber:x:data' type='form'><title>spade:x:metadata</title>"
                  f"{fields}</x></message>")
        self.loop.call_soon_threadsafe(writer.write, stanza.encode())
        return True

    def stop(self):
        self.loop.call_soon_threadsafe(self.server.close)
        self.loop.call_soon_threadsafe(self.loop.stop)


def coordinator_peers(tmp, jade_port, xmpp_port, password):
    """The two native stand-ins the coordinator talks to in the scenario batteries, and the
    environment that points configure_channel() at them. Call BEFORE importing
    incident_coordinator (its constants are read at import).

    HTTP-MTP is plain here: these batteries test the coordinator's deliberation, and mutual
    TLS is P18's subject. Returns (jade, xmpp)."""
    import os
    from xmpp_transport import ensure_local_ca
    folder = os.path.join(tmp, "xmpp_ca")
    ensure_local_ca(folder, "localhost")
    os.environ.update({
        "JADE_MTP_SECURE": "0",
        "JADE_MTP_URL": f"fipa+http://127.0.0.1:{jade_port}/acc",
        "MASPY_ACC_PORT": str(jade_port + 1),
        "XMPP_HOST": "127.0.0.1", "XMPP_PORT": str(xmpp_port),
        "MASPY_XMPP_PASSWORD": password,
    })
    jade = FakeJade(jade_port, react=False)
    xmpp = FakeXmpp(xmpp_port, os.path.join(folder, "localhost_cert.pem"),
                    os.path.join(folder, "localhost_key.pem"), {"maspy": password})
    return jade, xmpp
