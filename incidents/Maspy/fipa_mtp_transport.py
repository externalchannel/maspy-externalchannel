"""FIPA HTTP-MTP transport for the ExternalChannel (exp2_nativo, 10/11/2026).

Lets the boundary talk to a JADE agent through JADE's OWN inter-platform transport -- the
HTTP Message Transport Protocol of the FIPA specifications -- instead of through an HTTP
bridge written inside the JADE application (JadeBridge.java). What was measured in
interoperabilidade_nativa/t3_jade_http_mtp is what this module relies on:

  - SC00084: POST multipart/mixed to /acc, first part the envelope, second part the ACL;
  - SC00085: the envelope in XML;
  - SC00070: the ACL message in its string representation;
  - JADE's createReply() answers to the address the sender announced in :sender, so no
    registration in the JADE platform (AMS/DF) is needed;
  - JADE answers HTTP 200 even to an ACL it cannot parse (T3, finding 3): a 200 here means
    "the remote ACC took it", not "the agent understood it".

Layering. As with the XMPP transport, only the WIRE changes: the encoding profile is still
``fipa``. Outbound, the dict the FIPA profile produced becomes an ACL string plus an
envelope; inbound, the ACL becomes the same dict shape and goes to
``ExternalChannel._receive``. Routes are picked by RULES over the performative (HTTP-MTP
posts everything to /acc), declared in the boundary configuration.

Conversation correlation (the one piece of state). A FIPA reply carries :in-reply-to equal
to the :reply-with of the message it answers, and JADE's ContractNetResponder only accepts
an accept-proposal that does so. The MASPY agent does not know reply-with values -- it
speaks domain terms. So the transport remembers, per (conversation, peer), the last
reply-with it RECEIVED and puts it in :in-reply-to of the next message it SENDS in that
conversation. That is correlation, the same nature as the domain key the channel already
mirrors (D1); it is not an implementation of any interaction protocol. Which interaction
protocol the messages belong to (`:protocol`) is configuration (``params``).

Address: ``fipa+http://host:port/acc`` or, with mutual TLS, ``fipa+https://host:port/acc``
-- the receiver AID name comes from the payload's ``receiver`` field.

Mutual TLS (security gap S3). ``tls={"cert", "key", "ca"}`` turns both directions into
HTTPS: the ACC requires a client certificate issued by ``ca`` and the sends present
``cert`` and verify the peer against ``ca`` (chain and host name). JADE does its part with
its OFFICIAL HTTP-MTP parameters only -- https:// in -mtp, jade_mtp_http_https_keyStoreFile,
needClientAuth "yes", FriendListAuthentication (security/setup_mtp_tls.py). The common name
of the verified peer certificate is the transport-level identity of the sender.
"""
import concurrent.futures
import ssl
import email
import email.policy
import http.client
import re
import sys
import threading
import time
import uuid
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlsplit

from external_channel import MAX_BODY_BYTES, Transport

SCHEME = "fipa+http://"
SCHEME_TLS = "fipa+https://"
# FIPA dict field -> ACL parameter (SC00070). Fields not listed do not go on the wire.
_ACL_PARAMS = [("language", "language"), ("ontology", "ontology"),
               ("conversation_id", "conversation-id"), ("in_reply_to", "in-reply-to"),
               ("reply_by", "reply-by")]
_WORD = re.compile(r"^[^\s()\"#0-9:-][^\s()\"]*$")


def _expr(value: str) -> str:
    """An ACL word when it can be one, otherwise a quoted string (SC00070)."""
    value = str(value)
    if _WORD.match(value):
        return value
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _fipa_date(iso: str) -> Optional[str]:
    """ISO 8601 -> the FIPA date token, in local time (JADE reads it as local)."""
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        if dt.tzinfo is not None:
            dt = dt.astimezone().replace(tzinfo=None)
        return dt.strftime("%Y%m%dT%H%M%S") + f"{dt.microsecond // 1000:03d}"
    except (TypeError, ValueError):
        return None


def _acl_field(acl: str, name: str) -> Optional[str]:
    m = re.search(r":" + re.escape(name) + r"\s+(\"(?:[^\"\\]|\\.)*\"|[^\s()]+)", acl)
    if not m:
        return None
    v = m.group(1)
    if v.startswith('"'):
        return re.sub(r'\\(.)', r'\1', v[1:-1])
    return v


def _aid_name(acl: str, role: str) -> Optional[str]:
    m = re.search(r":" + role + r"\s+(?:\(\s*set\s+)?\(\s*agent-identifier\s+:name\s+([^\s()]+)", acl)
    return m.group(1) if m else None


class FipaMtpTransport(Transport):
    name = "fipa-mtp"
    asynchronous = True

    def __init__(self, listen_host: str = "127.0.0.1", listen_port: int = 9201,
                 rules: Optional[List[Tuple[Dict[str, str], str]]] = None,
                 params: Optional[Dict[str, str]] = None, timeout_s: float = 10.0,
                 tls: Optional[Dict[str, str]] = None):
        self.listen_host, self.listen_port = listen_host, listen_port
        self.tls = dict(tls) if tls else None
        scheme = "https" if self.tls else "http"
        self.my_url = f"{scheme}://{listen_host}:{listen_port}/acc"
        self._server_ctx = self._client_ctx = None
        if self.tls:
            # Server side of the ACC: a client certificate from `ca` is REQUIRED.
            self._server_ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH, cafile=self.tls["ca"])
            self._server_ctx.load_cert_chain(self.tls["cert"], self.tls["key"])
            self._server_ctx.verify_mode = ssl.CERT_REQUIRED
            # Client side: present our certificate, verify the peer (chain + host name).
            self._client_ctx = ssl.create_default_context(ssl.Purpose.SERVER_AUTH, cafile=self.tls["ca"])
            self._client_ctx.load_cert_chain(self.tls["cert"], self.tls["key"])
        self.rules = list(rules or [])
        self.params = dict(params or {})
        self.timeout_s = timeout_s
        self._channel = None
        self._server: Optional[ThreadingHTTPServer] = None
        self._pool = concurrent.futures.ThreadPoolExecutor(max_workers=4,
                                                           thread_name_prefix="fipa-mtp")
        self._last_reply_with: Dict[Tuple[str, str], str] = {}
        self._lock = threading.Lock()

    # -- Transport interface -------------------------------------------------
    def handles(self, address: str) -> bool:
        return address.startswith(SCHEME_TLS) if self.tls else address.startswith(SCHEME)

    def start(self, channel) -> None:
        self._channel = channel
        transport = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            # A peer that stops sending (headers, body) is dropped after this, instead of
            # holding its thread for ever.
            timeout = transport.timeout_s

            def setup(self):
                # The TLS handshake runs HERE, in this connection's own thread and under the
                # timeout. Done at accept (the default), it ran in the one thread that
                # accepts every connection: a client that opened TCP and never spoke TLS
                # left the ACC answering nobody (DevSecOps review S2, 2026-11-12).
                if transport.tls:
                    self.request.settimeout(transport.timeout_s)
                    self.request.do_handshake()
                super().setup()

            def _refuse(self, status: int, reason: str, detail: str) -> None:
                transport._channel.print(f"[fipa-mtp] refused ({reason}): {detail}")
                transport._channel.boundary_log.discard("inbound", reason, detail)
                self.send_response(status)
                self.send_header("Content-Length", "0")
                self.send_header("Connection", "close")
                self.close_connection = True
                self.end_headers()

            def do_POST(self):
                identity = None
                if transport.tls:
                    cert = self.connection.getpeercert() or {}
                    for rdn in cert.get("subject", ()):
                        for key, value in rdn:
                            if key == "commonName":
                                identity = value
                # The same body limit as the channel's HTTP entry (DevSecOps review S1,
                # 2026-11-12): the length is checked before anything is read, and a
                # missing, malformed or negative one is refused, not trusted.
                try:
                    length = int(self.headers.get("Content-Length", ""))
                except ValueError:
                    length = -1
                if length < 0:
                    return self._refuse(400, "fipa_mtp_bad_length",
                                        f"Content-Length={self.headers.get('Content-Length')!r}")
                if length > MAX_BODY_BYTES:
                    return self._refuse(413, "body_too_large",
                                        f"transport=fipa-mtp length={length} "
                                        f"limit={MAX_BODY_BYTES}")
                body = self.rfile.read(length)
                # Answer the ACC first: HTTP-MTP only needs to know the platform took it.
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", "0")
                # One message per connection, closed by us. With the connection left open,
                # JADE's HTTP-MTP kept it in its keep-alive pool and, when it closed it later
                # over TLS, logged "WARNING: Exception while closing KA connection" (about two
                # per series run). Saying close makes JADE drop it at once (author's decision
                # (c), 2026-11-11).
                self.send_header("Connection", "close")
                self.close_connection = True
                self.end_headers()
                transport._inbound(self.headers.get("Content-Type", ""), body, identity)

            def log_message(self, *a):
                pass

        class Server(ThreadingHTTPServer):
            daemon_threads = True

            def handle_error(self, request, client_address):
                # A connection that fails its handshake, times out or closes early is the
                # peer's doing: one line, not a traceback on stderr.
                exc = sys.exc_info()[1]
                transport._channel.print(f"[fipa-mtp] connection from {client_address[0]} "
                                         f"dropped before a complete request "
                                         f"({type(exc).__name__})")

        self._server = Server((self.listen_host, self.listen_port), Handler)
        if self._server_ctx is not None:
            # do_handshake_on_connect=False: the handshake is done by Handler.setup, in the
            # connection's thread (S2).
            self._server.socket = self._server_ctx.wrap_socket(
                self._server.socket, server_side=True, do_handshake_on_connect=False)
        threading.Thread(target=self._server.serve_forever, name="fipa-mtp-acc",
                         daemon=True).start()
        channel.print(f"[fipa-mtp] ACC listening at {self.my_url}")

    def stop(self, channel) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()
        self._pool.shutdown(wait=False, cancel_futures=True)

    def send(self, channel, address: str, payload: dict, method: str = "POST",
             crossing: Optional[str] = None):
        return self._pool.submit(self._post, channel, address, payload, crossing)

    # -- outbound ------------------------------------------------------------
    def _acl(self, perf: str, payload: dict, receiver: str, receiver_url: str,
             reply_with: str) -> str:
        sender = payload.get("sender", "maspy")
        parts = [f"({perf.upper()}",
                 f" :sender (agent-identifier :name {sender} :addresses (sequence {self.my_url}))",
                 f" :receiver (set (agent-identifier :name {receiver} :addresses (sequence {receiver_url})))",
                 f" :content {_expr(payload.get('content', ''))}",
                 f" :reply-with {_expr(reply_with)}"]
        data = dict(payload)
        if not data.get("in_reply_to") and data.get("conversation_id"):
            with self._lock:
                remembered = self._last_reply_with.get((data["conversation_id"], receiver))
            if remembered:
                data["in_reply_to"] = remembered
        for field, param in _ACL_PARAMS:
            value = data.get(field)
            if not value:
                continue
            if field == "reply_by":
                value = _fipa_date(value)        # a DateTime token: never quoted
                if value:
                    parts.append(f" :{param} {value}")
                continue
            parts.append(f" :{param} {_expr(value)}")
        for param, value in self.params.items():
            parts.append(f" :{param} {_expr(value)}")
        return "\n".join(parts) + ")"

    def _envelope(self, sender: str, receiver: str, receiver_url: str, length: int) -> str:
        aid = lambda n, u: (f"<agent-identifier><name>{n}</name><addresses><url>{u}</url>"
                            f"</addresses></agent-identifier>")
        date = time.strftime("%Y%m%dT%H%M%S000", time.localtime())
        return ('<?xml version="1.0"?>\n<envelope><params index="1">'
                f"<to>{aid(receiver, receiver_url)}</to><from>{aid(sender, self.my_url)}</from>"
                "<acl-representation>fipa.acl.rep.string.std</acl-representation>"
                f"<payload-length>{length}</payload-length><date>{date}</date>"
                f"<intended-receiver>{aid(receiver, receiver_url)}</intended-receiver>"
                "</params></envelope>")

    def _post(self, channel, address, payload, crossing):
        tls = address.startswith(SCHEME_TLS)
        url = ("https://" + address[len(SCHEME_TLS):]) if tls else ("http://" + address[len(SCHEME):])
        receiver = payload.get("receiver") or ""
        perf = str(payload.get("performative", "inform"))
        try:
            acl = self._acl(perf, payload, receiver, url, f"maspy-{uuid.uuid4().hex[:12]}")
            acl_b = acl.encode("utf-8")
            env_b = self._envelope(payload.get("sender", "maspy"), receiver, url,
                                   len(acl_b)).encode("utf-8")
            boundary = uuid.uuid4().hex
            body = (b"This is not part of the MIME multipart encoded message.\r\n"
                    b"--" + boundary.encode() + b"\r\nContent-Type: application/xml\r\n\r\n" +
                    env_b + b"\r\n--" + boundary.encode() +
                    b"\r\nContent-Type: application/text\r\n\r\n" + acl_b +
                    b"\r\n--" + boundary.encode() + b"--\r\n")
            parts = urlsplit(url)
            if tls:
                conn = http.client.HTTPSConnection(parts.hostname, parts.port or 443,
                                                   timeout=self.timeout_s, context=self._client_ctx)
            else:
                conn = http.client.HTTPConnection(parts.hostname, parts.port or 80,
                                                  timeout=self.timeout_s)
            conn.request("POST", parts.path or "/acc", body=body, headers={
                "Cache-Control": "no-cache", "Mime-Version": "1.0",
                "Content-Type": f'multipart/mixed ; boundary="{boundary}"',
                "Connection": "close"})
            resp = conn.getresponse()
            resp.read()
            conn.close()
            outcome = f"status {resp.status} (remote ACC accepted; not proof the agent understood)" \
                if resp.status == 200 else f"status {resp.status}"
            channel.boundary_log.send_result(address, outcome if resp.status == 200 else "failure",
                                             "" if resp.status == 200 else outcome, crossing)
            return {"status": resp.status}
        except Exception as exc:
            channel.print(f"[fipa-mtp] send to {address} failed: {exc}")
            channel.boundary_log.send_result(address, "failure", str(exc), crossing)
            return None

    # -- inbound -------------------------------------------------------------
    def _inbound(self, content_type: str, body: bytes, identity: Optional[str] = None):
        try:
            msg = email.message_from_bytes(
                b"Content-Type: " + content_type.encode() + b"\r\n\r\n" + body,
                policy=email.policy.HTTP)
            parts = list(msg.iter_parts()) if msg.is_multipart() else []
            acl = parts[1].get_content() if len(parts) > 1 else ""
            if isinstance(acl, bytes):
                acl = acl.decode("utf-8", "replace")
        except Exception as exc:
            self._channel.print(f"[fipa-mtp] unreadable HTTP-MTP body: {exc}")
            self._channel.boundary_log.discard("inbound", "fipa_mtp_unreadable", str(exc))
            return
        perf_m = re.match(r"\s*\(\s*([A-Za-z-]+)", acl or "")
        perf = perf_m.group(1).lower() if perf_m else ""
        payload = {"performative": perf,
                   "sender": _aid_name(acl, "sender") or "",
                   "receiver": _aid_name(acl, "receiver") or "",
                   "content": _acl_field(acl, "content") or ""}
        for field, param in _ACL_PARAMS:
            if field == "reply_by":
                continue
            value = _acl_field(acl, param)
            if value:
                payload[field] = value
        reply_with = _acl_field(acl, "reply-with")
        if reply_with and payload.get("conversation_id"):
            with self._lock:
                self._last_reply_with[(payload["conversation_id"], payload["sender"])] = reply_with
        path = self._route_for({k: v for k, v in payload.items() if k != "content"})
        if path is None:
            self._channel.print(f"[fipa-mtp] no rule for performative {perf!r} from "
                                f"{payload['sender']}")
            self._channel.boundary_log.discard("inbound", "no_fipa_mtp_rule",
                                               f"sender={payload['sender']} performative={perf}")
            return
        # S2: the common name of the VERIFIED client certificate (None without TLS)
        self._channel._receive(path, payload, transport_identity=identity)

    def _route_for(self, meta: dict) -> Optional[str]:
        # Own rules first (kept for compatibility); otherwise the routes declared with
        # match= in the channel decide (architecture gap A1).
        for match, path in self.rules:
            if all(meta.get(k) == v for k, v in match.items()):
                return path
        route_for = getattr(self._channel, "route_for", None)
        return route_for(meta) if route_for else None
