"""
external_channel.py
===================
External Connectivity Extension for MASPY


Overview:
    Proposes the ExternalChannel as an extension of MASPY's Channel
    mechanism, adding HTTP connectivity without modifying the
    framework's internal BDI architecture. Agents keep using the
    native API; the ExternalChannel translates external messages into
    BDI events and back.

Features:
    - FIPAMessage: message envelope in the FIPA-ACL encoding profile,
      with mandatory fields, validation and serialization
    - Supported performatives: inform, request, propose,
      accept-proposal, reject-proposal, cfp, agree, failure
    - Bounded FIFO delivery queue: the declared priority is carried
      and logged, but does not reorder delivery
    - Non-blocking notify(): fire-and-forget dispatch aligned with
      the behaviour of SPADE and JADE
    - Asynchronous HTTP server via aiohttp, replacing the
      thread-per-request model

Quick start:
    from maspy import *
    from external_channel import ExternalChannel, FIPAMessage

    channel = ExternalChannel.create("my_channel", port=9000)
    channel.route("/delivery", belief="delivery_order",
                  transform=lambda p: (p["carrier"], p["zip"], p["cost"]))

    class DeliveryAgent(Agent):
        @pl(gain, Belief("delivery_order", (Any, Any, Any)))
        def handle_delivery(self, src, data):
            carrier, zip_code, cost = data
            ch = ExternalChannel.get_channel("my_channel")
            ch.notify(
                "http://localhost:5000/inbox",
                FIPAMessage(
                    performative = "inform",
                    sender       = "agent_1@maspy",
                    receiver     = "hub@spade",
                    content      = f'delivery_done("{carrier}")',
                    priority     = 0
                )
            )

    Admin().connect_to([DeliveryAgent("agent")], [channel])
    Admin().start_system()

Implementation note — CommsMultiton:
    MASPY's Channel uses a Multiton metaclass that intercepts
    __call__ and accepts only the channel name as argument.
    To pass the port without breaking that mechanism, the ExternalChannel
    stores it in _pending_ports before instantiation; __init__ reads it
    and removes it with pop(). That is why ExternalChannel.create() must
    be used instead of calling ExternalChannel() directly.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
import uuid
import queue
import asyncio
from concurrent import futures
import itertools
import threading
import concurrent.futures
import aiohttp
from aiohttp import web
from datetime import datetime, timezone, timedelta
from typing import Dict, Callable, Any, List, Optional, TYPE_CHECKING

from maspy import Channel, Belief, Goal, Admin

if TYPE_CHECKING:
    from maspy import Agent


# =============================================================================
# FIPA-ACL — Message envelope
# =============================================================================

# Minimal set of supported FIPA performatives
FIPA_PERFORMATIVES = {
    "inform",           # sender asserts that a proposition is true
    "request",          # sender asks the receiver to perform an action
    "propose",          # sender submits a proposal (e.g. an auction bid)
    "accept-proposal",  # sender accepts a previously received proposal
    "reject-proposal",  # sender rejects a previously received proposal
    "cfp",              # call for proposal — starts the Contract Net Protocol
    "agree",            # sender agrees to perform the requested action
    "failure",          # sender reports it failed to perform an action
    # exp2_nativo (10/11/2026): SPADE's native refusal of a delegated job. The HTTP version
    # sent `inform` to /spade/refusal and let the route carry the meaning; a native SPADE
    # reply says what it is. Not `failure`: the team never tried. Raises the subset from
    # eight to nine acts.
    "refuse",           # sender refuses to perform the requested action
    # exp2_nativo (interoperability gap I2): a native peer saying it could not understand
    # a message. Without it the answer was discarded as an unknown act and the agent only
    # learnt of it when the deadline expired. Nine acts become ten.
    "not-understood",   # sender did not understand the message it received
}

# Content languages this boundary actually produces and recognizes.
#
# The `language` field of the FIPA-ACL envelope declares which language the `content`
# is written in. Until 2026-09-07 the default here was "fipa-sl0", and it was a FALSE
# claim: what travels in this experiment is `incident_id=INC-0002;type=damaged_pole;...`
# or a Jason term — none of that is FIPA-SL0, a logic language with its own syntax that
# this channel never produced nor interpreted.
#
# The fix is not cosmetic. Declaring conformance to a semantics one does not implement
# is the antipattern Argus (§6.2) and Singh (1998) criticize in FIPA: the receiver has
# no way to check the claim, and it turns into folklore. Here FIPA stays what it
# actually is — an ENCODING PROFILE for the envelope, chosen at the boundary — and
# `language` now tells the truth about the `content`.
LANGUAGE_KV       = "kv-pairs"     # key=value;key=value (default_serialize)
LANGUAGE_JASON    = "jason-term"   # Jason term, asserted by the jacamo-rest inbox
LANGUAGE_JSON     = "json"
LANGUAGE_APP      = "application-specific"   # custom serializer that declared nothing

# Priority levels declared in the envelope. CARRIED and LOGGED, never used to reorder
# delivery — see the comment on the delivery queue in __init__.
FIPA_PRIORITIES: Dict[int, str] = {
    0: "urgent",
    1: "normal",
    2: "low",
}


class FIPAMessage:
    """Message envelope in the FIPA-ACL encoding profile.

    Carries the fields defined by the FIPA Agent Communication Language
    specification and validates the mandatory ones on construction, raising
    ValueError with a descriptive message on failure.

    **What this does NOT claim.** Using the FIPA-ACL field structure does not imply
    adhering to its mentalistic semantics, which defines each performative through
    the sender's beliefs and intentions — conditions no receiver can verify
    (Singh, 1998; Argus §6.2). Here FIPA is an **encoding profile**: an envelope
    choice declared at the boundary, alongside others (see ``PROFILES``), and not
    the semantics of the interaction. The meaning of messages comes from the domain
    protocol and the organizational model, not from the performative.

    Parameters
    ----------
    performative : str
        Communicative act. Must be one of FIPA_PERFORMATIVES.
    sender : str
        Identifier of the sending agent (e.g. "agent_1@maspy").
    receiver : str
        Identifier of the receiving agent (e.g. "hub@spade").
    content : str
        Message content, already serialized. Its format is declared in
        `language` — this envelope carries, it does not interpret.
    priority : int, optional
        Urgency DECLARED by the sender: 0=urgent, 1=normal (default),
        2=low. Travels in the envelope and goes into the transparency log; it
        does NOT change delivery order — see the queue in
        ``ExternalChannel.__init__``.
    ontology : str, optional
        Ontology identifying the content domain (e.g. "logistics").
    language : str, optional
        Language the `content` is written in — one of the ``LANGUAGE_*``
        constants. Default ``LANGUAGE_APP``: without knowing who serialized it,
        the boundary does not claim the format. Whoever knows is the
        destination, which declares it in ``destination(language=...)``.
    conversation_id : str, optional
        Unique conversation identifier. Generated automatically via UUID4
        if omitted.
    reply_by : str or None, optional
        Reply deadline in ISO 8601 format
        (e.g. "2026-05-14T10:00:00Z").
    in_reply_to : str or None, optional
        conversation_id of the message this one replies to.

    Examples
    --------
    >>> msg = FIPAMessage(
    ...     performative = "inform",
    ...     sender       = "agent_1@maspy",
    ...     receiver     = "hub@spade",
    ...     content      = 'delivery_done("A")',
    ...     priority     = 0
    ... )
    >>> payload = msg.to_dict()          # serialize for HTTP transport
    >>> msg2 = FIPAMessage.from_dict(payload)  # rebuild on reception
    """

    def __init__(
        self,
        performative:    str,
        sender:          str,
        receiver:        str,
        content:         str,
        priority:        int           = 1,
        ontology:        str           = "",
        language:        str           = LANGUAGE_APP,
        conversation_id: str           = "",
        reply_by:        Optional[str] = None,
        in_reply_to:     Optional[str] = None,
    ) -> None:
        # Mandatory fields
        self.performative    = performative
        self.sender          = sender
        self.receiver        = receiver
        self.content         = content

        # Optional fields
        self.priority        = priority
        self.ontology        = ontology
        self.language        = language
        self.conversation_id = conversation_id or str(uuid.uuid4())
        self.reply_by        = reply_by
        self.in_reply_to     = in_reply_to

        # Creation timestamp (UTC, ISO 8601)
        self.timestamp = datetime.now(timezone.utc).isoformat()

        self._validate()

    # ------------------------------------------------------------------
    # Validation
    # ------------------------------------------------------------------

    def _validate(self) -> None:
        """Validates the fields required by the FIPA-ACL encoding profile.

        Raises
        ------
        ValueError
            If one or more fields are invalid. The exception message
            lists every error detected.
        """
        errors: list[str] = []

        # Types first. A JSON object can still carry fields of the wrong type, and the
        # checks below assume strings: until 10/08, sender=42, performative=["inform"]
        # and reply_by=42 escaped as AttributeError/TypeError, which this profile's
        # caller did not catch -- the sender got a bare 500 and the boundary log got
        # nothing. Found in the 10/08 review; check_refusal_log.py (P13).
        for field in ("performative", "sender", "receiver", "language", "ontology",
                      "conversation_id", "reply_by", "in_reply_to"):
            value = getattr(self, field, None)
            if value is not None and not isinstance(value, str):
                errors.append(f"'{field}' must be a string "
                              f"(received {type(value).__name__}).")
        if self.content is not None and not isinstance(self.content, (str, dict)):
            errors.append("'content' must be a string or a JSON object "
                          f"(received {type(self.content).__name__}).")
        if isinstance(self.priority, bool) or not isinstance(self.priority, int):
            errors.append("'priority' must be an integer "
                          f"(received {type(self.priority).__name__}).")
        if errors:
            raise ValueError(
                "Invalid FIPAMessage:\n" +
                "\n".join(f"  - {e}" for e in errors)
            )

        # performative
        if not self.performative:
            errors.append("'performative' is required.")
        elif self.performative not in FIPA_PERFORMATIVES:
            supported = ", ".join(sorted(FIPA_PERFORMATIVES))
            errors.append(
                f"Performative '{self.performative}' is not supported. "
                f"Valid values: {supported}."
            )

        # sender
        if not self.sender or not self.sender.strip():
            errors.append("'sender' is required and must not be empty.")

        # receiver
        if not self.receiver or not self.receiver.strip():
            errors.append("'receiver' is required and must not be empty.")

        # content
        if self.content is None:
            errors.append("'content' is required (may be an empty string).")

        # priority
        if self.priority not in FIPA_PRIORITIES:
            levels = ", ".join(f"{k}={v}" for k, v in FIPA_PRIORITIES.items())
            errors.append(
                f"'priority' must be one of: {levels}. "
                f"Received: {self.priority}."
            )

        # reply_by — must be a valid ISO 8601 string when provided
        if self.reply_by:
            try:
                datetime.fromisoformat(self.reply_by.replace("Z", "+00:00"))
            except ValueError:
                errors.append(
                    f"'reply_by' must be ISO 8601 "
                    f"(e.g. '2026-05-14T10:00:00Z'). Received: {self.reply_by}."
                )

        if errors:
            raise ValueError(
                "Invalid FIPAMessage:\n" +
                "\n".join(f"  - {e}" for e in errors)
            )

    # ------------------------------------------------------------------
    # Serialization
    # ------------------------------------------------------------------

    def to_dict(self) -> dict:
        """Serializes into a JSON-compatible dictionary.

        Optional fields that are empty or None are left out of the output
        to keep the payload compact.

        Returns
        -------
        dict
            Dictionary representation suitable for JSON transport.
        """
        d: dict = {
            "performative":    self.performative,
            "sender":          self.sender,
            "receiver":        self.receiver,
            "content":         self.content,
            "priority":        self.priority,
            "language":        self.language,
            "conversation_id": self.conversation_id,
            "timestamp":       self.timestamp,
        }
        if self.ontology:
            d["ontology"]    = self.ontology
        if self.reply_by:
            d["reply_by"]    = self.reply_by
        if self.in_reply_to:
            d["in_reply_to"] = self.in_reply_to
        return d

    def to_json(self) -> str:
        """Serializes into a formatted JSON string.

        Returns
        -------
        str
            Indented JSON representation.
        """
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=2)

    # ------------------------------------------------------------------
    # Deserialization
    # ------------------------------------------------------------------

    @classmethod
    def from_dict(cls, data: dict) -> "FIPAMessage":
        """Rebuilds a FIPAMessage from a dictionary.

        Parameters
        ----------
        data : dict
            Dictionary containing at least the four mandatory fields.

        Returns
        -------
        FIPAMessage
            A validated message instance.

        Raises
        ------
        ValueError
            If a mandatory field is missing or any field fails FIPA
            validation.

        Examples
        --------
        >>> msg = FIPAMessage.from_dict(received_payload)
        """
        mandatory = ["performative", "sender", "receiver", "content"]
        missing   = [f for f in mandatory if f not in data]
        if missing:
            raise ValueError(
                f"FIPAMessage.from_dict: missing mandatory fields: "
                f"{', '.join(missing)}"
            )
        return cls(
            performative    = data["performative"],
            sender          = data["sender"],
            receiver        = data["receiver"],
            content         = data["content"],
            priority        = data.get("priority", 1),
            ontology        = data.get("ontology", ""),
            language        = data.get("language", LANGUAGE_APP),
            conversation_id = data.get("conversation_id", ""),
            reply_by        = data.get("reply_by"),
            in_reply_to     = data.get("in_reply_to"),
        )

    @classmethod
    def from_json(cls, json_str: str) -> "FIPAMessage":
        """Rebuilds a FIPAMessage from a JSON string.

        Parameters
        ----------
        json_str : str
            JSON-encoded message.

        Returns
        -------
        FIPAMessage
            A validated message instance.
        """
        return cls.from_dict(json.loads(json_str))

    # ------------------------------------------------------------------
    # Representation
    # ------------------------------------------------------------------

    def __repr__(self) -> str:
        priority_label = FIPA_PRIORITIES.get(self.priority, "?")
        # Normalizes content to a string whatever its actual type, so that
        # slicing never raises TypeError with a dict content.
        content_str = (
            json.dumps(self.content, ensure_ascii=False)
            if isinstance(self.content, dict)
            else str(self.content)
        )
        truncated = content_str[:40]
        ellipsis  = "..." if len(content_str) > 40 else ""
        return (
            f"FIPAMessage("
            f"performative={self.performative!r}, "
            f"sender={self.sender!r}, "
            f"receiver={self.receiver!r}, "
            f"priority={self.priority}({priority_label}), "
            f"content={truncated!r}{ellipsis})"
        )

    def __str__(self) -> str:
        return self.to_json()


# =============================================================================
# Transports
# =============================================================================
#
# The profile decides HOW the message is written; the transport decides WHICH WAY it
# goes. They are independent axes, and Peach argues both should be configurable without
# touching the agent's reasoning. Until 2026-09-08 the second axis did not exist here:
# HTTP was welded to the boundary — the aiohttp server was the only inbound path and
# `notify()` could only POST.
#
# A transport answers for three things: start receiving, stop, and deliver an
# already-encoded payload to an address. What happens after arrival belongs to the
# boundary, not to the transport: every transport delivers into
# ``ExternalChannel._receive``, which returns (status, body).
#
# The address says which transport to use, by its scheme:
#
#     http://host:port/route   -> HttpTransport
#     mem://channel/route      -> MemoryTransport
#
# Authentication is each transport's responsibility, not the boundary's: the bearer
# token is an HTTP guarantee; in the in-memory transport there is no network to cross,
# and the trust boundary is the process itself.
# =============================================================================

class Transport:
    """How messages enter and leave this boundary."""

    name: str = "base"
    # Whether send() returns before the delivery is over. An asynchronous send leaves work
    # in flight, which stop() has to settle; a synchronous one is finished when it returns.
    asynchronous: bool = False

    def start(self, channel: "ExternalChannel") -> None:
        raise NotImplementedError

    def stop(self, channel: "ExternalChannel") -> None:
        pass

    def send(self, channel: "ExternalChannel", address: str, payload: dict,
             method: str = "POST", crossing: Optional[str] = None):
        raise NotImplementedError

    @staticmethod
    def handles(address: str) -> bool:
        return False


# Largest inbound HTTP body accepted, in bytes. A larger one is refused with 413 and
# logged as `body_too_large`. The in-memory transport has no such limit.
MAX_BODY_BYTES = 1024 ** 2

# Seconds stop() gives the HTTP sends still in flight before cancelling them.
STOP_GRACE_S = 2.0


class HttpTransport(Transport):
    """The usual transport: aiohttp server inbound, POST outbound."""

    name = "http"
    asynchronous = True

    def start(self, channel: "ExternalChannel") -> None:
        channel._start_http_server()

    def send(self, channel: "ExternalChannel", address: str, payload: dict,
             method: str = "POST", crossing: Optional[str] = None):
        return asyncio.run_coroutine_threadsafe(
            channel._async_post(address, payload, method, crossing), channel._loop
        )

    @staticmethod
    def handles(address: str) -> bool:
        return address.startswith(("http://", "https://"))


# Channels reachable in memory, by name. It is this transport's "medium", just as the
# network is HTTP's.
_IN_MEMORY_CHANNELS: Dict[str, "ExternalChannel"] = {}


class MemoryTransport(Transport):
    """Direct delivery between channels in the same process, with no socket at all.

    It serves two purposes, and neither is hypothetical:

    1. **it proves the transport is swappable** — the same agent, the same profiles and
       the same routes work with no network at all, which is Peach's claim on the
       transport axis;
    2. **it is the basis of scenario C2** (MASPY↔MASPY), in which two channels need to
       talk. Note that it is exactly the only kind of network Jakta offers today
       (`SharedMemoryNetwork`, same JVM) — here it lives alongside HTTP instead of
       replacing it, which is the gap the ExternalChannel fills.

    Address: ``mem://<channel-name>/<route>``.
    """

    name = "memory"

    def start(self, channel: "ExternalChannel") -> None:
        _IN_MEMORY_CHANNELS[channel.my_name] = channel
        channel.print(f"In-memory transport active as 'mem://{channel.my_name}'")

    def stop(self, channel: "ExternalChannel") -> None:
        # Only this channel's own entry: a channel created later under the same name
        # must not be unregistered by a late stop() of the old one.
        if _IN_MEMORY_CHANNELS.get(channel.my_name) is channel:
            _IN_MEMORY_CHANNELS.pop(channel.my_name, None)

    def send(self, channel: "ExternalChannel", address: str, payload: dict,
             method: str = "POST", crossing: Optional[str] = None):
        future: "futures.Future" = futures.Future()
        try:
            target_name, route = self._split(address)
        except ValueError as exc:
            channel.boundary_log.send_result(address, "failure", str(exc), crossing)
            future.set_result(None)
            return future

        target = _IN_MEMORY_CHANNELS.get(target_name)
        if target is None:
            # Same treatment as HTTP's "connection refused": an observable send
            # failure, never a silent discard.
            channel.print(f"mem: channel '{target_name}' is not active")
            channel.boundary_log.send_result(address, "failure", "channel not active",
                                             crossing)
            future.set_result(None)
            return future

        # The receiver gets a COPY, made the way HTTP makes it: through JSON. Until 10/08
        # the sender's own dict crossed by reference, so a later change to it by the
        # sender changed the belief the agent had already received, and values JSON
        # cannot carry got in here while HTTP would have failed on them (10/08 review of
        # the channel, item 9; check_transport.py, P4).
        try:
            wire = json.loads(json.dumps(payload, ensure_ascii=False))
        except (TypeError, ValueError) as exc:
            channel.print(f"mem: payload is not JSON - not sent to {address}: {exc}")
            channel.boundary_log.send_result(address, "failure",
                                             f"payload is not JSON: {exc}", crossing)
            future.set_result(None)
            return future

        status, body = target._receive(route, wire)
        channel.boundary_log.reply(crossing, address, status, body)
        if status >= 400:
            channel.print(f"mem: status {status} from {address}")
            channel.boundary_log.send_result(address, "failure", f"status {status}",
                                             crossing)
        else:
            channel.boundary_log.send_result(address, f"status {status}", "", crossing)
        future.set_result(body)
        return future

    @staticmethod
    def _split(address: str) -> "tuple[str, str]":
        """``mem://channel/route`` -> ("channel", "/route")."""
        rest = address[len("mem://"):]
        if "/" not in rest:
            raise ValueError(f"in-memory address without a route: '{address}'")
        channel, route = rest.split("/", 1)
        if not channel:
            raise ValueError(f"in-memory address without a channel: '{address}'")
        return channel, "/" + route

    @staticmethod
    def handles(address: str) -> bool:
        return address.startswith("mem://")


TRANSPORTS: Dict[str, Transport] = {
    HttpTransport.name:   HttpTransport(),
    MemoryTransport.name: MemoryTransport(),
}


def transport_for(address: str) -> Transport:
    """Picks the transport by the address scheme."""
    for transport in TRANSPORTS.values():
        if transport.handles(address):
            return transport
    raise ValueError(
        f"No transport handles the address '{address}'. "
        f"Known schemes: http://, https://, mem://."
    )


# =============================================================================
# Canonical message and encoding profiles
# =============================================================================
#
# **Why this layer exists.** Until 2026-09-07 the FIPAMessage was the boundary's
# INTERNAL representation: every message was born FIPA and the adapters took it apart
# into other formats. Saying, in that design, that "FIPA is just a profile" was a claim
# the structure did not support — FIPA remained privileged, and a reviewer could point
# that out, rightly.
#
# Now the internal representation is the CanonicalMessage, which belongs to no protocol.
# FIPA-ACL becomes ONE ENCODING PROFILE, symmetric to the others: each profile knows how
# to `encode` (canonical -> wire dict) and `decode` (wire dict -> canonical). Switching
# profiles is configuration — `destination(profile=...)` — and does not touch the agent's
# reasoning, which is Peach's central argument.
#
# Symmetry is the second debt paid here. Before, there was only an OUTBOUND adapter;
# inbound, extraction of the FIPA fields was scattered between the HTTP handler and the
# Route. Argus argues for an adapter that validates and translates in BOTH directions —
# which is what lets us claim the boundary is the same both ways.
#
# A three-layer structure, as in *An Evaluation of Communication Protocol Languages*
# (Fig. 3), instead of the previous two:
#
#   EncodingProfile        (wire <-> canonical)   — envelope: who, to whom, which act
#   ExternalChannel        (canonical: correlation, deadline, log, delivery)
#   Route / destination    (canonical <-> Belief/Goal) — the BDI mapping
# =============================================================================

class CanonicalMessage:
    """Internal, protocol-neutral representation.

    No field here belongs to FIPA: they are the questions any exchange between agents
    has to answer — who spoke, to whom, which act, about what, in which language,
    concerning which matter (`key`).

    Parameters
    ----------
    act : str
        The communicative act, in the vocabulary of the destination PROFILE ("inform",
        "cfp", "tell"...). Deliberately **not** validated against a closed list in this
        layer: a fixed performative vocabulary is exactly what Argus (§6.2) points out
        as a limitation of FIPA. Validation belongs to each profile, over its own
        vocabulary.
    sender, receiver : str
        Identifiers of the two ends. `sender` is the origin of provenance (D8).
    content : str
        Already serialized. This layer carries, it does not interpret.
    language : str
        Which language `content` is written in (``LANGUAGE_*`` constants).
    key : str or None
        DOMAIN key that correlates request and reply (D1) — e.g. "INC-0002". Argus
        (§6.4) treats a purely syntactic identifier as an antipattern; here the key is
        domain data, and the envelope merely mirrors it.
    priority : int
        Urgency declared by the sender. Carried and logged; it does **not** change
        delivery order (see the queue in ``ExternalChannel.__init__``).
    deadline : str or None
        Reply deadline in ISO 8601, when this end is going to enforce it (D3).
    in_reply_to : str or None
        Key/id of the message this one replies to, when the profile exposes it.
    extras : dict
        Wire fields the profile did not map. Preserved so no information is lost in
        the crossing, and so the route's `transform` can use them.
    """

    def __init__(
        self,
        act:          str,
        sender:       str,
        receiver:     str = "",
        content:      str = "",
        language:     str = LANGUAGE_APP,
        key:          Optional[str] = None,
        ontology:     str = "",
        priority:     int = 1,
        deadline:     Optional[str] = None,
        in_reply_to:  Optional[str] = None,
        extras:       Optional[dict] = None,
    ) -> None:
        self.act          = act
        self.sender       = sender
        self.receiver     = receiver
        self.content      = content
        self.language     = language
        self.key          = key
        self.ontology     = ontology
        self.priority     = priority
        self.deadline     = deadline
        self.in_reply_to  = in_reply_to
        self.extras       = dict(extras or {})

    def for_route(self) -> dict:
        """Dict view handed to the route's `transform` function (BDI layer).

        Carries the canonical fields and, for compatibility, the names that
        `transform` functions already used before this layer existed (`content`,
        `sender`, `conversation_id`, `performative`). Unmapped wire fields come along,
        so that nothing is lost between the profile and the BDI mapping.
        """
        d = dict(self.extras)
        d.update({
            "act":             self.act,
            "sender":          self.sender,
            "receiver":        self.receiver,
            "content":         self.content,
            "language":        self.language,
            "key":             self.key,
            # wire-level names the transforms were written against
            "performative":    self.act,
            "conversation_id": self.key,
            "priority":        self.priority,
        })
        return d

    def __repr__(self) -> str:
        return (f"CanonicalMessage({self.act} {self.sender}->{self.receiver} "
                f"key={self.key} [{self.language}])")


class EncodingProfile:
    """Translates between the CanonicalMessage and a platform's wire format.

    Symmetric by contract: whoever implements `encode` implements `decode`.
    Adding a platform means writing a subclass and registering it in ``PROFILES`` —
    without touching notify(), the HTTP handler or the agent.
    """

    name: str = "base"

    def encode(self, m: CanonicalMessage) -> dict:
        raise NotImplementedError

    def decode(self, payload: dict) -> CanonicalMessage:
        raise NotImplementedError

    def recognizes(self, payload: dict) -> bool:
        """Whether this profile can read the received payload (inbound selection)."""
        return False

    # -- accepts both the canonical form and a FIPAMessage -----------------
    def format(self, payload) -> dict:
        if isinstance(payload, CanonicalMessage):
            return self.encode(payload)
        if isinstance(payload, FIPAMessage):
            return self.encode(canonical_from_fipa(payload))
        return payload


def canonical_from_fipa(msg: "FIPAMessage") -> CanonicalMessage:
    """Compatibility bridge: FIPAMessage -> CanonicalMessage."""
    return CanonicalMessage(
        act          = msg.performative,
        sender       = msg.sender,
        receiver     = msg.receiver,
        content      = msg.content,
        language     = msg.language,
        key          = msg.conversation_id or None,
        ontology     = msg.ontology,
        priority     = msg.priority,
        deadline     = msg.reply_by,
        in_reply_to  = msg.in_reply_to,
    )


class FipaProfile(EncodingProfile):
    """FIPA-ACL over JSON profile — the format SPADE and the JADE bridge speak.

    It is **one** profile, not the internal format. The FIPAMessage, which used to be
    the representation of the whole boundary, is confined here: it is the wire class
    of THIS profile, and this is where validation of the FIPA fields and vocabulary
    happens — not in the canonical layer, which has no closed vocabulary.
    """

    name = "fipa"

    def encode(self, m: CanonicalMessage) -> dict:
        return FIPAMessage(
            performative    = m.act,
            sender          = m.sender,
            receiver        = m.receiver,
            content         = m.content,
            language        = m.language,
            ontology        = m.ontology,
            priority        = m.priority,
            conversation_id = m.key or "",
            reply_by        = m.deadline,
            in_reply_to     = m.in_reply_to,
        ).to_dict()

    def decode(self, payload: dict) -> CanonicalMessage:
        # from_dict validates the mandatory fields and the FIPA vocabulary: a payload
        # that announces itself as FIPA and is not fails HERE, in the profile, and not
        # halfway down the generic path. Raising ValueError becomes a 400 in the handler.
        m = canonical_from_fipa(FIPAMessage.from_dict(payload))

        # The key comes from the WIRE, not from the rebuilt FIPAMessage: its constructor
        # generates a UUID when conversation_id is empty, and that UUID is no domain key
        # at all — it is a syntactic identifier invented in here, exactly Argus's §6.4
        # antipattern. Without this line, SPADE's availability announcement (which is
        # not about any incident) showed up in the log as if it were an incident of its
        # own, with key 7ae9800c-8074-... — that is how the measurement of the 09/08 run
        # exposed the problem.
        m.key = payload.get("conversation_id") or None
        return m

    def recognizes(self, payload: dict) -> bool:
        # Every payload that carries an envelope field and does not speak Jason's
        # vocabulary is judged HERE, by the strict profile. Until 10/08 this asked for
        # `performative` AND `sender`, so a FIPA message missing one of them fell through
        # to a more permissive profile and got in: without `sender` it was read as
        # jacamo-rest (any act, even "bogus"), without `performative` as an envelope-less
        # payload whose `sender` was ignored. Now it is refused with 400, saying which
        # field is missing (10/08 review of the channel, item 5; check_refusal_log.py).
        return _has_envelope(payload) and not _speaks_jason(payload)


class PlainProfile(EncodingProfile):
    """Envelope-less profile: the JSON payload is the content itself.

    It is how the human operator talks to the boundary (``{"text": "..."}`` coming
    from terminal_input.py). It exists so that this path stops being a special case
    handled with an `if` in the HTTP handler and becomes what it actually is: one more
    profile, the one for whoever speaks no agent protocol at all.

    Without an envelope there is no declared sender — the route answers for that,
    with its `source`, or the ``DEFAULT_EXTERNAL_SOURCE`` default. Logging the origin
    as "external" is honest; inventing a sender would not be.
    """

    name = "plain"

    def encode(self, m: CanonicalMessage) -> dict:
        return {"content": m.content}

    def decode(self, payload: dict) -> CanonicalMessage:
        # Without an envelope, the content IS the payload: there is no `content` field
        # to extract. Handing over the whole object as content preserves the contract
        # of routes written without a transform (values = tuple(payload.values())),
        # which is the case of the operator's input.
        return CanonicalMessage(
            act        = "",
            sender     = "",
            content    = payload.get("content", payload),
            language   = LANGUAGE_JSON,
            # As it came: check_canonical_types() holds it to the same rule as the FIPA
            # profile. Until 10/08 it went through int(... or 1), so 0 became 1, true
            # became 1 and 7 was accepted, all of which the FIPA profile refuses.
            priority   = payload.get("priority", 1),
            extras     = payload,
        )

    def recognizes(self, payload: dict) -> bool:
        # Only what carries no envelope field at all. A payload with `performative`,
        # `sender` or `receiver` is an envelope, and is judged by a profile that checks
        # it, not taken here as plain content.
        return not _has_envelope(payload)


class JacamoRestProfile(EncodingProfile):
    """Profile for JaCaMo's jacamo-rest endpoint.

    jacamo-rest only understands Jason's native performatives (``tell``,
    ``achieve``, ...) in its inbox — there is no structured field for a FIPA
    performative such as ``inform``/``propose``. Up to Phase 3 of the experiment
    plan, this adapter covered that gap by wrapping performative and content in a
    generic signalling literal that the Jason agent had to unpack by comparing the
    performative as a string — the same leak measured on the JaCaMo side (see
    docs/phase3-jacamo-boundary.md in experimento2). Fixed symmetrically here: the
    performative is interpreted in this adapter (at the boundary), no longer in the
    Jason agent. For the subset in use (``inform``), the effect is to assert the
    content directly as a belief — jacamo-rest assigns provenance from ``sender``.
    """

    name = "jacamo-rest"

    # Extension point: each supported performative declares its effect at the
    # boundary. Today only "tell_content" exists (assert the content as a belief);
    # performatives without a defined effect are not sent.
    _EFFECT_BY_PERFORMATIVE: Dict[str, str] = {
        "inform":  "tell_content",
        "propose": "tell_content",
    }

    def encode(self, m: CanonicalMessage) -> dict:
        effect = self._EFFECT_BY_PERFORMATIVE.get(m.act)
        if effect != "tell_content":
            raise ValueError(
                f"JacamoRestProfile: act '{m.act}' has no effect defined at the "
                f"boundary. Supported: {sorted(self._EFFECT_BY_PERFORMATIVE)}."
            )
        return {
            "performative": "tell",
            "sender":       m.sender,
            "content":      m.content,   # no envelope: content already is the Jason predicate
        }

    def decode(self, payload: dict) -> CanonicalMessage:
        """jacamo-rest defines no format for the WAY BACK — whoever replies defines it.

        In the experiment that is the ``work_order.confirm`` internal action (D7), which
        builds a complete FIPA-ACL envelope. So the way back is decoded by FipaProfile,
        and this method exists for the case of a minimal, envelope-less reply. Without
        it the profile would be asymmetric — which is exactly the debt this layer pays.
        """
        return CanonicalMessage(
            act        = payload.get("performative", "tell"),
            sender     = payload.get("sender", ""),
            content    = payload.get("content", "") or "",
            language   = LANGUAGE_JASON,
            key        = payload.get("conversation_id") or None,
            extras     = payload,
        )

    def recognizes(self, payload: dict) -> bool:
        # By vocabulary: what speaks one of Jason's performatives is jacamo-rest, with or
        # without a sender. Until 10/08 this was "performative and content", which in
        # practice only caught messages WITHOUT a sender (the others went to the FIPA
        # profile first) -- a FIPA `inform` missing its sender among them. The comment
        # here said a reply without `receiver` came this way; it did not.
        return _speaks_jason(payload)


# Registry of the available profiles, indexed by public name.
# `destination(profile=...)` and `notify(profile=...)` select from this dict.
# To support another platform, write an EncodingProfile subclass with
# encode/decode/recognizes and register it here — nothing else changes.
PROFILES: Dict[str, EncodingProfile] = {
    FipaProfile.name:       FipaProfile(),
    JacamoRestProfile.name: JacamoRestProfile(),
    PlainProfile.name:      PlainProfile(),
}

# Order tried on INBOUND. Since 10/08 the three recognitions do not overlap, so a
# payload is read by exactly one profile and the order no longer decides anything:
#
#   - a performative of Jason's vocabulary            -> jacamo-rest
#   - any other envelope field (performative, sender,
#     receiver)                                       -> fipa, which checks it strictly
#   - no envelope field at all                        -> plain
#
# Before, PlainProfile recognized anything and the order made a near-valid envelope fall
# through to the most permissive profile instead of being refused.
RECOGNITION_ORDER = ["fipa", "jacamo-rest", "plain"]

# Fields that make a payload an envelope rather than plain content.
ENVELOPE_FIELDS = ("performative", "sender", "receiver")

# Jason's (KQML) performatives, which jacamo-rest's inbox understands.
JASON_PERFORMATIVES = {"tell", "untell", "achieve", "unachieve", "askOne", "askAll",
                       "askHow", "tellHow", "untellHow"}


def _has_envelope(payload: dict) -> bool:
    return any(field in payload for field in ENVELOPE_FIELDS)


def _speaks_jason(payload: dict) -> bool:
    act = payload.get("performative")
    return isinstance(act, str) and act in JASON_PERFORMATIVES


def profile_for(payload: dict) -> EncodingProfile:
    """Picks the profile that can read this payload (platform layer, inbound)."""
    for name in RECOGNITION_ORDER:
        profile = PROFILES[name]
        if profile.recognizes(payload):
            return profile
    return PROFILES["plain"]


def check_canonical_types(m: CanonicalMessage) -> None:
    """Rejects, with ValueError, a decoded message whose fields have the wrong type.

    Every profile decodes into the same canonical form, and everything downstream --
    provenance, the route, the log -- assumes these types. FIPAMessage validates its own
    fields, but the envelope-less and jacamo-rest profiles copy what arrived; without
    this check a list as sender or a number as content reached the provenance check,
    which runs outside the try block, and became a bare 500 with nothing logged.
    Content is a string or a JSON object: the route reads either (Route.build).
    """
    errors = []
    for field in ("act", "sender", "receiver", "language", "ontology"):
        value = getattr(m, field, None)
        if value is not None and not isinstance(value, str):
            errors.append(f"'{field}' must be a string (received {type(value).__name__})")
    # A sender or receiver made of spaces names nobody. The FIPA profile already refused
    # it; since 10/08 the jacamo-rest profile also reads messages that carry a sender
    # (see JacamoRestProfile.recognizes), so the rule has to hold for every profile.
    for field in ("sender", "receiver"):
        value = getattr(m, field, None)
        if isinstance(value, str) and value and not value.strip():
            errors.append(f"'{field}' must not be blank")
    for field in ("key", "deadline", "in_reply_to"):
        value = getattr(m, field, None)
        if value is not None and not isinstance(value, str):
            errors.append(f"'{field}' must be a string (received {type(value).__name__})")
    if not isinstance(m.content, (str, dict)):
        errors.append("'content' must be a string or a JSON object "
                      f"(received {type(m.content).__name__})")
    if isinstance(m.priority, bool) or not isinstance(m.priority, int):
        errors.append(f"'priority' must be an integer (received {type(m.priority).__name__})")
    elif m.priority not in FIPA_PRIORITIES:
        errors.append(f"'priority' must be one of {sorted(FIPA_PRIORITIES)} "
                      f"(received {m.priority})")
    if errors:
        raise ValueError("; ".join(errors))


# =============================================================================
# External destinations — outbound symmetry for Route's inbound mapping
# =============================================================================
#
# Route solves the INBOUND side: an HTTP POST becomes a Belief/Goal, and the agent
# never sees HTTP or a performative. ExternalDestination solves the OUTBOUND side, which
# had been left uncovered: the agent had to build a FIPAMessage and know the
# destination's URL to talk to another platform — that is, boundary concepts leaked
# into the agent's code, exactly what this component exists to prevent.
#
# With a registered destination, the agent uses MASPY's NATIVE API:
#
#     self.send("jade_provider", achieve, Goal("handle", (data,)), "my_channel")
#
# and the ExternalChannel translates `act` + Belief/Goal into the FIPA performative and
# the HTTP transport configured at the boundary. The same `self.send()` serves a local
# MASPY agent and a remote JADE provider — which is what supports the claim that
# connectivity preserves the framework's native abstractions.

# Default Act (MASPY) -> FIPA performative map. Overridable per destination.
#
# Scope note: `request` does NOT belong to the FIPA subset declared in D4
# (cfp, propose, refuse, accept-proposal, reject-proposal, inform, failure).
# It is used here only on the direct DELEGATION path (Plan A), which is not a
# Contract Net negotiation; the negotiation (Plan B) uses `cfp`, which is in D4.
# Each destination declares its map explicitly, so this choice is visible in the
# boundary configuration, not hidden in the agent.
#
# WHY `untell` AND `unachieve` ARE NOT HERE. Until 2026-09-22 the map took `untell` to
# `inform` and `unachieve` to `failure`. A REMOVAL therefore went out as an ASSERTION:
# the receiver got "this is the case" where the agent meant "this is no longer the
# case", and nothing in the content marked the difference. No scenario used those
# directives, so the defect never showed up at run time — which is precisely why it
# deserved a decision, not a patch.
#
# The boundary's inbound side already draws the same line: external messages only
# produce ACQUISITION of beliefs and goals (see `_inject`). Leaving `untell` and
# `unachieve` out of the outbound side makes both ends consistent: what the boundary
# cannot translate, it refuses and logs (P13), instead of silently mistranslating it.
#
# A destination that needs to send them declares whatever correspondence makes sense in
# its protocol, in `destination(performatives={...})`.
DEFAULT_ACT_TO_PERFORMATIVE: Dict[str, str] = {
    "tell":      "inform",
    "achieve":   "request",
}


def default_serialize(msg: "Belief | Goal") -> str:
    """Default serialization of a Belief/Goal into the message's `content` field.

    Format ``name=values`` — readable, stable, and enough for the current
    destinations. A destination with its own content format registers its own via
    the ``serialize`` parameter of :meth:`ExternalChannel.destination`.
    """
    values = msg.values
    return f"{msg.name}={values}"


class ExternalDestination:
    """A destination outside the MASPY process, addressable by name in ``self.send()``.

    Parameters
    ----------
    name : str
        Name by which the agent addresses the destination (the `target` of ``send()``).
    url : str
        Destination URL of the outbound HTTP request.
    performatives : dict or None
        ``Act-name -> FIPA performative`` map, overriding
        ``DEFAULT_ACT_TO_PERFORMATIVE`` only on the keys given.
    profile : str
        Encoding profile (key of ``PROFILES``). Default "fipa".
    serialize : Callable or None
        ``Belief|Goal -> str`` function for the `content` field. Default:
        :func:`default_serialize`.
    receiver : str or None
        Receiver identifier in the FIPA envelope. Default: ``name``.
    correlation : Callable or None
        ``Belief|Goal -> str`` function that extracts the **domain key** from the
        structure being sent, used as the envelope's ``conversation_id``. The key keeps
        travelling in the `content` (it is domain data); the envelope merely mirrors
        it, so that tracing by conversation and correlation by domain coincide. When
        None, the ``conversation_id`` is generated as a UUID. See D1 in
        docs/authorized-flow-decisions.md.
    language : str or None
        Language `serialize` writes the `content` in — one of the ``LANGUAGE_*``
        constants, declared in the envelope as `language`. When None, it is inferred:
        ``LANGUAGE_KV`` if the serializer is the default, ``LANGUAGE_APP`` if it is a
        custom one. Declare it when you know (e.g. ``LANGUAGE_JASON`` for jacamo-rest),
        because that is what the receiver reads to decide how to parse.
    deadline_s : float or None
        Seconds to wait for a correlated reply (same key) before notifying the agent
        with ``Belief("no_reply", (key, destination))``. The deadline is
        infrastructure; what to do about it is the agent's decision (D3). Requires
        ``correlation``, since the key is what identifies the expected reply: when the
        key cannot be extracted (exception or None), the message still leaves, without
        a deadline, and the boundary log records ``deadline_ignored``. The wait ends
        when an inbound message with the same key is ACCEPTED (202), from any route or
        sender; a refused one does not end it. A reply after the deadline is delivered
        normally, and the ``no_reply`` already given stays. Choose the
        value by the SERVICE time, not the network's: for a destination that works for
        25 s, completion only arrives after that.
    """

    def __init__(
        self,
        name:          str,
        url:           str,
        performatives: Optional[Dict[str, str]] = None,
        profile:       str                      = "fipa",
        serialize:     Optional[Callable]       = None,
        receiver:      Optional[str]            = None,
        ontology:      str                      = "",
        priority:      int                      = 1,
        correlation:   Optional[Callable]       = None,
        deadline_s:    Optional[float]          = None,
        language:      Optional[str]            = None,
        secret:        Optional[str]            = None,
    ) -> None:
        self.name       = name
        self.url        = url
        # Secret used to sign messages TO THIS destination (P10, outbound side).
        # None = no signature, which is the usual behaviour.
        self.secret     = secret
        self.profile    = profile
        self.serialize  = serialize or default_serialize
        # The boundary only declares the `content` format when it knows it. With the
        # default serializer it does: it is `key=value;...`. With a custom serializer,
        # only its author knows — if they do not declare it, it stays
        # "application-specific" rather than an invented claim.
        self.language   = language or (LANGUAGE_KV if serialize is None else LANGUAGE_APP)
        self.receiver   = receiver or name
        self.ontology   = ontology
        self.priority   = priority
        self.correlation = correlation
        self.deadline_s = deadline_s

        self.performatives = dict(DEFAULT_ACT_TO_PERFORMATIVE)
        if performatives:
            self.performatives.update(performatives)

    def performative_for(self, act_name: str) -> Optional[str]:
        return self.performatives.get(act_name)


# =============================================================================
# Communication transparency log
# =============================================================================
#
# The boundary is the only point through which ALL external communication passes, in
# both directions. That makes it the natural place — and the only sufficient one — to
# record who we received what from, and what we sent to whom. The agent takes no part:
# the log is passive observation, it does not change order, does not block and decides
# nothing.
#
# Each event becomes a readable line (to follow the run live) and, optionally, a JSONL
# line (for later analysis: latencies, correlation by key, discarded messages and their
# reasons).
#
# TWO LEVELS. `summary` (the default) records what the message BECAME: the BDI
# structure inbound, the destination and performative outbound, the outcome. `detailed`
# adds what the message WAS on the wire and what the boundary answered:
#
#   - `raw`        the payload exactly as it arrived, before any profile;
#   - `response`   the status and body returned to the sender;
#   - `encoded`    the payload exactly as it left, already encoded and signed;
#   - `reply`      the status and body the destination returned;
#   - `lifecycle`  channel configuration (routes, destinations, registered senders —
#                  never the secrets) and shutdown, with the queue metrics.
#
# With that, the translation can be audited from the log itself: what arrived and what
# the agent received can be put side by side. `detailed` is OFF by default because it
# records the full content — in the power-grid scenario, the call's free text.
#
# Every event of the same crossing carries the same `crossing` (I<n> inbound, O<n>
# outbound). The domain `key` is still what links crossings to each other; `crossing`
# links the events of ONE of them even when there is no key.
#
# Nothing at the detailed level is written between enqueueing and delivery: injection
# latency keeps measuring only queue + worker.

LOG_LEVELS = ("summary", "detailed")


class BoundaryLog:
    """Logbook of the communication that crosses the boundary."""

    def __init__(self, channel: str, emit: Callable[[str], None],
                 snapshot: Optional[Callable[[], dict]] = None):
        self._channel    = channel
        self._emit       = emit
        self._snapshot   = snapshot
        self._path: Optional[str] = None
        self._lock       = threading.Lock()
        self._counter    = itertools.count(1)
        self.level       = "summary"
        self.set_level(os.environ.get("BOUNDARY_LOG_LEVEL") or "summary")

    def set_level(self, level: str) -> None:
        level = str(level).strip().lower()
        if level not in LOG_LEVELS:
            raise ValueError(f"unknown log level: '{level}'. "
                             f"Available: {', '.join(LOG_LEVELS)}.")
        self.level = level

    @property
    def detailed(self) -> bool:
        return self.level == "detailed"

    def to_file(self, path: Optional[str], level: Optional[str] = None) -> None:
        self._path = path
        if level is not None:
            self.set_level(level)
        # The channel configuration opens the file: without it, a detailed log would
        # show the traffic without saying which routes and destinations it could use.
        if self.detailed and self._snapshot is not None:
            self.lifecycle("configuration", self._snapshot())

    def new_crossing(self, direction: str) -> str:
        """Identifier of a crossing: `I<n>` inbound, `O<n>` outbound."""
        return f"{direction}{next(self._counter)}"

    # ------------------------------------------------------------------

    @staticmethod
    def _abbreviate(value, limit: int = 60) -> str:
        text = str(value)
        return text if len(text) <= limit else text[: limit - 3] + "..."

    def _record(self, line: str, event: dict,
                crossing: Optional[str] = None) -> None:
        self._emit(line)
        if not self._path:
            return
        event = {"ts": datetime.now(timezone.utc).isoformat(),
                 "channel": self._channel,
                 **({"crossing": crossing} if crossing else {}),
                 **event}
        try:
            line_json = json.dumps(event, ensure_ascii=False, default=str)
            with self._lock, open(self._path, "a", encoding="utf-8") as fh:
                fh.write(line_json + "\n")
        except (OSError, TypeError, ValueError) as exc:   # the log never brings the flow
            # down -- not even an event JSON cannot write (a circular value, a non-string
            # key), which until 10/08 escaped as an exception into whoever was logging.
            self._emit(f"[log] failed to write to {self._path}: {exc}")

    # ------------------------------------------------------------------

    def inbound(self, route, sender, performative, key, structure,
                profile: str = "", provenance: str = "self_declared",
                crossing: Optional[str] = None) -> None:
        """An external message arrived and was translated into a BDI structure.

        `profile` says WHO translated — it is what lets one read, in the log of a run,
        that the same boundary served different profiles without the agent knowing.

        `provenance` says HOW MUCH one can trust who the message claims to come from:
        `verified` when the sender is registered and the signature matches,
        `self_declared` when nobody registered a secret for it. It is the distinction
        that P5 declared as a limitation and that is now readable in the log, crossing
        by crossing.
        """
        self._record(
            f"[INBOUND ] {sender} -> {route}"
            f" | {profile or '-'}"
            f" | {performative or '-'}"
            f" | {key or '-'}"
            f" | {provenance}"
            f" | {structure.name}({self._abbreviate(structure.values)})",
            {"direction": "inbound", "route": route, "sender": sender,
             "profile": profile, "performative": performative, "key": key,
             "provenance": provenance,
             "structure": type(structure).__name__, "name": structure.name,
             "values": structure.values},
            crossing,
        )

    def delivery(self, agent, structure, priority, latency_ms,
                 key: Optional[str] = None,
                 crossing: Optional[str] = None) -> None:
        """The BDI structure was delivered to the agent (end of the inbound path).

        `key` goes with the delivery so that an incident's timeline is complete:
        without it, the log showed arrival and departure correlated by INC-xxxx, but
        the delivery to the agent was left loose — precisely the stretch where the
        boundary's latency is measured.
        """
        self._record(
            f"[DELIVERY] -> {agent}"
            f" | {key or '-'}"
            f" | {structure.name}({self._abbreviate(structure.values)})"
            f" | p{priority} | {latency_ms:.1f} ms at the boundary",
            {"direction": "delivery", "agent": agent, "key": key,
             "name": structure.name,
             "values": structure.values, "priority": priority,
             "latency_ms": round(latency_ms, 3)},
            crossing,
        )

    def outbound(self, sender, destination, act, performative, key, structure, url,
                 profile: str = "", language: str = "",
                 crossing: Optional[str] = None) -> None:
        """The agent sent something out, through the native API.

        `profile` and `language` complete the Chapter 5 evidence: they show that the
        same native `send()` went out under different encodings depending on the
        destination.
        """
        self._record(
            f"[OUTBOUND] {sender} -> {destination}"
            f" | {profile or '-'}"
            f" | {act}=>{performative}"
            f" | {key or '-'}"
            f" | {structure.name}({self._abbreviate(structure.values)})",
            {"direction": "outbound", "sender": sender, "destination": destination,
             "profile": profile, "language": language,
             "act": act, "performative": performative, "key": key,
             "structure": type(structure).__name__, "name": structure.name,
             "values": structure.values, "url": url},
            crossing,
        )

    def send_result(self, url, outcome, detail="",
                    crossing: Optional[str] = None) -> None:
        """Outcome of the send — failures included, which would be invisible otherwise."""
        self._record(
            f"[SEND    ] {url} | {outcome}{(' | ' + detail) if detail else ''}",
            {"direction": "send", "url": url, "outcome": outcome,
             "detail": detail},
            crossing,
        )

    def deadline_expired(self, key, destination, url) -> None:
        """The expected reply did not arrive within the declared deadline."""
        self._record(
            f"[DEADLINE] {destination} did not reply | {key or '-'} | {url}",
            {"direction": "deadline_expired", "destination": destination, "key": key,
             "url": url},
        )

    def deadline_ignored(self, destination, reason, url) -> None:
        """A deadline was declared, but there was no key to wait on; the message left
        without one. `reason` is `no_key` or `key_extraction_failed`."""
        self._record(
            f"[DEADLINE] {destination} deadline ignored | {reason} | {url}",
            {"direction": "deadline_ignored", "destination": destination,
             "reason": reason, "url": url},
        )

    def deadline_abandoned(self, key, destination, url) -> None:
        """The channel stopped while this reply was still awaited: nobody will tell the
        agent it did not come. Recorded so that the wait has an outcome too."""
        self._record(
            f"[DEADLINE] {destination} wait abandoned | channel_stopped | {key or '-'}"
            f" | {url}",
            {"direction": "deadline_abandoned", "destination": destination, "key": key,
             "reason": "channel_stopped", "url": url},
        )

    def discard(self, where, reason, detail="",
                crossing: Optional[str] = None) -> None:
        """A message that did not complete the crossing, and why."""
        self._record(
            f"[DISCARD ] {where} | {reason}{(' | ' + detail) if detail else ''}",
            {"direction": "discard", "where": where, "reason": reason,
             "detail": detail},
            crossing,
        )

    # ------------------------------------------------------------------
    # Detailed level — nothing below is written at the `summary` level.
    # ------------------------------------------------------------------

    def raw(self, crossing, route, payload) -> None:
        """The payload exactly as it arrived, before any profile.

        `payload` is the object already read from JSON or, when the JSON was invalid,
        the text as it came — which is precisely the case where seeing the original
        matters most.
        """
        if not self.detailed:
            return
        self._record(
            f"[RAW     ] {crossing} {route} | {self._abbreviate(payload, 100)}",
            {"direction": "raw", "route": route, "payload": payload},
            crossing,
        )

    def response(self, crossing, route, status, body) -> None:
        """What the boundary returned to the sender."""
        if not self.detailed:
            return
        self._record(
            f"[RESPONSE] {crossing or '-'} {route} | {status} | {self._abbreviate(body, 100)}",
            {"direction": "response", "route": route, "status": status, "body": body},
            crossing,
        )

    def encoded(self, crossing, url, transport, profile, payload) -> None:
        """The payload exactly as it leaves: encoded by the profile and, when that
        applies, signed. It is the outbound counterpart of `raw`."""
        if not self.detailed:
            return
        self._record(
            f"[ENCODED ] {crossing} {profile} via {transport} -> {url}"
            f" | {self._abbreviate(payload, 100)}",
            {"direction": "encoded", "url": url, "transport": transport,
             "profile": profile, "payload": payload},
            crossing,
        )

    def reply(self, crossing, url, status, body) -> None:
        """What the destination answered to the send."""
        if not self.detailed:
            return
        self._record(
            f"[REPLY   ] {crossing or '-'} {url} | {status} | {self._abbreviate(body, 100)}",
            {"direction": "reply", "url": url, "status": status, "body": body},
            crossing,
        )

    def lifecycle(self, event, data: dict) -> None:
        """Channel configuration and lifecycle: `configuration`, `route`,
        `destination`, `sender` and `stop`. Secrets never go in — only whether there
        is one."""
        if not self.detailed:
            return
        self._record(
            f"[LIFECYCLE] {event} | {self._abbreviate(data, 100)}",
            {"direction": "lifecycle", "event": event, **data},
        )


# =============================================================================
# Route — mapping of an HTTP endpoint to a Belief/Goal
# =============================================================================

# Source assigned to a BDI structure that entered through the boundary when the payload
# carries no `sender` and the route declares no source of its own. NEVER use MASPY's
# default ("self") here: it would make the agent treat external information as if it
# had produced it itself — see D8 in docs/authorized-flow-decisions.md.
DEFAULT_EXTERNAL_SOURCE = "external"

# Envelope field that carries the sender's signature.
#
# It goes in the ENVELOPE and not in an HTTP header on purpose: the identity of who sent
# it is a property of the MESSAGE, not of the medium it came through. Putting the
# signature in a header would tie it to HTTP and force every new transport (memory, and
# whatever comes next) to reinvent how to carry it — exactly the mixing of layers this
# boundary avoids everywhere else. The Bearer token, on the other hand, stays a
# transport matter: it authenticates the CHANNEL, not the sender.
SIGNATURE_FIELD = "signature"


def sign_message(payload: dict, secret: str) -> str:
    """Signs an envelope with HMAC-SHA256, returning the hexdigest.

    Signs the payload WITHOUT the signature field, serialized with sorted keys and no
    whitespace — the canonical form must be the same on both sides, otherwise sender
    and receiver compute over different bytes and nothing ever matches.

    It is public and module-level because whoever SENDS also needs it: an
    authenticated sender imports this function, not a copy of it. Two implementations
    of the same rule diverge silently the first time one of them changes.
    """
    body = {k: v for k, v in payload.items() if k != SIGNATURE_FIELD}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"),
                           ensure_ascii=False)
    return hmac.new(str(secret).encode("utf-8"),
                    canonical.encode("utf-8"),
                    hashlib.sha256).hexdigest()


class Route:
    """Maps an HTTP endpoint to a MASPY Belief or Goal.

    When the ExternalChannel receives a POST request on a registered path, it uses
    the matching Route to build the Belief or Goal that will be injected into the
    target agent(s).

    Parameters
    ----------
    path : str
        HTTP path (e.g. "/delivery").
    belief : str or None
        Name of the Belief to inject. Mutually exclusive with goal.
    goal : str or None
        Name of the Goal to inject. Mutually exclusive with belief.
    target : str or None
        Name of the agent to receive the injection. If None, every connected agent
        receives the message.
    transform : Callable or None
        ``dict -> tuple`` function that extracts values from the received payload
        before building the Belief or Goal. If None, the dictionary values are used
        in insertion order.
    source : str or None
        Source assigned to the BDI structure when the payload does not carry a
        ``sender`` field (e.g. a plain-JSON POST, without a FIPA envelope). When the
        envelope carries ``sender``, it takes precedence. If neither exists,
        :data:`DEFAULT_EXTERNAL_SOURCE` is used.
    verified_only : bool
        When True, the route only accepts messages whose provenance is ``verified``:
        a registered sender with a valid signature. Everything else -- an unregistered
        sender, or a message that declares no sender at all -- is refused with 401
        and logged as ``unverified_sender``. Default False: authentication stays
        opt-in per sender, as before.
    match : dict or None
        Selects this route for transports WITHOUT a path (XMPP, FIPA HTTP-MTP, ...):
        a message whose metadata has every key/value of ``match`` is delivered here.
        exp2_nativo (architecture gap A1): before, each such transport kept its own
        metadata->route rules; now the rule is declared next to the route it selects,
        once, and any transport asks the channel (``route_for``). The first registered
        route that matches wins. HTTP keeps selecting by path.
    key : Callable or None
        ``dict -> str`` function that extracts the domain key (D1) from the same view
        the transform receives, used ONLY when the envelope carries none. Added in
        exp2_nativo (10/11/2026): a peer that replies with its platform's native
        message (jacamo-rest's RestAgArch) has no conversation field, so without this
        the reply could not end the wait for its key (D3) and a false no_reply would
        follow. Like transform, the function is configuration, not agent code.

    Raises
    ------
    ValueError
        If neither belief nor goal is given, or if both are.
    """

    def __init__(
        self,
        path:      str,
        belief:    Optional[str]      = None,
        goal:      Optional[str]      = None,
        target:    Optional[str]      = None,
        transform: Optional[Callable] = None,
        source:    Optional[str]      = None,
        verified_only: bool           = False,
        key:       Optional[Callable] = None,
        match:     Optional[dict]     = None,
    ) -> None:
        if belief is None and goal is None:
            raise ValueError(f"Route '{path}' requires either belief or goal.")
        if belief is not None and goal is not None:
            raise ValueError(f"Route '{path}' must specify belief OR goal, not both.")

        self.path      = path
        self.belief    = belief
        self.goal      = goal
        self.target    = target
        self.transform = transform
        self.source    = source
        self.verified_only = bool(verified_only)
        self.key       = key
        self.match     = dict(match) if match else None

    def key_of(self, m: "CanonicalMessage") -> Optional[str]:
        """Domain key extracted by the route's ``key`` function, or None."""
        if self.key is None:
            return None
        value = self.key(self.route_data(m))
        return str(value) if value not in (None, "") else None

    def route_data(self, m: "CanonicalMessage"):
        """The view handed to transform (and to key): the JSON content when there is
        one, otherwise the canonical view."""
        content = m.content
        if isinstance(content, str):
            try:
                structured = json.loads(content)
            except (json.JSONDecodeError, TypeError):
                structured = None
        elif isinstance(content, dict):
            structured = content
        else:
            structured = None
        return structured if isinstance(structured, dict) else m.for_route()

    def build(self, m: "CanonicalMessage") -> "Belief | Goal":
        """Builds the Belief or Goal from a received message.

        When the content is a JSON string it is deserialized before being handed to
        the transform function. The content may arrive as a JSON string or as an
        already-deserialized dict, depending on the HTTP client; both cases are
        handled transparently.

        Parameters
        ----------
        m : CanonicalMessage
            The message already decoded by the source platform's profile. The route is
            the BDI mapping layer: it does not know which protocol the message came
            from, only its content, sender and key.

        Returns
        -------
        Belief or Goal
            The BDI data structure ready to be injected into the agent.

        Raises
        ------
        ValueError
            If the transform function raises an error. Raising here makes the HTTP
            server return 400/500 instead of silently injecting a corrupted message.
        """
        # Provenance (D8): whoever asserted the content is the sender the PROFILE
        # extracted from the envelope. Without this, the belief reaches the agent with
        # source="self" and it cannot tell external information from what it produced
        # itself.
        #
        # HOW FAR THIS PROVENANCE GOES. It depends on whether the sender is registered
        # with `authenticate_sender()`:
        #
        #   - REGISTERED sender: the envelope's HMAC signature is checked before the
        #     source is assigned (P10). Without a valid signature the message is
        #     refused, and the inbound crossing is logged as `verified`;
        #   - UNREGISTERED sender: the sender is SELF-DECLARED, and the inbound crossing
        #     is logged as `self_declared`. The guarantee here is perimeter-only
        #     (`api_key` closes the channel with a bearer token), and an authorized peer
        #     can claim to be someone else — spoofing in the STRIDE sense (Farrell et
        #     al., *Security-Minded Verification*).
        #
        # The provenance level goes to the boundary log, and NOT to the BDI structure:
        # the agent cannot tell, from the belief, a verified source from a self-declared
        # one. Saying so explicitly matters, because provenance underpins the agent's
        # deliberation, and a guarantee that does not exist cannot be claimed.
        sender: Optional[str] = m.sender or None

        # The content may be a JSON object (and then the transform gets the fields
        # directly) or a domain text such as 'incident_id=INC-1;status=ok' or
        # 'delivery_done("A")' — in which case the transform gets the whole canonical
        # view and reads `content` from it.
        data = self.route_data(m)

        try:
            values = self.transform(data) if self.transform else tuple(data.values())
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(
                f"Route '{self.path}': transform failed on payload "
                f"{data!r} - {exc}. Check that the transform function "
                f"matches the expected content structure."
            ) from exc

        source = sender or self.source or DEFAULT_EXTERNAL_SOURCE

        if self.belief:
            return Belief(self.belief, values, source=source)
        return Goal(self.goal, values, source=source)  # type: ignore[arg-type]


# =============================================================================
# ExternalChannel — MASPY Channel with HTTP support
# =============================================================================

class ExternalChannel(Channel):
    """MASPY Channel with external HTTP connectivity and FIPA-ACL support.

    Extends Channel with three capabilities:

    1. **HTTP server** (aiohttp): accepts POST requests from external systems,
       validates FIPA-ACL envelopes and injects the resulting Beliefs or Goals into
       the connected agents through the native ``agent.add()`` mechanism.

    2. **Delivery queue**: received messages are buffered in a bounded FIFO queue
       and consumed by a dedicated worker thread. The priority declared in the
       message is carried and logged, but does NOT change delivery order —
       reordering would be the infrastructure deciding what the agent perceives
       first, from a value the sender itself declares. The queue was a
       PriorityQueue until 2026-09-07.

    3. **Non-blocking notify()**: outbound HTTP calls are submitted to a dedicated
       asyncio event loop and return immediately, leaving the agent's BDI cycle
       unblocked. This mirrors the fire-and-forget send semantics of SPADE and JADE.

    The MASPY framework itself is not modified. Connected agents use the native API
    (``@pl``, ``Belief``, ``Goal``, ``self.send()``) with no awareness whatsoever of
    the external connectivity layer.

    Notes
    -----
    **Use** ``ExternalChannel.create()`` **instead of the constructor directly.**
    The Channel base class uses a Multiton metaclass (``CommsMultiton``) that
    intercepts ``__call__`` and accepts only the channel name. Passing extra kwargs
    (such as ``port``) raises a ``TypeError``. ``create()`` works around this by
    storing the port in the class-level dict ``_pending_ports`` before
    instantiation; ``__init__`` reads it and removes it with ``pop()``.
    """

    # Class-level registries used to pass port and api_key across the Multiton
    # barrier: create() writes here, __init__ reads with pop().
    _pending_ports:      Dict[str, int]           = {}
    _pending_api_keys:   Dict[str, Optional[str]] = {}
    _pending_transports: Dict[str, str]           = {}
    _pending_binds:      Dict[str, str]           = {}
    _pending_extra:      Dict[str, list]          = {}
    _pending_systems:    Dict[str, str]           = {}

    @classmethod
    def create(
        cls,
        comm_name:  str           = "external",
        port:       int           = 9000,
        api_key:    Optional[str] = None,
        transport:  str           = "http",
        system:     str           = "maspy",
        bind:       Optional[str] = None,
        transports: Optional[list] = None,
    ) -> "ExternalChannel":
        """Factory method — the correct entry point for instantiation.

        Registers the port in ``_pending_ports`` so that ``__init__`` can retrieve it
        after the Multiton has called the constructor with the channel name only.

        Parameters
        ----------
        comm_name : str, optional
            Channel name, unique per application. Default "external".
        port : int, optional
            TCP port the HTTP server will listen on. Default 9000.
        api_key : str or None, optional
            Optional bearer token for authenticating inbound requests. When set,
            every POST must include the header ``Authorization: Bearer <api_key>``;
            requests without it get HTTP 401. When None (the default),
            authentication is off — suitable for trusted local networks and
            proof-of-concept environments. It is a guarantee of the HTTP transport:
            other transports answer for their own.
        transport : str, optional
            How this channel RECEIVES — key of ``TRANSPORTS``. "http" (default)
            starts the aiohttp server on the given port; "memory" registers the
            channel for direct delivery within the same process, without opening any
            socket, and the address becomes ``mem://<comm_name>/<route>``. The
            OUTBOUND transport is chosen by address, destination by destination.
        system : str, optional
            Identity of the MASPY SYSTEM this channel belongs to. It becomes the
            sender's suffix: ``agent@system``. Default "maspy", which is what C1
            always used — nothing changes for whoever does not pass the parameter.

            It exists because MASPY numbers agents PER PROCESS. With a single
            process, ``vehicle_1@maspy`` is unique; with several, each process has
            its own ``vehicle_1``, and all of them claimed to be ``vehicle_1@maspy``.
            Measured on 2026-09-11 with four vehicles in separate processes: the 120
            messages arrived, and all 120 with the SAME provenance. Traceability (P5)
            and per-sender authenticity (P10) depend on the name telling senders
            apart — without this, neither holds across processes.

        transports : list of Transport, optional
            exp2_nativo (architecture gap A3): further ways in and out, next to
            ``transport`` -- e.g. ``[XmppTransport(...), FipaMtpTransport(...)]`` so the
            same channel reaches SPADE over XMPP and JADE over HTTP-MTP while JaCaMo keeps
            using HTTP. Each is started with the channel (as ``attach()`` does) and
            stopped by ``stop()``. Inbound, path-less transports pick the route by the
            ``match=`` of ``route()``.
        bind : str or None, optional
            Address the HTTP server listens on. exp2_nativo (security gap S1): it used to
            be ALWAYS ``0.0.0.0`` -- every interface, reachable from the whole network.
            Default now ``127.0.0.1``: peers on the same machine reach it, nobody else.
            Exposing it to the network is an explicit choice: ``bind="0.0.0.0"`` (or a
            specific interface), or the ``MASPY_CHANNEL_BIND`` environment variable.

        Returns
        -------
        ExternalChannel
            The channel instance (possibly cached).

        Examples
        --------
        >>> channel = ExternalChannel.create("delivery_channel", port=9000)
        >>> # With authentication:
        >>> channel = ExternalChannel.create("secure_channel", port=9000,
        ...                                  api_key="secret-token")
        """
        # A channel already registered under this name is handed back as it is: the
        # Multiton does not run __init__ again, so the parameters above would never be
        # read. Until 10/08 they were stored anyway and stayed in the _pending_* dicts.
        # A STOPPED channel is no longer registered (see stop()), so this name then gets
        # a new channel; before, create() handed back the stopped one, whose port was
        # closed.
        from maspy.communication import CommsMultiton
        existing = CommsMultiton.get_instance(comm_name)
        if existing is not None:
            return existing                                    # type: ignore[return-value]
        cls._pending_ports[comm_name]      = port
        cls._pending_api_keys[comm_name]   = api_key
        cls._pending_transports[comm_name] = transport
        cls._pending_systems[comm_name]    = system
        cls._pending_binds[comm_name]      = (bind or os.environ.get("MASPY_CHANNEL_BIND")
                                              or "127.0.0.1")
        cls._pending_extra[comm_name]      = list(transports or [])
        return cls(comm_name)

    def __init__(self, comm_name: str = "external") -> None:
        # Retrieves the port registered by create(); falls back to 9000 if __init__
        # is ever called without create() (defensive).
        self._port:    int           = ExternalChannel._pending_ports.pop(comm_name, 9000)
        self._api_key: Optional[str] = ExternalChannel._pending_api_keys.pop(comm_name, None)
        # How this channel RECEIVES. The outbound one is chosen by address, in notify().
        transport_name = ExternalChannel._pending_transports.pop(comm_name, "http")
        # Suffix of the sender identity -- see `system` in create().
        self.system: str = ExternalChannel._pending_systems.pop(comm_name, "maspy")
        # exp2_nativo (S1): where the HTTP server listens; see `bind` in create().
        self._bind: str = ExternalChannel._pending_binds.pop(comm_name, "127.0.0.1")
        self._transport: Transport = TRANSPORTS[transport_name]
        # exp2_nativo: transports attached AFTER creation (see attach()), e.g. XMPP for SPADE
        # alongside the HTTP server that JaCaMo and JADE keep using.
        self._extra_transports: List[Transport] = []
        # exp2_nativo (S2): transport identity -> senders it speaks for
        self._transport_identities: Dict[str, set] = {}
        # exp2_nativo (I1): wire name -> logical name
        self._aliases: Dict[str, str] = {}
        self._routes:  Dict[str, Route] = {}
        # External destinations addressable by name in the agent's self.send() — the
        # outbound mirror of what _routes does inbound. See destination()/_sending().
        self._destinations: Dict[str, ExternalDestination] = {}

        # Communication transparency: who sent what, and what was sent to whom.
        self.boundary_log = BoundaryLog(comm_name, self.print,
                                        snapshot=self._snapshot)

        # Expected replies (D3): (key, destination) -> {deadline, agent, url}.
        # A reply arriving with the same key cancels the wait; once the deadline
        # passes, the agent is told through a belief and decides what to do.
        self._awaited: Dict[tuple, dict] = {}
        self._awaited_lock = threading.Lock()

        # Delivery queue — STRICT FIFO. Layout: (sequence, priority, agent_key, data,
        # arrival, key, crossing). The tuple is never compared; the order is arrival.
        #   sequence  — monotonically increasing counter (identifies the order)
        #   priority  — 0=urgent, 1=normal, 2=low, DECLARED by the sender
        #   agent_key — name of the target agent, or None for broadcast
        #   data      — Belief or Goal instance to inject
        #   key, crossing — for the boundary log only
        #
        # It was a PriorityQueue until 2026-09-07, and reordered messages before
        # delivering them. That is the infrastructure deciding what the agent sees
        # first — exactly what the protocol literature points to as a layering error:
        # the communication infrastructure must not interfere with the meaning or the
        # order of what the parties exchange (*Evaluation of Communication Protocol
        # Languages*, Principle 2 — noninterference; Argus §6.5, on decisions hidden
        # in the messaging layer). An external sender that declared `priority=0` jumped
        # ahead of everything, without any agent having decided so — and, in an open
        # scenario, with nothing stopping it from always declaring 0.
        #
        # Priority did not disappear: it stays in the envelope, in the transparency log
        # and in the delivery argument. It is INFORMATION about the message, available
        # to whoever deliberates, not a command to the boundary. Domain urgency
        # (`urgency=high`, coming from the LLM) travels in the `content` and reaches the
        # agent like any other data — that is where it can become a plan criterion,
        # under the control of whoever reasons.
        #
        # BOUND AND SATURATION POLICY (STRIDE: Denial of Service).
        #
        # The queue was UNBOUNDED until 2026-09-10. In a closed scenario that does not
        # show; in C3 (N agents broadcasting state, no coordinator) it shows right away:
        # a fast — or hostile — sender fills the receiving process's memory and the
        # channel has no way to say it can no longer keep up.
        #
        # The policy is to REJECT EXPLICITLY, neither blocking nor silently dropping:
        #
        #   - blocking (`put()` without timeout) would turn queue saturation into a hang
        #     of the HTTP event loop, and the sender would be left hanging without
        #     knowing why;
        #   - silently dropping is the antipattern this channel already fixed on the
        #     OUTBOUND side (boundary log, Argus §9). Doing it INBOUND would reintroduce
        #     the same problem from the other end.
        #
        # Rejecting returns 503 to the sender, logs the discard with its reason and
        # counts the event. The boundary declares what it could not accept — the same
        # rule as always, applied to the inbound direction.
        self._queue_max = max(1, int(os.environ.get("EXTERNAL_CHANNEL_QUEUE_MAX", "1000")))
        self._delivery_queue: queue.Queue = queue.Queue(maxsize=self._queue_max)

        # Per-sender secrets (STRIDE: Spoofing). Empty by default — per-sender
        # authentication is opt-in, registered through `authenticate_sender()`.
        self._sender_secrets: Dict[str, str] = {}

        # Queue metrics; `peak` is the largest size ever observed, which is what tells
        # whether the bound came close to being hit. Every message that got in ends up in
        # exactly one of the three outcome counters, so that, once the queue is empty,
        #
        #     enqueued == delivered + delivery_failed + discarded_on_stop
        #
        # `delivered` = every recipient received it; `delivery_failed` = at least one did
        # not (each failure is in the boundary log, per recipient). Until 10/08 there were
        # only `enqueued` and `delivered`, a broadcast was never counted, and a failure in
        # agent.add left the numbers short with nothing saying why (10/08 review, items 2,
        # 3 and 12; check_outcomes.py, P16). Updated under a lock: the in-memory transport
        # admits from the senders' own threads.
        self._queue_metrics = {
            "enqueued":            0,
            "delivered":           0,
            "delivery_failed":     0,
            "discarded_on_stop":   0,
            "rejected_saturation": 0,
            "peak":                0,
        }
        self._metrics_lock = threading.Lock()
        self._sequence    = itertools.count()   # thread-safe via the GIL
        self._worker_stop = threading.Event()   # signals the worker to exit

        # Lifecycle (10/08 review, item 4; check_lifecycle.py, P17). Once `_stopped` is
        # set -- under `_state_lock`, the same lock under which admission enqueues and an
        # HTTP send is scheduled -- nothing new gets in or goes out, so stop() can settle
        # everything that is left: the queue, the waits and the sends in flight.
        self._stopped = False
        self._state_lock = threading.Lock()
        # HTTP sends not finished yet: future -> (url, crossing).
        self._inflight: Dict["concurrent.futures.Future", tuple] = {}

        # Reference to the aiohttp AppRunner — kept so that stop() can call cleanup()
        # and release the TCP port cleanly (avoids TIME_WAIT on restart).
        self._runner:  Optional[web.AppRunner]        = None

        # Persistent outbound HTTP session — reused by every notify() call to take
        # advantage of connection pooling (avoids opening a new TCP connection per
        # outbound message, mirroring SPADE's pattern of one long-lived transport
        # session per agent).
        self._session: Optional[aiohttp.ClientSession] = None

        # Dedicated asyncio event loop, running in a daemon thread.
        # Needed because MASPY uses threading and asyncio event loops cannot be shared
        # across threads. The bridge between the two concurrency models is
        # asyncio.run_coroutine_threadsafe().
        self._loop: asyncio.AbstractEventLoop = asyncio.new_event_loop()
        self._loop_thread = threading.Thread(
            target=self._loop.run_forever,
            daemon=True,
            name=f"ExternalChannel-{comm_name}-Loop"
        )
        self._loop_thread.start()

        # Initializes the parent Channel — preserves all native behaviour
        super().__init__(comm_name)

        # The transport brings up the inbound path — with "memory", no port is opened.
        # A failure here is the caller's to know: until 10/08 the HTTP server was started
        # without waiting, so a busy port left a channel that printed "active" and
        # listened nowhere. Now create() raises, and the loop thread does not stay behind.
        try:
            self._transport.start(self)
        except Exception as exc:
            self._stopped = True
            self._close_loop()
            raise RuntimeError(
                f"ExternalChannel '{comm_name}' could not start its "
                f"{self._transport.name} transport (port {self._port}): {exc}"
            ) from exc
        self._start_worker()
        # A3: the further transports declared in create()
        for extra in ExternalChannel._pending_extra.pop(comm_name, []):
            self.attach(extra)
        self.print(f"ExternalChannel '{comm_name}' active at http://{self._bind}:{self._port}")

    # ------------------------------------------------------------------
    # Route registration
    # ------------------------------------------------------------------

    def route(
        self,
        path:      str,
        belief:    Optional[str]      = None,
        goal:      Optional[str]      = None,
        target:    Optional[str]      = None,
        transform: Optional[Callable] = None,
        source:    Optional[str]      = None,
        verified_only: bool           = False,
        key:       Optional[Callable] = None,
        match:     Optional[dict]     = None,
    ) -> "ExternalChannel":
        """Registers an HTTP route that injects a Belief or Goal into the agents.

        Returns ``self`` to allow method chaining.

        Parameters
        ----------
        path : str
            HTTP path to register (e.g. "/delivery").
        belief : str or None
            Name of the Belief to create on arrival. Mutually exclusive with ``goal``.
        goal : str or None
            Name of the Goal to create on arrival. Mutually exclusive with ``belief``.
        target : str or None
            Agent to receive the injection. If None, every connected agent receives
            the message.
        transform : Callable or None
            ``dict -> tuple`` function applied to the extracted content before
            building the Belief or Goal.
        source : str or None
            Source to assign when the payload carries no ``sender`` (the FIPA
            envelope, when present, takes precedence). Default:
            :data:`DEFAULT_EXTERNAL_SOURCE`.
        verified_only : bool
            Accept only messages from a registered sender with a valid signature
            (see :meth:`authenticate_sender`). Without it, a message that declares no
            sender gets in as self-declared -- and, since MASPY does not select plans
            by source, it can trigger the same plans a verified one would.

        Returns
        -------
        ExternalChannel
            This instance, enabling ``channel.route(...).route(...)``.

        Examples
        --------
        >>> channel.route("/delivery", belief="delivery_order",
        ...               transform=lambda p: (p["carrier"], p["zip"], p["cost"]))
        >>> channel.route("/alert", goal="check_alert")
        >>> channel.route("/call", belief="call_text", source="operator")
        """
        r = Route(path, belief=belief, goal=goal, target=target,
                  transform=transform, source=source, verified_only=verified_only,
                  key=key, match=match)
        self._routes[path] = r
        self.print(
            f"Route registered: POST {path} -> "
            f"{'Belief' if r.belief else 'Goal'}({r.belief or r.goal})"
        )
        self.boundary_log.lifecycle("route", {"route": path, **self._describe_route(r)})
        return self

    # ------------------------------------------------------------------
    # External destination registration (outbound)
    # ------------------------------------------------------------------

    def destination(
        self,
        name:          str,
        url:           str,
        performatives: Optional[Dict[str, str]] = None,
        profile:       str                      = "fipa",
        serialize:     Optional[Callable]       = None,
        receiver:      Optional[str]            = None,
        ontology:      str                      = "",
        priority:      int                      = 1,
        correlation:   Optional[Callable]       = None,
        deadline_s:    Optional[float]          = None,
        language:      Optional[str]            = None,
        secret:        Optional[str]            = None,
    ) -> "ExternalChannel":
        """Registers an external destination addressable by name in ``self.send()``.

        It is the outbound mirror of :meth:`route`. With the destination registered,
        the agent talks to another platform using **only MASPY's native API** —
        without building a FIPAMessage, without knowing a URL, without naming a
        performative::

            channel.destination("jade_provider", "http://localhost:7000/cfp",
                                performatives={"achieve": "cfp"})

            # in the agent's plan:
            self.send("jade_provider", achieve,
                      Goal("handle_incident", (data,)), "my_channel")

        Returns ``self`` to allow chaining.

        Parameters
        ----------
        name : str
            Name by which the agent addresses the destination. MASPY appends the
            ``_1`` suffix to ``send()`` targets without a numeric suffix; resolution
            here tolerates that (see ``_resolve_destination``).
        url : str
            Destination URL of the outbound HTTP request.
        performatives : dict or None
            Overrides ``DEFAULT_ACT_TO_PERFORMATIVE`` by Act name
            (e.g. ``{"achieve": "cfp"}``).
        profile : str
            Encoding profile. Default "fipa".
        serialize : Callable or None
            ``Belief|Goal -> str`` for the `content` field.
        receiver, ontology, priority
            Fields of the outbound FIPA envelope.
        correlation : Callable or None
            ``Belief|Goal -> str`` that extracts the domain key to mirror in the
            envelope's ``conversation_id`` (D1).
        deadline_s : float or None
            Seconds until the agent is told the reply did not come (D3).
        secret : str or None
            If set, every message to this destination leaves SIGNED with it (HMAC in
            the envelope, see ``sign_message``). It is the outbound side of P10: the
            receiver registers the same secret with ``authenticate_sender()`` and starts
            requiring the signature. None (default) = no signature, as always.

            Per destination, not per channel, on purpose: it allows PAIRWISE secrets,
            which is the usual HMAC model — whoever knows the secret I use with peer B
            can only impersonate me towards B, not towards everyone.

            Until 2026-09-11 P10 existed only on the INBOUND side: the channel checked
            signatures but never signed. An external sender signing by hand could
            authenticate itself; another ExternalChannel could not — and so two MASPY
            systems talking across the boundary had no way to use P10.
        """
        d = ExternalDestination(
            name, url, performatives=performatives, profile=profile,
            serialize=serialize, receiver=receiver, ontology=ontology,
            priority=priority, correlation=correlation, deadline_s=deadline_s,
            language=language, secret=secret,
        )
        self._destinations[name] = d
        self.print(
            f"External destination registered: '{name}' -> {url} "
            f"[{profile}, content={d.language}]"
        )
        self.boundary_log.lifecycle("destination",
                                    {"destination": name, **self._describe_destination(d)})
        return self

    # ------------------------------------------------------------------
    # Configuration snapshot (detailed log)
    # ------------------------------------------------------------------

    @staticmethod
    def _describe_route(r: "Route") -> dict:
        return {"structure": "Belief" if r.belief else "Goal",
                "name": r.belief or r.goal, "target": r.target, "source": r.source,
                "verified_only": r.verified_only, "key": r.key is not None,
                "match": r.match}

    @staticmethod
    def _describe_destination(d: "ExternalDestination") -> dict:
        # `signed` says WHETHER there is a secret; the secret itself never goes to the log.
        return {"url": d.url, "profile": d.profile, "language": d.language,
                "receiver": d.receiver, "performatives": dict(d.performatives),
                "deadline_s": d.deadline_s, "signed": bool(d.secret)}

    def _snapshot(self) -> dict:
        """Which ways this channel's traffic can go, at the moment of the call."""
        return {
            "system":        self.system,
            "transport":     self._transport.name,
            "port":          self._port,
            "channel_token": self._api_key is not None,
            "queue_max":     self._queue_max,
            "profiles":      sorted(PROFILES.keys()),
            "routes":        {p: self._describe_route(r) for p, r in self._routes.items()},
            "destinations":  {n: self._describe_destination(d)
                              for n, d in self._destinations.items()},
            "authenticated_senders": sorted(self._sender_secrets.keys()),
        }

    def _resolve_destination(self, target: str) -> Optional[ExternalDestination]:
        """Resolves the target of a ``send()`` to an external destination, or None.

        ``Agent.send()`` appends ``_1`` to targets without a numeric suffix
        (maspy/agent.py: ``target = f"{target}_1"``), so "jade_provider" arrives here
        as "jade_provider_1". Tries the exact match first — so as not to rule out a
        destination that legitimately ends in ``_<n>`` — and only then strips the
        suffix.
        """
        if target in self._destinations:
            return self._destinations[target]
        if "_" in target and target.rsplit("_", 1)[-1].isdigit():
            base = target.rsplit("_", 1)[0]
            if base in self._destinations:
                return self._destinations[base]
        return None

    def _sending(self, sender, target, act, msg, broadcast_flag: bool = True) -> None:
        """Intercepts MASPY's native send and routes it out when the target is a
        registered external destination; otherwise, delegates to the native Channel
        behaviour.

        This is the point that closes the component's symmetry: the base class
        delivers to local agents and discards (with a warning) any unknown target.
        Here, a target unknown to MASPY but known to the boundary becomes an outbound
        FIPA message — without the agent needing to know it.
        """
        destination = self._resolve_destination(target) if isinstance(target, str) else None
        if destination is None:
            return super()._sending(sender, target, act, msg, broadcast_flag)

        act_name = getattr(act, "name", str(act))
        crossing = self.boundary_log.new_crossing("O")

        if not isinstance(msg, (Belief, Goal)):
            self.print(
                f"[destination:{destination.name}] only Belief/Goal can leave through "
                f"the boundary (got {type(msg).__name__}) - message discarded."
            )
            self.boundary_log.discard(f"destination:{destination.name}", "unsupported_type",
                                      type(msg).__name__, crossing=crossing)
            return None

        performative = destination.performative_for(act_name)
        if performative is None:
            self.print(
                f"[destination:{destination.name}] Act '{act_name}' has no performative "
                f"defined for this destination - message discarded. "
                f"Define it in destination(performatives={{...}})."
            )
            self.boundary_log.discard(f"destination:{destination.name}",
                                      "act_without_performative",
                                      act_name, crossing=crossing)
            return None

        try:
            content = destination.serialize(msg)
        except Exception as exc:
            self.print(f"[destination:{destination.name}] failed to serialize {msg}: {exc}")
            self.boundary_log.discard(f"destination:{destination.name}",
                                      "serialization_failure",
                                      str(exc), crossing=crossing)
            return None

        # Domain key mirrored in conversation_id (D1). A failure here does not prevent
        # the send: the authoritative key travels in the content, and conversation_id
        # is only for tracing.
        conversation = ""
        key_problem = "no_key"
        if destination.correlation is not None:
            try:
                extracted = destination.correlation(msg)
                # None means "no key". str(None) used to become the key "None": a wait
                # nobody could answer and, at the deadline, a spurious no_reply.
                conversation = "" if extracted is None else str(extracted)
            except Exception as exc:
                key_problem = "key_extraction_failed"
                self.print(
                    f"[destination:{destination.name}] failed to extract the "
                    f"correlation key from {msg}: {exc}"
                )

        self.print(
            f"{sender} -> {destination.name} [{act_name} => {performative}]: {msg.name}"
            + (f" (conversation {conversation})" if conversation else "")
        )
        self.boundary_log.outbound(sender, destination.name, act_name, performative,
                                   conversation, msg, destination.url,
                                   profile=destination.profile,
                                   language=destination.language,
                                   crossing=crossing)

        deadline_iso = ""
        if destination.deadline_s and conversation:
            self._await_reply(conversation, destination, sender)
            # reply_by stops being decorative: it tells the receiver the deadline this
            # end is actually going to enforce.
            deadline_iso = (datetime.now(timezone.utc)
                            + timedelta(seconds=destination.deadline_s)).isoformat()
        elif destination.deadline_s and not conversation:
            self.print(
                f"[destination:{destination.name}] deadline_s set without correlation - "
                f"without a key there is no way to know which reply to expect; "
                f"deadline ignored."
            )
            # The message still goes out; what is lost is the deadline. Until 10/08 that
            # loss lived only in the console, and the boundary log -- the evidence of
            # Chapter 5 -- showed a send that looked like any other.
            self.boundary_log.deadline_ignored(destination.name, key_problem,
                                               destination.url)
        # The agent spoke MASPY's native API; here the message exists in canonical
        # form, and only the destination's profile decides how it goes on the wire.
        self.notify(
            destination.url,
            CanonicalMessage(
                act          = performative,
                sender       = f"{sender}@{self.system}",
                receiver     = destination.receiver,
                content      = content,
                language     = destination.language,
                ontology     = destination.ontology,
                priority     = destination.priority,
                key          = conversation or None,
                deadline     = deadline_iso or None,
            ),
            profile  = destination.profile,
            secret   = destination.secret,
            crossing = crossing,
        )
        return None

    # ------------------------------------------------------------------
    # Reply deadline (D3)
    # ------------------------------------------------------------------

    def _await_reply(self, key: str, destination: ExternalDestination, agent: str) -> None:
        """Starts waiting for a reply correlated by `key`.

        Not after stop(): nobody would watch the wait. A wait registered just before is
        settled by stop() itself, which takes this same lock to abandon the ones left.
        """
        with self._awaited_lock:
            if self._stopped:
                return
            self._awaited[(key, destination.name)] = {
                "deadline": time.monotonic() + float(destination.deadline_s or 0),
                "agent":    agent,
                "url":      destination.url,
            }

    def _cancel_waits(self, key: Optional[str]) -> None:
        """A reply was accepted: the wait for that key no longer exists.

        Called only after the inbound message is admitted to the delivery queue; a
        refused message must not end a wait (P15). Cancels by KEY (not by destination)
        on purpose: if the incident has already
        been answered by someone, its earlier waits have no useful effect any more —
        which is what happened when SPADE refused and JADE took over.
        """
        if not key:
            return
        with self._awaited_lock:
            for k in [k for k in self._awaited if k[0] == key]:
                del self._awaited[k]

    def _check_deadlines(self) -> None:
        """Tells the agent about the replies that did not come. Called by the worker."""
        now = time.monotonic()
        with self._awaited_lock:
            expired = [(k, v) for k, v in self._awaited.items() if v["deadline"] <= now]
            for k, _ in expired:
                del self._awaited[k]

        for (key, destination_name), data in expired:
            self.boundary_log.deadline_expired(key, destination_name, data["url"])
            # The boundary only NOTES the missing reply; what to do about it is the
            # agent's deliberation (D3) — which is why it becomes a belief, not an action.
            #
            # Each notice on its own: until 10/08 this ran outside any try, in the worker,
            # and an exception delivering one no_reply KILLED the worker -- the channel
            # went on answering 202 and delivered nothing more, and the other expired
            # waits of the same round were lost (10/08 review, item 3; P16).
            try:
                agent_key = self._resolve_agent_key(data["agent"])
                agent = self._agents.get(agent_key) if agent_key else None
                if agent is None:
                    self.boundary_log.discard(
                        "deadline", "agent_not_found", str(data["agent"])
                    )
                    continue
                agent.add(
                    Belief("no_reply", (key, destination_name), source=destination_name)
                )
            except Exception as exc:
                self.print(f"[deadline] failed to tell '{data['agent']}' about {key}: {exc}")
                self.boundary_log.discard(
                    "deadline", "delivery_failure",
                    f"agent={data['agent']} key={key} {type(exc).__name__}: {exc}"
                )

    # ------------------------------------------------------------------
    # Outbound messaging
    # ------------------------------------------------------------------

    def notify(
        self,
        url:      str,
        payload:  "CanonicalMessage | FIPAMessage | dict",
        method:   str = "POST",
        profile:  str = "fipa",
        secret:   Optional[str] = None,
        crossing: Optional[str] = None,
    ) -> "Optional[concurrent.futures.Future]":
        """Sends a message to an external system asynchronously.

        Follows the fire-and-forget pattern used by SPADE and JADE: the calling agent
        is not blocked while waiting for the HTTP response. The request is submitted
        to the internal asyncio loop and delivery happens in the background.

        Returns the underlying ``concurrent.futures.Future``, so that the caller may
        optionally wait for completion or check for errors — useful for automated
        tests and latency measurements without forcing synchronous behaviour on
        production agents.

        If the request fails (connection refused, timeout, HTTP 4xx/5xx), the error is
        written to the boundary log. For delivery confirmation, register a reactive
        plan that handles the expected ``inform`` reply.

        Parameters
        ----------
        url : str
            Full destination URL (e.g. "http://localhost:5000/inbox").
        payload : CanonicalMessage, FIPAMessage or dict
            Message to send. A dict is sent as is.
        method : str, optional
            HTTP method. Default "POST".
        profile : str, optional
            Encoding profile that writes the message before sending. Default "fipa"
            (plain FIPA JSON, used by SPADE). Use "jacamo-rest" to target a JaCaMo
            jacamo-rest endpoint. Raises ValueError if the profile is not registered
            in PROFILES.
        secret : str or None, optional
            If set, the encoded payload is signed with it (P10).

        Returns
        -------
        concurrent.futures.Future or None
            The future representing the asynchronous delivery task. Returns None if
            the message could not be encoded or signed. Agents can safely ignore the
            return value; tests may call ``future.result(timeout=5)`` to confirm
            delivery.

        Examples
        --------
        >>> # Normal use — fire-and-forget
        >>> channel.notify("http://localhost:5000/inbox", msg)

        >>> # Use in a test — waits for delivery confirmation
        >>> future = channel.notify("http://localhost:5000/inbox", msg)
        >>> if future:
        ...     future.result(timeout=5)
        """
        # Selects the encoding profile by name. An unknown profile is a programming
        # error — fail explicitly with the valid options.
        encoder = PROFILES.get(profile)
        if encoder is None:
            available = ", ".join(sorted(PROFILES.keys()))
            raise ValueError(
                f"Unknown encoding profile: '{profile}'. "
                f"Available: {available}."
            )

        # FIPAMessage and dict are still accepted: direct callers (and the spike's
        # test script) hand a FIPAMessage straight to notify().
        if isinstance(payload, FIPAMessage):
            payload = canonical_from_fipa(payload)
        # A direct call to notify(), not going through _sending, is a crossing too.
        crossing = crossing or self.boundary_log.new_crossing("O")

        try:
            # The profile writes the canonical message in the wire format expected by
            # the destination platform.
            data = encoder.format(payload)

            # Signature (P10, outbound side). Over the `data` ALREADY ENCODED by the
            # profile, and not over the canonical message: the receiver checks the JSON
            # that arrived on the wire, so it is over those same bytes that one signs.
            # Signing the canonical form would make sender and receiver compute over
            # different things, and nothing would ever match.
            if secret:
                if isinstance(data, dict):
                    # On a copy: a dict handed to notify() comes back from format() as
                    # the caller's own object, and until 10/08 the signature was written
                    # into it (10/08 review, item 9).
                    data = dict(data)
                    data[SIGNATURE_FIELD] = sign_message(data, secret)
                else:
                    # A profile that does not produce a dict has nowhere to carry the
                    # signature. Do NOT send: a destination with a secret is one that
                    # requires a signature, and the message without it would be refused
                    # with 401 on the other side. Sending anyway would only swap a
                    # discard declared here for a refusal the agent would never see.
                    # Fail closed, with the reason written down.
                    self.print(f"[auth] profile '{profile}' does not produce a dict - "
                               f"nowhere to sign; message NOT sent to {url}")
                    self.boundary_log.discard("outbound", "signing_impossible",
                                              f"profile={profile} url={url}",
                                              crossing=crossing)
                    return None

            # The transport comes from the ADDRESS: http:// goes over the network,
            # mem:// goes straight to the channel in the same process. The profile has
            # already decided HOW the message is written; here we decide WHICH WAY it
            # goes. They are independent axes, and neither is known to the agent.
            transport = transport_for(url)
        except ValueError as e:
            # Encoding by the profile, or an address with no transport: the message does
            # NOT leave. Logging here closes the gap that existed between the outbound
            # entry (logged before encoding) and the send result (which never happens).
            self.print(f"[outbound] message not sent to {url}: {e}")
            self.boundary_log.discard("outbound", "encoding_failure",
                                      f"profile={profile} url={url} {e}",
                                      crossing=crossing)
            return None

        if not transport.asynchronous:
            # Synchronous (memory): finished when send() returns, nothing left in flight.
            # Not done under _state_lock: the receiver admits under ITS lock, and two
            # channels sending to each other would wait on one another.
            if self._stopped:
                return self._refuse_send_stopped(url, crossing)
            self.print(f"send [{profile} via {transport.name}] -> {url}")
            self.boundary_log.encoded(crossing, url, transport.name, profile, data)
            return transport.send(self, url, data, method, crossing)

        # Asynchronous (HTTP): checked and scheduled under the lock stop() takes to set
        # `_stopped`, so every send either is refused here or is in `_inflight` when
        # stop() looks. Until 10/08 a send after stop() went to a loop that no longer
        # ran: a future that never completed, and nothing in the log (item 4).
        with self._state_lock:
            if self._stopped:
                return self._refuse_send_stopped(url, crossing)
            self.print(f"send [{profile} via {transport.name}] -> {url}")
            self.boundary_log.encoded(crossing, url, transport.name, profile, data)
            future = transport.send(self, url, data, method, crossing)
            self._inflight[future] = (url, crossing)
        future.add_done_callback(lambda f: self._inflight.pop(f, None))
        return future

    def _refuse_send_stopped(self, url: str, crossing: Optional[str]) -> None:
        self.print(f"[outbound] channel stopped - message not sent to {url}")
        self.boundary_log.discard("outbound", "channel_stopped", f"url={url}",
                                  crossing=crossing)
        return None

    async def _async_post(self, url: str, data: dict, method: str,
                          crossing: Optional[str] = None) -> None:
        """Runs an outbound HTTP request inside the asyncio event loop.

        Reuses the persistent ``ClientSession`` created when the server starts, to
        take advantage of connection pooling — avoids the cost of opening a new TCP
        connection per outbound message.

        Parameters
        ----------
        url : str
            Destination URL.
        data : dict
            JSON-serializable payload.
        method : str
            HTTP method string (e.g. "POST").
        """
        session = self._session
        if session is None or session.closed:
            if self._stopped:
                # stop() closed the session: do not open a new one that nobody closes.
                self.boundary_log.send_result(url, "failure", "channel_stopped", crossing)
                return
            session = aiohttp.ClientSession()
            self._session = session
        try:
            async with session.request(
                method, url,
                json=data,
                timeout=aiohttp.ClientTimeout(total=10)
            ) as resp:
                # The response body is only read at the detailed level: at summary
                # level nobody uses it.
                if self.boundary_log.detailed:
                    body = await resp.text()
                    try:
                        body = json.loads(body)
                    except ValueError:
                        pass
                    self.boundary_log.reply(crossing, url, resp.status, body)
                if resp.status >= 400:
                    self.print(f"notify: HTTP {resp.status} from {url}")
                    self.boundary_log.send_result(url, "failure", f"HTTP {resp.status}",
                                                  crossing)
                else:
                    self.boundary_log.send_result(url, f"HTTP {resp.status}", "",
                                                  crossing)
        except aiohttp.ClientConnectorError:
            self.print(f"notify: connection refused - {url}")
            self.boundary_log.send_result(url, "failure", "connection refused", crossing)
        except asyncio.TimeoutError:
            self.print(f"notify: request timed out - {url}")
            self.boundary_log.send_result(url, "failure", "timed out", crossing)
        except Exception as exc:
            self.print(f"notify: unexpected error - {url}: {exc}")
            self.boundary_log.send_result(url, "failure", str(exc), crossing)

    # ------------------------------------------------------------------
    # Channel lookup
    # ------------------------------------------------------------------

    @staticmethod
    def get_channel(name: str) -> Optional["ExternalChannel"]:
        """Retrieves a running ExternalChannel instance by name.

        Uses MASPY's ``CommsMultiton`` registry, which guarantees a single instance
        per channel name within the process.

        Parameters
        ----------
        name : str
            The channel name passed to ``ExternalChannel.create()``.

        Returns
        -------
        ExternalChannel or None
            The channel instance, or None if there is no ExternalChannel with that
            name.

        Examples
        --------
        >>> channel = ExternalChannel.get_channel("delivery_channel")
        >>> channel.notify(url, message)
        """
        from maspy.communication import CommsMultiton
        instance = CommsMultiton.get_instance(name)
        if isinstance(instance, ExternalChannel):
            return instance
        return None

    # ------------------------------------------------------------------
    # Per-sender authentication (STRIDE: Spoofing)
    # ------------------------------------------------------------------

    def authenticate_sender(self, sender: str, secret: str) -> None:
        """Registers a sender's shared secret.

        From here on, messages claiming to come from `sender` **must** carry a valid
        signature; without it they are refused with 401. Unregistered senders are
        still accepted as before — authentication is **opt-in**, which is why turning
        it on forces no change at all on JaCaMo, SPADE, JADE or the operator's
        terminal.

        **What this guarantees, and what it does not.** It guarantees nobody can pose
        as a REGISTERED sender without knowing its secret. It does not guarantee an
        impostor will not claim to be SOME sender nobody registered — that one still
        comes in with self-declared provenance. The guarantee is about the registered
        set, and it is what turns the limitation declared in P5 ("traceability is not
        authenticity") into a distinction measurable in the boundary log.
        """
        if not sender or not str(sender).strip():
            raise ValueError("sender must not be empty")
        if not secret:
            raise ValueError("secret must not be empty")
        self._sender_secrets[str(sender)] = str(secret)
        self.boundary_log.lifecycle("sender", {"sender": str(sender)})

    def trust_transport_identity(self, identity: str, senders=()) -> None:
        """Declares which senders a TRANSPORT-authenticated identity speaks for.

        exp2_nativo (security gap S2). Native peers cannot produce the channel's HMAC, but
        some transports authenticate the peer themselves: a verified client certificate
        on the HTTP-MTP (its common name), an XMPP account authenticated by a VERIFIED
        server (its bare JID). The transport hands that identity to ``_receive``. When it
        covers the declared sender -- the identity IS the sender, or the sender is listed
        here -- the crossing is ``transport_authenticated``, and ``verified_only`` routes
        accept it. Opt-in, like ``authenticate_sender``.

        Example: ``channel.trust_transport_identity("jade", ["provider@jade"])``.
        """
        self._transport_identities.setdefault(str(identity), set()).update(str(x) for x in senders)
        self.boundary_log.lifecycle("transport_identity",
                                    {"identity": str(identity), "senders": sorted(senders)})

    def _provenance(self, payload: dict, sender: Optional[str],
                    transport_identity: Optional[str] = None) -> "tuple[bool, str]":
        """Decides whether the crossing is `verified`, `transport_authenticated` or
        `self_declared`.

        Returns (ok, provenance). `ok=False` means refuse: the sender claimed to be a
        registered one and the signature does not match — or did not come.
        """
        secret = self._sender_secrets.get(str(sender or ""))
        if secret is None:
            if transport_identity and sender and (
                    str(sender) == str(transport_identity)
                    or str(sender) in self._transport_identities.get(str(transport_identity), ())):
                return True, "transport_authenticated"
            return True, "self_declared"
        received = payload.get(SIGNATURE_FIELD)
        if not received:
            return False, "missing_signature"
        expected = sign_message(payload, secret)
        # compare_digest: constant-time comparison, so the secret does not leak
        # through response timing.
        if not hmac.compare_digest(str(received), expected):
            return False, "invalid_signature"
        return True, "verified"

    # ------------------------------------------------------------------
    # Inbound path
    # ------------------------------------------------------------------

    def _receive(self, path: str, payload, crossing: Optional[str] = None,
                 transport_identity: Optional[str] = None) -> "tuple[int, dict]":
        """Receives a message already delivered by some transport.

        This is the inbound path of the BOUNDARY, not of HTTP: it picks the profile
        that can read the payload, decodes it into canonical form, maps it to a
        Belief/Goal through the route, logs the crossing and enqueues the delivery.
        The calling transport (HTTP, memory, whatever comes next) only has to
        translate the (status, body) pair into whatever makes sense in its medium.

        Here the crossing gets its identifier, and the detailed log keeps the payload
        as it arrived and the response as it left — the two ends the summary does not
        show. Both stay OUTSIDE the latency window: raw before enqueueing, response
        after it, with nothing on the worker's path.

        Returns
        -------
        (status, body) : tuple[int, dict]
            HTTP-style status because it is the vocabulary peers already speak — 202
            accepted and enqueued, 400 payload invalid for the profile (including
            fields of the wrong type), 401 provenance refused, 404 route not registered,
            target agent not found or no agent connected for a broadcast, 503 delivery
            queue saturated or channel stopped, 500 processing failure. (The HTTP
            adapter adds 413, body too large, and 400 for a body that is not UTF-8 or
            not JSON, before calling this.)
        """
        crossing = crossing or self.boundary_log.new_crossing("I")
        self.boundary_log.raw(crossing, path, payload)
        try:
            status, body = self._cross_inbound(path, payload, crossing, transport_identity)
        except Exception as exc:
            # Whatever escapes the steps below is still a refusal with a record, never a
            # bare 500 from aiohttp -- nor, in the in-memory transport, an exception
            # thrown into the SENDER's plan (10/08 review, items 9 and 13).
            self.print(f"Error processing {path}: {exc}")
            self.boundary_log.discard("inbound", "processing_failure",
                                      f"route={path} {type(exc).__name__}: {exc}",
                                      crossing=crossing)
            status, body = 500, {"error": "processing failure"}
        self.boundary_log.response(crossing, path, status, body)
        return status, body

    def _cross_inbound(self, path: str, payload: dict, crossing: str,
                       transport_identity: Optional[str] = None) -> "tuple[int, dict]":
        """Body of `_receive`: from decoding by the profile up to enqueueing."""
        # The body must be a JSON OBJECT. `[1,2]`, `"text"` and `42` are valid JSON,
        # but have no fields: without this guard they reached the profiles and blew up
        # with TypeError/AttributeError inside them, returning 500 (server error) for
        # what is, in fact, a malformed request from the sender -- and the dissertation's
        # table of outcomes promised 400. Found in the 09/22 audit.
        if not isinstance(payload, dict):
            self.boundary_log.discard("inbound", "body_not_json_object",
                                      f"route={path} type={type(payload).__name__}",
                                      crossing=crossing)
            return 400, {"error": "The request body must be a JSON object."}

        if path not in self._routes:
            self.boundary_log.discard("inbound", "route_not_registered", path,
                                      crossing=crossing)
            return 404, {"error": f"Route '{path}' is not registered."}

        # Platform layer: the profile that recognizes this payload decodes it into the
        # canonical representation. From here down, nothing in this boundary knows
        # which protocol the message came from — before, the FIPA fields were read in
        # the HTTP handler and again inside the Route.
        profile = profile_for(payload)
        try:
            m = profile.decode(payload)
            # Same types for every profile, before anything downstream uses them.
            check_canonical_types(m)
        except (ValueError, TypeError, AttributeError) as exc:
            # Validation belongs to the PROFILE, over its own vocabulary. TypeError and
            # AttributeError are caught too: a field of the wrong type that a profile
            # did not anticipate is still a malformed message from the sender (400, with
            # a record), not a server failure (10/08 review).
            self.boundary_log.discard("inbound", "payload_invalid_for_profile",
                                      f"route={path} profile={profile.name} {exc}",
                                      crossing=crossing)
            return 400, {"error": f"Payload invalid for profile "
                                  f"'{profile.name}': {exc}"}

        # SENDER authenticity (STRIDE: Spoofing), separate from CHANNEL authenticity
        # (the Bearer token, which belongs to the transport). It lives here, and not in
        # the HTTP handler, because who sent it is a property of the message: any
        # transport that delivers to this boundary inherits the check without
        # reimplementing it.
        authentic, provenance = self._provenance(payload, m.sender, transport_identity)
        if not authentic:
            self.print(
                f"[auth] Sender '{m.sender}' is registered, but the signature "
                f"check failed ({provenance}) - refusing."
            )
            self.boundary_log.discard(
                "inbound", provenance, f"sender={m.sender} route={path}",
                crossing=crossing)
            return 401, {
                "status":  "rejected",
                "reason":  provenance,
                "sender":  m.sender,
            }

        # The check above protects the IDENTITY of registered senders, not the route: a
        # message declaring no sender (or one nobody registered) passes it as
        # self-declared. A route that must only obey verified senders says so, and the
        # rest is refused here. Found in the 10/07 review: an anonymous plain-JSON POST
        # released vehicles in the crossing scenario.
        # exp2_nativo (S2): an identity proven by the transport counts as verified too.
        if self._routes[path].verified_only and provenance not in ("verified",
                                                                   "transport_authenticated"):
            self.print(
                f"[auth] Route '{path}' accepts only verified senders; "
                f"'{m.sender or '(none)'}' is {provenance} - refusing."
            )
            self.boundary_log.discard(
                "inbound", "unverified_sender",
                f"sender={m.sender or '(none)'} route={path}", crossing=crossing)
            return 401, {
                "status":  "rejected",
                "reason":  "unverified_sender",
                "sender":  m.sender or None,
            }

        # exp2_nativo (interoperability gap I1): one logical name per participant. The
        # provenance above was decided on the name AS IT CAME ON THE WIRE; only now is it
        # replaced by the logical one, for the log and the belief's source. The wire name
        # stays in the raw record of the crossing.
        if m.sender and str(m.sender) in self._aliases:
            m.sender = self._aliases[str(m.sender)]

        try:
            origin_info = ""
            if m.sender:
                origin_info = (f" [{profile.name}|{m.act or '-'}|p{m.priority}]"
                               f" {m.sender}->{m.receiver or '-'}")
            self.print(f"INBOUND {path}{origin_info}")

            route = self._routes[path]
            # exp2_nativo: native replies carry no conversation field; the route's key
            # function supplies the domain key, so the reply ends its wait (D3).
            if not m.key and route.key is not None:
                try:
                    m.key = route.key_of(m)
                except Exception as exc:
                    self.print(f"[route {path}] key function failed: {exc}")
            data  = route.build(m)

            self.boundary_log.inbound(
                route=path,
                sender=m.sender or route.source or DEFAULT_EXTERNAL_SOURCE,
                performative=m.act or None,
                key=m.key,
                structure=data,
                profile=profile.name,
                provenance=provenance,
                crossing=crossing,
            )

            # Hands over to the delivery queue; _inject() is synchronous and
            # thread-safe through the Queue's internal lock.
            refusal = self._inject(data, route.target, m.priority, m.key,
                                   crossing=crossing)
            if refusal is not None:
                # The message is valid but was not admitted, and each reason is a fact
                # the sender needs to know (the discard is already in the log):
                #   agent_not_found      404  the route names an agent this channel does
                #                             not have -- not saturation (10/08 review)
                #   no_agents_connected  404  a broadcast with nobody to receive it
                #   queue_saturated      503  the sender can resend; 202 would be lying
                #                             about the enqueueing
                #   channel_stopped      503  the channel is shutting down
                body = {"status": "rejected", "queued": False, "reason": refusal}
                if refusal == "agent_not_found":
                    body["target"] = route.target
                if refusal == "queue_saturated":
                    body["queue_max"] = self._queue_max
                body["key"] = m.key
                status = 503 if refusal in ("queue_saturated", "channel_stopped") else 404
                return status, body

            # A reply was ACCEPTED: the wait for this key ends here (D3). Only here, after
            # admission: until 10/08 the wait was cancelled before _inject(), and a reply
            # refused for saturation (503) erased the wait -- the agent got neither the
            # reply nor the no_reply. Found in the 10/08 review; check_deadline.py (P15).
            self._cancel_waits(m.key)

            # 202 is semantically correct: the message was accepted and enqueued, but
            # the BDI agent will process it asynchronously — mirroring JADE's ACC and
            # JaCaMo-Web's asynchronous inbox.
            return 202, {
                "status":   "accepted",
                "queued":   True,
                "profile":  profile.name,
                "priority": m.priority,
            }
        except Exception as exc:
            self.print(f"Error processing {path}: {exc}")
            self.boundary_log.discard("inbound", "processing_failure",
                                      f"route={path} {exc}", crossing=crossing)
            return 500, {"error": str(exc)}

    # ------------------------------------------------------------------
    # Internal HTTP server
    # ------------------------------------------------------------------

    def _start_http_server(self) -> None:
        """Starts the aiohttp server on the asyncio event loop and waits until it listens.

        Raises whatever the start raised (a busy port is an ``OSError``).
        """
        asyncio.run_coroutine_threadsafe(
            self._run_aiohttp_server(),
            self._loop
        ).result(timeout=10)

    async def _run_aiohttp_server(self) -> None:
        """Runs the aiohttp HTTP server inside the asyncio event loop.

        Handles all incoming requests concurrently within the same event loop that
        processes the outbound notify() calls, removing the need for extra threads.

        Routes:
            POST /<registered-path>  Receives and dispatches a message.
            GET  /info               Returns the channel state as JSON.
        """
        channel = self
        # Caps the inbound payload at 1 MB to avoid memory exhaustion from
        # unexpectedly large messages.
        app     = web.Application(client_max_size=MAX_BODY_BYTES)

        async def handle_post(request: web.Request) -> web.Response:
            """Thin aiohttp adapter: authenticates, reads the JSON and delegates.

            Everything that belongs to the BOUNDARY (picking the profile, mapping to
            BDI, logging, enqueueing) lives in ``ExternalChannel._receive``, which is
            transport-independent. That is what lets a non-HTTP transport deliver
            messages to this same boundary.
            """
            path = request.path

            # Bearer token authentication — applied only when api_key is configured;
            # ignored entirely in open mode (the default). It lives HERE, and not in
            # _receive: it is a guarantee of the HTTP transport, and each transport
            # answers for its own.
            #
            # This adapter's two refusals happen before _receive, so the crossing is
            # born here, so that raw, discard and response come out linked.
            crossing = channel.boundary_log.new_crossing("I")

            def refuse(status: int, body: dict) -> web.Response:
                channel.boundary_log.response(crossing, path, status, body)
                return web.json_response(body, status=status)

            if channel._api_key is not None:
                auth = request.headers.get("Authorization", "")
                if auth != f"Bearer {channel._api_key}":
                    # Without the token the body is not even read: the detailed log
                    # does not keep the content of whoever did not authenticate to the
                    # channel.
                    channel.boundary_log.discard("inbound", "invalid_channel_token",
                                                 f"route={path}", crossing=crossing)
                    return refuse(
                        401, {"error": "Unauthorized - invalid or missing Bearer token."})
            # Reads the bytes, then the text, then the JSON, refusing with a record at each
            # step. Until 10/08 only invalid JSON was caught here: a body over the limit
            # got aiohttp's 413, a body that was not valid text and a JSON nested deeper
            # than the parser goes (RecursionError) got a bare 500 -- three refusals with
            # nothing in the boundary log (10/08 review, items 5 and 7; P13).
            try:
                raw_body = await request.read()
            except web.HTTPRequestEntityTooLarge:
                channel.boundary_log.discard("inbound", "body_too_large",
                                             f"route={path} limit={MAX_BODY_BYTES}",
                                             crossing=crossing)
                return refuse(413, {"error": f"Request body larger than "
                                             f"{MAX_BODY_BYTES} bytes."})
            # The text keeps the charset the sender declares (UTF-8 by default), as
            # request.text() did.
            charset = request.charset or "utf-8"
            try:
                text = raw_body.decode(charset)
            except (UnicodeDecodeError, LookupError) as exc:
                channel.boundary_log.raw(crossing, path,
                                         raw_body.decode("utf-8", errors="replace"))
                channel.boundary_log.discard("inbound", "invalid_encoding",
                                             f"route={path} charset={charset} {exc}",
                                             crossing=crossing)
                return refuse(400, {"error": f"The request body is not valid "
                                             f"{charset} text."})
            # Reads the text before parsing the JSON: if it is invalid, the detailed log
            # still keeps what arrived.
            try:
                payload = json.loads(text)
            except (ValueError, RecursionError) as exc:   # JSONDecodeError is a ValueError
                channel.boundary_log.raw(crossing, path, text)
                channel.boundary_log.discard("inbound", "invalid_json",
                                             f"route={path} {type(exc).__name__}: "
                                             f"{str(exc)[:200]}", crossing=crossing)
                return refuse(400, {"error": f"Invalid JSON: {str(exc)[:200]}"})

            status, body = channel._receive(path, payload, crossing)
            return web.json_response(body, status=status)


        async def handle_get(request: web.Request) -> web.Response:
            """Returns the current channel state for inspection."""
            return web.json_response({
                "channel":            channel.my_name,
                "port":               channel._port,
                "routes":             list(channel._routes.keys()),
                "connected_agents":   list(channel._agents.keys()),
                "fipa_performatives": sorted(FIPA_PERFORMATIVES),
                "priority_levels":    FIPA_PRIORITIES,
                "queue_size":         channel._delivery_queue.qsize(),
                "queue_max":          channel._queue_max,
                "queue_metrics":      dict(channel._queue_metrics),
            })

        app.router.add_post("/{path_info:.*}", handle_post)
        app.router.add_get("/info",            handle_get)

        runner = web.AppRunner(app)
        await runner.setup()
        # exp2_nativo (S1): bind to the configured address only. On Windows a port held on
        # 0.0.0.0 does not stop a bind to 127.0.0.1 (the more specific one wins), and vice
        # versa -- so a busy port would go unnoticed and the channel's port could be taken
        # by another process. Probe the wildcard exclusively (busy -> OSError naming the
        # port, as before) and then bind with SO_EXCLUSIVEADDRUSE.
        import sys as _sys
        if _sys.platform == "win32":
            import socket as _socket
            probe = _socket.socket()
            try:
                probe.setsockopt(_socket.SOL_SOCKET, _socket.SO_EXCLUSIVEADDRUSE, 1)
                probe.bind(("0.0.0.0", channel._port))
            except OSError as exc:
                await runner.cleanup()
                raise OSError(exc.errno, f"port {channel._port} is already in use: {exc}") from exc
            finally:
                probe.close()
            sock = _socket.socket()
            sock.setsockopt(_socket.SOL_SOCKET, _socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                sock.bind((channel._bind, channel._port))
            except OSError as exc:
                sock.close()
                await runner.cleanup()
                raise OSError(exc.errno, f"port {channel._port} is already in use: {exc}") from exc
            sock.listen(128)
            site = web.SockSite(runner, sock)
        else:
            site = web.TCPSite(runner, channel._bind, channel._port)
        try:
            await site.start()
        except BaseException:
            await runner.cleanup()          # nothing of a failed start stays behind
            raise
        channel._runner = runner
        # Creates the persistent outbound session as soon as the event loop is
        # running — ClientSession must be created inside an async context.
        channel._session = aiohttp.ClientSession()
        self.print(f"HTTP server started at http://{channel._bind}:{channel._port}")

    # ------------------------------------------------------------------
    # Delivery queue worker
    # ------------------------------------------------------------------

    def _start_worker(self) -> None:
        """Starts the daemon thread that drains the delivery queue."""
        self._worker_thread = threading.Thread(
            target=self._worker,
            daemon=True,
            name=f"ExternalChannel-{self.my_name}-Worker"
        )
        self._worker_thread.start()

    def _worker(self) -> None:
        """Consumes the delivery queue and injects the messages into the agents.

        Runs in its own daemon thread. Messages are delivered in ARRIVAL ORDER,
        whatever the declared priority — the boundary carries, it does not reorder
        (see the queue in ``__init__``).

        ``agent.add()`` is called directly — MASPY's BDI cycle already manages its own
        ``update_lock`` internally; acquiring it from an external thread causes a
        deadlock, since the cycle holds the lock during ``_perception()`` and
        ``_mail()``. The GIL and the ``Queue``'s internal lock provide enough
        protection for the list operations inside ``add()``.

        Exits cleanly when ``_worker_stop`` is set. Nothing a delivery does can end it:
        each failure becomes a record and the next message is processed (10/08 review,
        item 3; check_outcomes.py, P16).
        """
        while not self._worker_stop.is_set():
            # Watches the deadlines (D3) on every round, not only when the queue
            # empties: under continuous traffic get() never times out, and the check
            # would be postponed precisely when more messages are in play.
            try:
                self._check_deadlines()
            except Exception as exc:        # each notice is already guarded; last resort
                self.print(f"[deadline] check failed: {exc}")
            try:
                # A short timeout lets the loop check _worker_stop periodically
                # without busy-waiting.
                item = self._delivery_queue.get(timeout=0.1)
            except queue.Empty:
                continue  # normal timeout — re-check the stop flag
            try:
                self._deliver(item)
            except Exception as exc:        # _deliver records per recipient; last resort
                self.print(f"[queue] Worker error: {exc}")
                self.boundary_log.discard("queue", "delivery_failure",
                                          f"{type(exc).__name__}: {exc}",
                                          crossing=item[6])
                self._count("delivery_failed")
            finally:
                self._delivery_queue.task_done()

    def _deliver(self, item: tuple) -> None:
        """Delivers one message to its recipient(s), with ONE record per recipient.

        A recipient that is gone or whose ``add()`` raises gets a ``discard``; the others
        still receive. Until 10/08 an exception in ``add()`` left the message with only
        its ``inbound`` record, and a broadcast iterated over the live dict of agents, so
        an agent connecting in the middle of it stopped the delivery to the rest, with
        nothing recorded; a broadcast was logged as one delivery to "(all: N)" and never
        counted (10/08 review, items 2, 3, 6 and 12).
        """
        (seq, priority, agent_key, data, arrival, key, crossing) = item
        priority_label = FIPA_PRIORITIES.get(priority, "?")
        latency_ms = (time.perf_counter() - arrival) * 1000.0

        # A snapshot: connecting or disconnecting an agent meanwhile does not break it.
        recipients = [agent_key] if agent_key else list(self._agents)
        if not recipients:
            self.boundary_log.discard("queue", "no_agents_connected", f"key={key}",
                                      crossing=crossing)
            self._count("delivery_failed")
            return

        failures = 0
        for name in recipients:
            agent = self._agents.get(name)
            if agent is None:
                self.print(f"[queue] Agent '{name}' not found in channel.")
                self.boundary_log.discard("queue", "agent_not_found", str(name),
                                          crossing=crossing)
                failures += 1
                continue
            try:
                agent.add(data)
            except Exception as exc:
                self.print(f"[queue] Delivery to '{name}' failed: {exc}")
                self.boundary_log.discard("queue", "delivery_failure",
                                          f"agent={name} {type(exc).__name__}: {exc}",
                                          crossing=crossing)
                failures += 1
                continue
            self.print(f"[queue p{priority}/{priority_label}] Injected into '{name}': {data}")
            self.boundary_log.delivery(name, data, priority, latency_ms, key, crossing)
        self._count("delivered" if failures == 0 else "delivery_failed")

    def _count(self, metric: str, n: int = 1) -> None:
        with self._metrics_lock:
            self._queue_metrics[metric] += n

    def _inject(
        self,
        data:     "Belief | Goal",
        target:   Optional[str],
        priority: int = 1,
        key:      Optional[str] = None,
        crossing: Optional[str] = None,
    ) -> Optional[str]:
        """Enqueues a Belief or Goal for delivery by the worker thread.

        Returns ``None`` if the message was accepted, or the REASON it was not:
        ``"agent_not_found"`` (the route names an agent this channel does not have),
        ``"no_agents_connected"`` (a broadcast with nobody to receive it),
        ``"queue_saturated"`` or ``"channel_stopped"``, each already logged as a
        discard. The caller turns the reason into 404 or 503 instead of
        202 -- each is a fact the sender needs to know, not a silence (see the queue
        comment in ``__init__``). Until 10/08 this returned False in both cases and the
        caller answered every False with 503 ``queue_saturated``: a route to a missing
        agent, with an empty queue, was reported as saturation and left no discard in
        the log (10/08 review; check_refusal_log.py, P13).

        This method is called from inside the asyncio event loop and is safe to use
        across threads because the ``Queue`` is internally lock-protected.

        Parameters
        ----------
        data : Belief or Goal
            The BDI data structure to inject.
        target : str or None
            Name of the target agent. If None, the message is broadcast to every agent
            connected to this channel. The lookup tries an exact key match first; if
            none is found, it searches by name prefix (e.g. "vehicle" matches
            "vehicle_1", "vehicle_2" etc.) and delivers to the single match. This
            avoids silently losing messages when the caller uses the base name without
            MASPY's numeric suffix.
        priority : int, optional
            Declared priority (0=urgent, 1=normal, 2=low). Default 1.
        """
        sequence  = next(self._sequence)
        agent_key = None

        if target:
            agent_key = self._resolve_agent_key(target)
            if agent_key is None:
                self.print(
                    f"[inject] No agent matching '{target}' found in channel "
                    f"(connected: {list(self._agents.keys())})."
                )
                self.boundary_log.discard(
                    "inbound", "agent_not_found",
                    f"target={target} key={key}", crossing=crossing,
                )
                return "agent_not_found"
        elif not self._agents:
            # A broadcast with nobody connected: until 10/08 it was accepted (202) and
            # logged as delivered to "(all: 0)" -- an outcome that said nothing happened
            # while claiming delivery. Refused like a missing agent (10/08 review).
            self.print("[inject] Broadcast with no agent connected to the channel.")
            self.boundary_log.discard("inbound", "no_agents_connected", f"key={key}",
                                      crossing=crossing)
            return "no_agents_connected"
        else:
            # Explicit broadcast warning — helps the developer spot accidental fan-out
            # when a specific target was intended.
            self.print(
                f"[inject] Broadcasting to all {len(self._agents)} "
                f"connected agent(s): {list(self._agents.keys())}."
            )

        # The arrival perf_counter travels with the item so that delivery can measure
        # how long the structure spent INSIDE the boundary (queue + worker) — that is
        # the injection latency, which Chapter 5 needs to measure without external
        # instrumentation. `sequence` comes first to make it explicit that the order is
        # arrival order; the tuple is never compared, because the queue is FIFO.
        #
        # Checked and enqueued under the lock stop() takes to set `_stopped`: what gets
        # in before is in the queue when stop() drains it, what comes after is refused
        # here. No message accepted with 202 is left without an outcome (P16).
        with self._state_lock:
            if self._stopped:
                refusal = "channel_stopped"
            else:
                try:
                    self._delivery_queue.put_nowait(
                        (sequence, priority, agent_key, data, time.perf_counter(), key,
                         crossing)
                    )
                    refusal = None
                    with self._metrics_lock:
                        self._queue_metrics["enqueued"] += 1
                        size = self._delivery_queue.qsize()
                        if size > self._queue_metrics["peak"]:
                            self._queue_metrics["peak"] = size
                except queue.Full:
                    refusal = "queue_saturated"

        if refusal == "channel_stopped":
            self.print(f"[queue] channel stopped - rejecting: {data}")
            self.boundary_log.discard("inbound", "channel_stopped", f"key={key}",
                                      crossing=crossing)
        elif refusal == "queue_saturated":
            # Saturation: the boundary declares it, it does not swallow it. The sender
            # gets 503 and the event goes into the log with its reason and domain key —
            # the same discipline as the outbound discard.
            self._count("rejected_saturation")
            self.print(
                f"[queue] SATURATED ({self._queue_max} items) - rejecting: {data}"
            )
            self.boundary_log.discard(
                "queue", "queue_saturated",
                f"limit={self._queue_max} key={key}",
                crossing=crossing,
            )
        return refusal

    def _resolve_agent_key(self, target: str) -> Optional[str]:
        """Resolves a target name to an actual key in ``self._agents``.

        Resolution order:
        1. Exact match — ``target`` already is a valid key.
        2. Suffix — ``target + "_1"`` covers MASPY's common convention in which
           ``Agent("name")`` is registered as ``name_1``.
        3. Prefix search — collects every key whose base name equals ``target``
           (e.g. "vehicle" matches "vehicle_1", "vehicle_2"). Returns the single match
           or raises ``ValueError`` if there are several candidates — mirroring
           JADE's strict AID resolution, which rejects ambiguous identifiers.

        Returns ``None`` if no match is found.

        Parameters
        ----------
        target : str
            Agent name as given by the route or the caller.

        Returns
        -------
        str or None
            The matching key in ``self._agents``, or None.

        Raises
        ------
        ValueError
            If ``target`` matches more than one agent by prefix, forcing the caller to
            use an unambiguous name.
        """
        # 1. Exact match
        if target in self._agents:
            return target

        # 2. Appends MASPY's default numeric suffix
        candidate = f"{target}_1"
        if candidate in self._agents:
            return candidate

        # 3. Prefix search — strict: raises on ambiguity
        matches = [
            key for key in self._agents
            if ("_".join(key.split("_")[:-1]) if "_" in key else key) == target
        ]

        if len(matches) == 1:
            return matches[0]

        if len(matches) > 1:
            raise ValueError(
                f"Ambiguous target '{target}': matches multiple agents "
                f"{matches}. Use an unambiguous name."
            )

        return None

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def alias(self, wire_name: str, logical_name: str) -> "ExternalChannel":
        """Shows ``wire_name`` as ``logical_name`` (I1).

        The same participant arrives with a name that depends on the transport -- an XMPP
        JID, a JADE AID, a Jason agent name. The alias gives it one name in the boundary log
        and in the source of the beliefs it produces. Provenance is still decided on the
        wire name, before the alias, so an alias never turns a message into a trusted one.
        """
        self._aliases[str(wire_name)] = str(logical_name)
        self.boundary_log.lifecycle("alias", {"wire": str(wire_name), "logical": str(logical_name)})
        return self

    def route_for(self, metadata: dict) -> Optional[str]:
        """The route a path-less transport should deliver to (A1): the first registered
        route whose ``match`` is contained in ``metadata``, or None."""
        for path, r in self._routes.items():
            if r.match and all(metadata.get(k) == v for k, v in r.match.items()):
                return path
        return None

    def attach(self, transport: "Transport") -> "ExternalChannel":
        """Adds a SECOND way in and out, next to the one chosen in create().

        Added in exp2_nativo (10/11/2026). create() picks the one transport the channel
        receives by; reaching SPADE through its own XMPP needs XMPP *and* the HTTP server
        that JaCaMo and JADE post to. The attached transport is started now, answers the
        outbound addresses it ``handles()`` (``transport_for``), delivers inbound into
        ``_receive`` like any other, and is stopped by ``stop()``.
        """
        TRANSPORTS[transport.name] = transport
        self._extra_transports.append(transport)
        transport.start(self)
        self.boundary_log.lifecycle("transport_attached", {"transport": transport.name})
        self.print(f"Transport attached: {transport.name}")
        return self

    def stop(self) -> None:
        """Shuts the channel down and settles everything that was still open.

        The contract (10/08 review, item 4; check_outcomes.py P16, check_lifecycle.py
        P17), in this order:

        1. From here on nothing gets in or goes out: an inbound message is refused with
           503 ``channel_stopped``, a send with a ``channel_stopped`` discard, and no new
           reply wait is registered. The in-memory transport unregisters the channel.
        2. The worker stops; what it is delivering finishes.
        3. HTTP sends in flight get up to ``STOP_GRACE_S`` seconds to finish; the rest
           are cancelled and logged as failed with ``channel_stopped``.
        4. The HTTP server and the outbound session are closed, releasing the port.
        5. Each message still in the queue -- accepted with 202, not delivered -- is
           logged as a ``channel_stopped`` discard, and each reply wait as
           ``deadline_abandoned``.
        6. The ``stop`` lifecycle event (detailed level) closes the log, the asyncio loop
           is stopped and closed, and the channel's name is released, so that
           ``create()`` with it builds a NEW channel.

        Calling it again does nothing. Until 10/08 the pending messages and the waits
        were dropped with no record, a send after stop() left a future that never
        completed, the loop was never closed, and ``create()`` with the same name handed
        back the stopped channel, whose port no longer opened.
        """
        with self._state_lock:
            if self._stopped:
                return
            self._stopped = True
        # The transport undoes what it did on start: the in-memory one unregisters itself
        # so nobody keeps addressing a dead channel; HTTP closes its server in step 4.
        self._transport.stop(self)
        for extra in self._extra_transports:      # exp2_nativo: attached transports
            try:
                extra.stop(self)
            except Exception as exc:
                self.print(f"stopping transport {extra.name}: {exc}")

        # 2. the worker
        self._worker_stop.set()
        worker = getattr(self, "_worker_thread", None)
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=5)

        # 3. sends in flight
        inflight = dict(self._inflight)
        if inflight:
            concurrent.futures.wait(list(inflight), timeout=STOP_GRACE_S)
        for future, (url, crossing) in inflight.items():
            if not future.done() and future.cancel():
                self.boundary_log.send_result(url, "failure", "channel_stopped", crossing)

        # 4. HTTP server and outbound session. Waits for the cleanup so that the port is
        # released before we return.
        async def _async_stop() -> None:
            if self._session is not None and not self._session.closed:
                await self._session.close()
            if self._runner is not None:
                await self._runner.cleanup()

        if self._loop.is_running():
            future = asyncio.run_coroutine_threadsafe(_async_stop(), self._loop)
            try:
                future.result(timeout=5)
            except Exception as exc:
                self.print(f"Warning during HTTP cleanup: {exc}")

        # 5. what was accepted and never delivered, and the waits nobody will watch
        pending = 0
        while True:
            try:
                item = self._delivery_queue.get_nowait()
            except queue.Empty:
                break
            self.boundary_log.discard("queue", "channel_stopped", f"key={item[5]}",
                                      crossing=item[6])
            self._delivery_queue.task_done()
            pending += 1
        self._count("discarded_on_stop", pending)
        with self._awaited_lock:
            abandoned = list(self._awaited.items())
            self._awaited.clear()
        for (key, destination_name), data in abandoned:
            self.boundary_log.deadline_abandoned(key, destination_name, data["url"])

        # 6. the record of the shutdown, the loop, the name
        with self._metrics_lock:
            metrics = dict(self._queue_metrics)
        self.boundary_log.lifecycle("stop", {"queue": metrics, "pending": pending,
                                             "abandoned_waits": len(abandoned)})
        self._close_loop()
        from maspy.communication import CommsMultiton
        with CommsMultiton._lock:
            if CommsMultiton._instances.get(self.my_name) is self:
                del CommsMultiton._instances[self.my_name]

        self.print("ExternalChannel stopped.")

    def _close_loop(self) -> None:
        """Stops and closes the asyncio loop, and waits for its thread to end."""
        if self._loop.is_closed():
            return
        self._loop.call_soon_threadsafe(self._loop.stop)
        if self._loop_thread is not threading.current_thread():
            self._loop_thread.join(timeout=5)
        if not self._loop.is_running():
            self._loop.close()
