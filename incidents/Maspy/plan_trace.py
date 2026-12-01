# -*- coding: utf-8 -*-
"""
plan_trace.py
=============
Plan trace of the incident coordinator, for the series of ten full runs
(docs/series-protocol.md, section 7.1).

WHY IT EXISTS. The boundary log links a message to the structure delivered to the agent
(`inbound` and `delivery` share the crossing `I<n>`), but it ends there: the boundary does not
see which plan the structure fired. The coordinator's console does not close the gap either: it
has no timestamps, and some plans speak only the first time (the field team's availability is
re-announced every 30 s and MASPY fires the plan on every `add`, but the plan prints only
news). Without a record of its own, the link message -> structure -> plan would be "not
verifiable" for most deliveries.

It also records, for every Gemini call, the model that answered. The adapter prints the model
only when it falls back, so a run where the preferred model answered every call left no record
of which model that was.

WHAT IT DOES. `install()` wraps two things, without touching the agent class nor the plans:

  - `Agent._run_plan` of the coordinator class: MASPY runs every plan body through it, so one
    line is written when a plan STARTS — plan name, trigger (change, Belief/Goal, name,
    values, source), agent. Then the original runs, unchanged;
  - `structure_incident` in the coordinator's module: one line per call, with the model that
    answered (`gemini_adapter.LAST_MODEL`), the latency, the fields that decide the path, or
    the error.

It is OFF unless the environment variable PLAN_TRACE names the output file. It is scenario
instrumentation: the ExternalChannel does not know it exists, and the class body measured by
P1 (measure_coupling.py) is not changed.

The values are serialized exactly as the boundary log serializes them (`json.dumps(...,
default=str)` of `structure.values`), so that a delivered structure and the trigger of the
plan it fired can be compared field by field.
"""

import json
import threading
import time
from datetime import datetime, timezone

import gemini_adapter

_lock = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _write(path: str, record: dict) -> None:
    line = json.dumps(record, ensure_ascii=False, default=str)
    # Opened per line, like the boundary log: a run stopped by force keeps every line written.
    with _lock, open(path, "a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def install(agent_class, module_globals: dict, path: str) -> None:
    """Wraps the plan execution of `agent_class` and the Gemini call in `module_globals`."""
    original_run_plan = agent_class._run_plan

    def _run_plan(self, intention, instant_flag=False):
        try:
            data = intention.event.data
            _write(path, {
                "ts": _now(),
                "kind": "plan",
                "agent": self.my_name,
                "plan": intention.plan.body.__name__,
                "change": intention.event.change.name,
                "structure": type(data).__name__,
                "name": getattr(data, "name", None),
                "values": getattr(data, "values", None),
                "source": getattr(data, "source", None),
            })
        except Exception as exc:            # the trace never stops a plan
            _write(path, {"ts": _now(), "kind": "trace_error", "error": repr(exc)})
        return original_run_plan(self, intention, instant_flag)

    agent_class._run_plan = _run_plan

    original_structure = module_globals["structure_incident"]

    def structure_incident(free_text: str) -> dict:
        start = time.perf_counter()
        try:
            result = original_structure(free_text)
        except Exception as exc:
            _write(path, {
                "ts": _now(), "kind": "llm", "text": free_text, "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
                "tries": list(gemini_adapter.LAST_TRIES),
                "latency_ms": round((time.perf_counter() - start) * 1000.0),
            })
            raise
        _write(path, {
            "ts": _now(), "kind": "llm", "text": free_text, "ok": True,
            "model": gemini_adapter.LAST_MODEL,
            "attempts": gemini_adapter.LAST_ATTEMPTS,
            "tries": list(gemini_adapter.LAST_TRIES),
            "latency_ms": round((time.perf_counter() - start) * 1000.0),
            "is_incident": result.get("is_incident") if isinstance(result, dict) else None,
            "type": result.get("type") if isinstance(result, dict) else None,
            "location": result.get("location") if isinstance(result, dict) else None,
            "urgency": result.get("urgency") if isinstance(result, dict) else None,
        })
        return result

    module_globals["structure_incident"] = structure_incident
    _write(path, {"ts": _now(), "kind": "installed", "agent_class": agent_class.__name__})
