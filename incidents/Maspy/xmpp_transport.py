"""XMPP transport for the ExternalChannel (exp2_nativo, 10/11/2026).

Lets the boundary talk to SPADE through SPADE's OWN mechanism -- XMPP, with the message
metadata in an XEP-0004 form titled ``spade:x:metadata`` -- instead of through an HTTP
endpoint written inside the SPADE application. What was measured in
interoperabilidade_nativa/t1_spade_xmpp is what this module relies on:

  - SPADE reads the metadata ONLY from the form, and the conversation ONLY from the form
    field ``_thread_node`` (it ignores XMPP's standard <thread>);
  - SPADE's ``make_reply()`` keeps the conversation and the metadata, so a reply comes back
    with the domain key the boundary sent (D1) and ends its wait (D3).

Layering. The transport only changes the WIRE: the encoding profile is still ``fipa``.
Outbound, the dict the FIPA profile produced becomes a stanza (``content`` -> body,
``conversation_id`` -> ``_thread_node``, every other field except sender/receiver -> a form
field). Inbound, the stanza becomes the same dict shape again and is handed to
``ExternalChannel._receive`` -- profile recognition, routes, provenance and the boundary log
are untouched.

Routes. XMPP has no path. Which route an inbound message takes is decided here by RULES
over the metadata -- the same idea as SPADE's own ``Template`` -- declared in the
boundary configuration, never in an agent:

    XmppTransport(..., rules=[({"performative": "refuse"}, "/spade/refusal"), ...])

Identity. The sender is the BARE JID the XMPP server authenticated (SASL). That is a
transport-level guarantee the HTTP path did not have; the channel's own provenance level
(HMAC) is not claimed for it -- the boundary log keeps saying ``self_declared``.

Known limits (recorded, not hidden):
  - XMPP gives no delivery receipt: a send is logged as handed to the server.
  - The session-opening problem seen in T1 (slixmpp 1.12 / Python 3.13 / Windows: without
    event handlers the session sometimes never opens) has no known cause. The lifecycle
    handlers below are there for observability; they are also what made it reliable in T1.
  - The EMBEDDED SPADE server (spade.run(embedded_xmpp_server=True)) cannot be
    authenticated: the pyjabber package ships its CA private key and its server key
    (pyjabber/network/certs), so anyone with pyjabber installed holds them. Verifying
    against that CA proves nothing, and ``verify_tls=False`` is the honest setting there.
    The secure setting (security gap S4) is pyjabber run on its own with
    ``--cert_path`` pointing at a CA of this machine (``ensure_local_ca()``), and this
    transport with ``ca_file`` = that CA: chain AND host name are checked.
"""
import asyncio
import json
import ssl
import sys
import threading
import xml.etree.ElementTree as ET
from concurrent import futures
from typing import Dict, List, Optional, Tuple

from slixmpp import ClientXMPP

from external_channel import Transport

NS_X = "{jabber:x:data}"
TITLE = "spade:x:metadata"
THREAD_FIELD = "_thread_node"
# FIPA dict fields that are NOT carried as metadata: they map to the stanza itself
# (body, to, from) or to the SPADE thread field.
_NOT_METADATA = {"sender", "receiver", "content", "conversation_id"}
# XEP-0004 text fields carry only text. The one non-text field of the FIPA dict is
# `priority` (an integer, validated strictly by the profile); SPADE's make_reply() echoes it
# back, so it must be restored inbound (live_spade run3: refusal and completion refused with
# "'priority' must be an integer").
_TYPED_FIELDS = {"priority": int}


def local_secret(name: str, env: Optional[str] = None) -> str:
    """A credential that is never written in source code (security gap S7).

    The environment variable ``env`` wins when set. Otherwise a random secret is generated
    ONCE and kept in ``~/.maspy/secrets/<name>`` -- outside any repository -- so that the
    same account keeps working across runs and nobody has to invent and write a password to
    connect a channel to an XMPP server.
    """
    import os, secrets
    if env and os.environ.get(env):
        return os.environ[env]
    folder = os.path.join(os.path.expanduser("~"), ".maspy", "secrets")
    path = os.path.join(folder, name)
    if os.path.exists(path):
        return open(path, encoding="utf-8").read().strip()
    os.makedirs(folder, exist_ok=True)
    value = secrets.token_urlsafe(24)
    with open(path, "w", encoding="utf-8") as f:
        f.write(value)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return value


def ensure_local_ca(folder: Optional[str] = None, server_host: str = "localhost") -> str:
    """A certificate authority of THIS machine for the XMPP server (security gap S4).

    Created once in ``~/.maspy/xmpp_ca`` (outside any repository): ``ca_key.pem`` /
    ``ca_cert.pem``, and the server's ``<host>_key.pem`` / ``<host>_cert.pem`` issued by it.
    Give the folder to pyjabber (``--cert_path``): it uses the server certificate it finds
    there. Give ``ca_cert.pem`` to the transport (``ca_file``) and to the SPADE process
    (``SSL_CERT_FILE``) so both verify the server.

    The server certificate is issued HERE, not left to pyjabber: Python 3.13 verifies in
    X.509 strict mode by default, and the certificate pyjabber generates has no Authority
    Key Identifier -- strict verification refuses it ("Missing Authority Key Identifier").
    Returns the folder.
    """
    import datetime, os
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    def write_key(path, key):
        with open(path, "wb") as f:
            f.write(key.private_bytes(serialization.Encoding.PEM,
                                      serialization.PrivateFormat.TraditionalOpenSSL,
                                      serialization.NoEncryption()))
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass

    folder = folder or os.path.join(os.path.expanduser("~"), ".maspy", "xmpp_ca")
    os.makedirs(folder, exist_ok=True)
    ca_key_p, ca_cert_p = os.path.join(folder, "ca_key.pem"), os.path.join(folder, "ca_cert.pem")
    srv_key_p = os.path.join(folder, f"{server_host}_key.pem")
    srv_cert_p = os.path.join(folder, f"{server_host}_cert.pem")
    now = datetime.datetime.now(datetime.timezone.utc)

    if not (os.path.exists(ca_key_p) and os.path.exists(ca_cert_p)):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "MASPY local XMPP CA"),
                          x509.NameAttribute(NameOID.ORGANIZATION_NAME, "ExternalChannel")])
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
                .public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now - datetime.timedelta(minutes=5))
                .not_valid_after(now + datetime.timedelta(days=3650))
                .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
                .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True,
                                             crl_sign=True, content_commitment=False,
                                             key_encipherment=False, data_encipherment=False,
                                             key_agreement=False, encipher_only=False,
                                             decipher_only=False), critical=True)
                .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()),
                               critical=False)
                .sign(key, hashes.SHA256()))
        write_key(ca_key_p, key)
        with open(ca_cert_p, "wb") as f:
            f.write(cert.public_bytes(serialization.Encoding.PEM))
        for stale in (srv_key_p, srv_cert_p):          # issued by an older CA
            if os.path.exists(stale):
                os.remove(stale)

    ca_key = serialization.load_pem_private_key(open(ca_key_p, "rb").read(), password=None)
    ca_cert = x509.load_pem_x509_certificate(open(ca_cert_p, "rb").read())
    reissue = not (os.path.exists(srv_key_p) and os.path.exists(srv_cert_p))
    if not reissue:
        current = x509.load_pem_x509_certificate(open(srv_cert_p, "rb").read())
        try:
            current.extensions.get_extension_for_class(x509.AuthorityKeyIdentifier)
            reissue = current.issuer != ca_cert.subject
        except x509.ExtensionNotFound:
            reissue = True                            # e.g. the one pyjabber generated
    if reissue:
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cert = (x509.CertificateBuilder()
                .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, server_host)]))
                .issuer_name(ca_cert.subject).public_key(key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(now - datetime.timedelta(minutes=5))
                .not_valid_after(now + datetime.timedelta(days=825))
                .add_extension(x509.SubjectAlternativeName([x509.DNSName(server_host)]), critical=False)
                .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
                .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
                               critical=False)
                .sign(ca_key, hashes.SHA256()))
        write_key(srv_key_p, key)
        with open(srv_cert_p, "wb") as f:
            f.write(cert.public_bytes(serialization.Encoding.PEM))
    return folder


class _Client(ClientXMPP):
    def __init__(self, transport: "XmppTransport"):
        super().__init__(transport.jid, transport.password)
        self.t = transport
        # Keep the stream alive within the server's idle limit. SPADE's embedded server
        # (pyjabber, connection_timeout=60, not configurable through spade.run) closes a client
        # stream that sends nothing for 60 s; slixmpp's whitespace keepalive defaults to 300 s.
        # Without this the session dropped and reopened all through series pilot-1, and the
        # replies SPADE addressed to the old session were lost.
        self.whitespace_keepalive = True
        self.whitespace_keepalive_interval = transport.keepalive_s
        # 5222 is the STARTTLS port (RFC 6120); direct TLS belongs on 5223. Trying direct
        # TLS first against a STARTTLS server can hang the handshake with no timeout --
        # which is what kept the session from opening in live_spade run2.
        self.enable_direct_tls = False
        if not transport.verify_tls:
            self.ssl_context.check_hostname = False
            self.ssl_context.verify_mode = ssl.CERT_NONE
        elif transport.ca_file:
            # S4: trust exactly this CA; chain and host name are verified.
            self.ssl_context = ssl.create_default_context(cafile=transport.ca_file)
            self.ssl_context.check_hostname = True
            self.ssl_context.verify_mode = ssl.CERT_REQUIRED
        self.register_plugin("xep_0004")
        if transport.register:
            self.register_plugin("xep_0077")
            self.add_event_handler("register", self._on_register)
        self.add_event_handler("session_start", self._on_start)
        self.add_event_handler("message", self._on_message)
        for ev in ("connected", "connection_failed", "tls_success", "auth_success",
                   "failed_auth", "disconnected", "stream_error", "ssl_invalid_chain",
                   "stream_negotiated", "session_bind", "legacy_protocol", "killed",
                   "connecting", "reconnect_delay", "eof_received"):
            self.add_event_handler(ev, lambda data, ev=ev: self.t._lifecycle(ev, data))

    def connection_made(self, transport, send_event=True):
        # Stream restart after STARTTLS, a moment later. The embedded SPADE server (pyjabber
        # 0.4.4, ServerIncomingStreamNegotiator._handle_tls) resets its XML parser only AFTER
        # `await loop.start_tls(...)` returns; slixmpp sends the new stream header in the
        # same instant the handshake ends. When the header is read before that reset, the
        # server drops it, never sends the stream features, and the session stalls right
        # after tls_success -- the stall seen in T1 and in exp2_nativo. Waiting
        # tls_restart_delay_s before the header avoids the race; the protocol is unchanged.
        delay = self.t.tls_restart_delay_s
        if delay and transport.get_extra_info("ssl_object") is not None:
            original = self.send_raw
            self.send_raw = lambda data: self.loop.call_later(delay, original, data)
            try:
                super().connection_made(transport, send_event)
            finally:
                del self.send_raw
        else:
            super().connection_made(transport, send_event)

    async def _on_register(self, _):
        iq = self.Iq()
        iq["type"] = "set"
        iq["register"]["username"] = self.boundjid.user
        iq["register"]["password"] = self.password
        try:
            # Bounded wait: with slixmpp's default (30 s) an unanswered registration held
            # the stream-features handler past the session deadline, and since the client
            # object was reused the next connections stalled behind it too (probe 1/6,
            # live_full run2).
            await iq.send(timeout=5)
            self.t._say("account registered on the XMPP server")
        except Exception as exc:
            if self.t.trace:
                self.t._say(f"registration not confirmed ({type(exc).__name__}) - authenticating")

    async def _on_start(self, _):
        self.send_presence()
        try:
            await self.get_roster()
        except Exception:
            pass
        self.t._say(f"XMPP session open as {self.boundjid.bare}")
        self.t.ready.set()

    def _on_message(self, msg):
        if msg["type"] not in ("chat", "normal"):
            return
        self.t._inbound(msg)


class XmppTransport(Transport):
    name = "xmpp"
    asynchronous = True

    def __init__(self, jid: str, password: str, host: str = "127.0.0.1", port: int = 5222,
                 rules: Optional[List[Tuple[Dict[str, str], str]]] = None,
                 verify_tls: bool = True, register: bool = False,
                 ca_file: Optional[str] = None,
                 retry_s: float = 2.0, start_timeout_s: float = 0.0,
                 session_timeout_s: float = 15.0, keepalive_s: float = 30.0,
                 resource: str = "externalchannel"):
        # A FIXED resource. SPADE's make_reply() answers the FULL JID the request came from
        # (bare JID + resource); slixmpp picks a random resource on every connection, so a
        # reply to a request sent before a reconnection went to a resource that no longer
        # existed and was dropped by the server (series pilot-1: 3 completions lost).
        if "/" not in jid and resource:
            jid = f"{jid}/{resource}"
        self.keepalive_s = keepalive_s
        self.jid, self.password = jid, password
        self.host, self.port = host, port
        self.rules = list(rules or [])
        self.verify_tls, self.register = verify_tls, register
        self.ca_file = ca_file
        self.retry_s = retry_s
        self.session_timeout_s = session_timeout_s
        import os as _os
        # 0 turns the delay off (to reproduce the race); see _Client.connection_made
        self.tls_restart_delay_s = float(_os.environ.get("XMPP_TLS_RESTART_DELAY_S", "0.2"))
        # XMPP_TRACE=1: every connection event in the channel's output (diagnosis)
        import os as _os
        self.trace = _os.environ.get("XMPP_TRACE") == "1"
        self.start_timeout_s = start_timeout_s
        self.ready = threading.Event()
        self._channel = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._client: Optional[_Client] = None
        self._thread: Optional[threading.Thread] = None
        self._stopping = False
        self._announced_wait = False
        # Connection attempt number: a session watchdog only acts on the attempt it was set
        # for (see _lifecycle "connected").
        self._attempt = 0

    # -- Transport interface -------------------------------------------------
    def handles(self, address: str) -> bool:          # instance method: rules are per instance
        return address.startswith("xmpp://")

    def start(self, channel) -> None:
        self._channel = channel
        self._thread = threading.Thread(target=self._run, name="xmpp-transport", daemon=True)
        self._thread.start()
        # Does not block by default: the XMPP server may come up after the channel (the
        # launchers start the coordinator before SPADE). The client keeps retrying.
        if self.start_timeout_s:
            self.ready.wait(self.start_timeout_s)

    def stop(self, channel) -> None:
        self._stopping = True
        if self._loop and self._client:
            self._loop.call_soon_threadsafe(self._client.cancel_connection_attempt)
            self._loop.call_soon_threadsafe(self._client.disconnect)
            self._loop.call_soon_threadsafe(lambda: self._loop.call_later(1.0, self._loop.stop))
        if self._thread:
            self._thread.join(5)

    def send(self, channel, address: str, payload: dict, method: str = "POST",
             crossing: Optional[str] = None):
        future: futures.Future = futures.Future()
        to = address[len("xmpp://"):].split("/", 1)[0]
        if not self.ready.is_set() or self._loop is None:
            channel.print(f"xmpp: session not open - not sent to {address}")
            channel.boundary_log.send_result(address, "failure", "xmpp session not open",
                                             crossing)
            future.set_result(None)
            return future

        def _do():
            try:
                msg = self._client.Message()
                msg["to"] = to
                msg["type"] = "chat"
                msg["body"] = str(payload.get("content", ""))
                form = self._client["xep_0004"].make_form(ftype="form", title=TITLE)
                for k, v in payload.items():
                    if k in _NOT_METADATA or v is None or v == "":
                        continue
                    form.add_field(var=k, ftype="text-single",
                                   value=v if isinstance(v, str) else json.dumps(v))
                if payload.get("conversation_id"):
                    form.add_field(var=THREAD_FIELD, ftype="text-single",
                                   value=str(payload["conversation_id"]))
                msg.append(form)
                msg.send()
                # No delivery receipt in XMPP: what is known is that the server took it.
                channel.boundary_log.send_result(address, "sent to xmpp server", "", crossing)
                future.set_result({"status": "sent"})
            except Exception as exc:
                channel.boundary_log.send_result(address, "failure", str(exc), crossing)
                future.set_result(None)

        self._loop.call_soon_threadsafe(_do)
        return future

    # -- inside the transport thread -----------------------------------------
    def _run(self):
        # XMPP_LOOP=proactor|selector (Windows): which asyncio loop the client runs on.
        # Measured with runs/xmpp_probe (session opening against the embedded server): the
        # Selector loop stalled after STARTTLS in 5 of 16 openings, the Proactor loop in 2 of
        # 20. Neither removes it -- the stall stays without a known cause, and the session
        # deadline + fresh client recover it -- so the default is the one that stalled less.
        import os as _os
        kind = _os.environ.get("XMPP_LOOP", "proactor")
        if sys.platform == "win32" and kind == "selector":
            loop = asyncio.SelectorEventLoop()
        else:
            loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        self._client = _Client(self)
        self._connect()
        try:
            loop.run_forever()
        finally:
            # Clean shutdown: cancel and await what slixmpp left pending, then close.
            pending = [t for t in asyncio.all_tasks(loop) if not t.done()]
            for t in pending:
                t.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.close()

    def _connect(self):
        if self._stopping:
            return
        self._client.connect(host=self.host, port=self.port)

    def _lifecycle(self, ev, data):
        if self.trace:
            self._say(f"event {ev}: {str(data)[:120]}")
        # slixmpp already retries a connection that FAILS (connection_failed -> its own
        # connect loop). Retrying here too opened parallel connections that kept knocking
        # each other down (exp2_nativo live_spade run1). This transport only reconnects
        # after a session that WAS open drops.
        if ev == "connected":
            # Session-opening deadline. Connecting while the embedded server is still
            # coming up left slixmpp in "Legacy XMPP 0.9" mode with no session and no
            # disconnect -- stuck for good (live_spade run6). A TCP connection that does not
            # become a session within session_timeout_s is aborted and retried.
            # Bound to THIS attempt: a watchdog left over from an earlier connection (one that
            # opened and later dropped) used to fire during the reconnection, take the session
            # as "not opened", and start a second connection on the same client -- two
            # session_start events, and slixmpp's "already a scheduled event: Whitespace
            # Keepalive" traceback (found by P18 C10 with a server that closes idle streams).
            self._attempt += 1
            self._loop.call_later(self.session_timeout_s, self._check_session, self._attempt)
            return
        if ev == "connection_failed":
            self.ready.clear()
            if not self._announced_wait:
                self._say("XMPP server not reachable yet - slixmpp keeps retrying")
                self._announced_wait = True
        elif ev == "disconnected":
            was_open = self.ready.is_set()
            self.ready.clear()
            self._attempt += 1          # the watchdog of the closed attempt no longer acts
            if was_open and not self._stopping:
                self._say(f"XMPP session dropped - reconnecting in {self.retry_s:.0f}s")
                self._loop.call_later(self.retry_s, self._connect)
        elif ev == "failed_auth":
            self._say("XMPP authentication FAILED")

    def _check_session(self, attempt: int = 0):
        if attempt != self._attempt or self.ready.is_set() or self._stopping:
            return
        self._say(f"session did not open within {self.session_timeout_s:.0f}s - reconnecting "
                  f"with a fresh client")
        old = self._client
        try:
            old.abort()
        except Exception:
            pass
        # A NEW client: nothing pending from the stalled attempt (a handler still waiting
        # on its registration IQ) carries over into the next one.
        self._client = _Client(self)
        self._loop.call_later(1.0, self._connect)

    def _say(self, text):
        if self._channel is not None:
            self._channel.print(f"[xmpp] {text}")

    def _inbound(self, msg):
        meta, thread = {}, None
        for x in msg.xml.findall(f"{NS_X}x"):
            title = x.find(f"{NS_X}title")
            if title is None or title.text != TITLE:
                continue
            for field in x.findall(f"{NS_X}field"):
                value = field.find(f"{NS_X}value")
                text = value.text if value is not None else None
                if field.attrib.get("var") == THREAD_FIELD:
                    thread = text
                else:
                    meta[field.attrib.get("var")] = text
        payload = dict(meta)
        for k, cast in _TYPED_FIELDS.items():
            if k in payload:
                try:
                    payload[k] = cast(payload[k])
                except (TypeError, ValueError):
                    pass  # left as is: the profile refuses it and the discard is logged
        payload.update({
            "sender":   msg["from"].bare,     # authenticated by the XMPP server (SASL)
            "receiver": msg["to"].bare,
            "content":  msg["body"],
        })
        if thread:
            payload["conversation_id"] = thread
        path = self._route_for({**meta, "sender": payload["sender"]})
        if path is None:
            self._channel.print(f"[xmpp] no rule for metadata {meta} from {payload['sender']}")
            self._channel.boundary_log.discard(
                "inbound", "no_xmpp_rule",
                f"sender={payload['sender']} metadata={json.dumps(meta, ensure_ascii=False)}")
            return
        # S2: the bare JID is a transport-proven identity only when the SERVER was verified
        # too (verify_tls with a CA); with an unauthenticated server it proves nothing.
        identity = payload["sender"] if (self.verify_tls and self.ca_file) else None
        self._channel._receive(path, payload, transport_identity=identity)

    def _route_for(self, meta: dict) -> Optional[str]:
        # Own rules first (kept for compatibility); otherwise the routes declared with
        # match= in the channel decide (architecture gap A1).
        for match, path in self.rules:
            if all(meta.get(k) == v for k, v in match.items()):
                return path
        route_for = getattr(self._channel, "route_for", None)
        return route_for(meta) if route_for else None
