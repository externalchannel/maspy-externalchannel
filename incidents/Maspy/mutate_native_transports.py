# -*- coding: utf-8 -*-
"""Mutation check for check_native_transports.py (P18).

Each mutation breaks one thing in a transport, runs the battery, expects the named checks to fail
and restores the file.

Usage: python mutate_native_transports.py
"""
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

MUTATIONS = [
    ("no in-reply-to correlation", "fipa_mtp_transport.py",
     "            if remembered:", "            if False and remembered:", ["A4", "B2"]),
    ("TLS identity dropped", "fipa_mtp_transport.py",
     "self._channel._receive(path, payload, transport_identity=identity)",
     "self._channel._receive(path, payload, transport_identity=None)", ["B2", "B5"]),
    ("priority not restored", "xmpp_transport.py",
     "        for k, cast in _TYPED_FIELDS.items():", "        for k, cast in {}.items():",
     ["C3"]),
    ("XMPP identity claimed without a verified server", "xmpp_transport.py",
     'identity = payload["sender"] if (self.verify_tls and self.ca_file) else None',
     'identity = payload["sender"]', ["C7"]),
    ("server certificate not verified", "xmpp_transport.py",
     "        if not transport.verify_tls:", "        if True:", ["C6"]),
    ("route match ignored", "external_channel.py",
     "            if r.match and all(metadata.get(k) == v for k, v in r.match.items()):",
     "            if False:", ["A3", "C3"]),
    # A5: the scenario batteries now count what crosses the NATIVE transports; breaking a
    # transport must break their positive controls (P8 checks 4, 7 and 8).
    ("XMPP message never sent", "xmpp_transport.py",
     "                msg.send()", "                pass", ["7", "8"],
     "check_structural_coherence.py"),
    ("HTTP-MTP post never made", "fipa_mtp_transport.py",
     "            parts = urlsplit(url)", "            raise OSError('mutation')", ["4"],
     "check_structural_coherence.py"),
    ("keepalive back to slixmpp's 300 s", "xmpp_transport.py",
     "        self.whitespace_keepalive_interval = transport.keepalive_s",
     "        self.whitespace_keepalive_interval = 300", ["C9"]),
    ("random resource on every connection", "xmpp_transport.py",
     '        if "/" not in jid and resource:', "        if False:", ["C10"]),
    ("ACC keeps the connection open", "fipa_mtp_transport.py",
     # The point is the close in do_POST; _refuse (S1) closes with the same line.
     "                self.close_connection = True\n                self.end_headers()\n"
     "                transport._inbound",
     "                self.close_connection = False\n                self.end_headers()\n"
     "                transport._inbound",
     ["A9"]),
    ("session watchdog not bound to its attempt", "xmpp_transport.py",
     "        if attempt != self._attempt or self.ready.is_set() or self._stopping:",
     "        if self.ready.is_set() or self._stopping:", ["C10"]),
    ("ACC without body limit", "fipa_mtp_transport.py",
     "                if length > MAX_BODY_BYTES:", "                if False:", ["A10"]),
    ("ACC trusts any Content-Length", "fipa_mtp_transport.py",
     "                if length < 0:", "                if False:", ["A11"]),
    ("TLS handshake back in the accepting thread", "fipa_mtp_transport.py",
     "self._server.socket, server_side=True, do_handshake_on_connect=False)",
     "self._server.socket, server_side=True, do_handshake_on_connect=True)", ["B6"]),
]

all_ok = True
for title, fname, old, new, expected, *battery in MUTATIONS:
    battery = battery[0] if battery else "check_native_transports.py"
    path = os.path.join(HERE, fname)
    backup = path + ".mutation_backup"
    shutil.copy2(path, backup)
    try:
        src = open(path, encoding="utf-8", newline="").read()
        assert src.count(old) == 1, f"mutation point not unique in {fname}: {old!r}"
        open(path, "w", encoding="utf-8", newline="").write(src.replace(old, new))
        p = subprocess.run([sys.executable, battery], cwd=HERE,
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=400,
                           env=dict(os.environ, PYTHONIOENCODING="utf-8"))
        out = p.stdout + p.stderr
    finally:
        shutil.move(backup, path)
    failed = re.findall(r"\[X\s*\]\s*([A-C]\d+|\d+)", out)
    caught = all(e in failed for e in expected) and p.returncode != 0
    all_ok &= caught
    print(f"  [{'OK ' if caught else 'X  '}] {title} ({battery}): expected {expected} to fail, "
          f"failed {failed}, exit {p.returncode}")

print("VERDICT:", "ALL OK" if all_ok else "FAILURES")
sys.exit(0 if all_ok else 1)
