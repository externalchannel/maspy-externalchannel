# Framework integrity check, 2026-11-14

`python Maspy/check_maspy_integrity.py` was run on 2026-11-14 at 15:09 -0300. Its verdict is
**INTACT**: the 22 files of the installed `maspy-ml` 2026.5.13 that have a digest in the
installation manifest (RECORD) all match it, and none diverges. The 15 entries without a digest
are RECORD itself, INSTALLER and `.pyc` files (`check-maspy-integrity.txt`).

This is the same installation, Python 3.13.2 at
`%LOCALAPPDATA%/Programs/Python/Python313`, on which the native version ran:

- the official series of revision 2, on 2026-11-13 (`../series-20261113/`);
- the experiment 3 validation, on 2026-11-14 (`../../../../experimento3/evidence/validation-20261114/`).

The checker (sha256 `8aff32de1910a4c831b9d3d40371b3769347386dacdb6eb293d8ad3c3078a6e3`) is
byte-identical to the one in the qualification repository. Its result matches the qualification
check of 2026-10-09 line by line: 22 with a digest, 22 matching, none diverging, 15 without a
digest.

## Files checked

These are the 22 files with a digest:

- `maspy/__init__.py`, `admin.py`, `agent.py`, `communication.py`, `environment.py`, `error.py`,
  `logger.py`, `logger_config.json`, `py.typed`, `ttt.py`, `utils.py`;
- `maspy/learning/__init__.py`, `core.py`, `ml_utils.py`, `modelling.py`, `py.typed`, `space.py`;
- `maspy_ml-2026.5.13.dist-info/INSTALLER`, `METADATA`, `REQUESTED`, `WHEEL`, `top_level.txt`.

## What the check covers and what it does not

The check covers the files on disk only. Code that changed the framework while running, by
reassigning its classes or functions, would not show up in RECORD.

To cover that case, the native code was searched (`experimento2/Maspy`, excluding the
checkers, and `experimento3`) for `setattr` and for assignments to attributes of `maspy`,
`Admin`, `Channel`, `Agent`, `Belief` or `Goal`. None was found.

The series instrumentation does intercept a framework method, so it is declared here. Only when
the `PLAN_TRACE` environment variable is set, that is, in the series and pilots,
`plan_trace.install()` (`Maspy/plan_trace.py:81`) replaces `_run_plan` on the scenario's
subclass `IncidentCoordinator`. The replacement writes one line when a plan starts, then calls
the inherited method unchanged.

The `Agent` class of MASPY is not changed, and the ExternalChannel does not take part. The
replacement is scenario measurement instrumentation, not part of the component. It is still a
runtime override of a method the framework treats as internal.

The channel touches the framework's private state in one place. On `stop()`, it removes its own
entry from the `CommsMultiton._instances` registry, under `CommsMultiton._lock`, so that a new
channel can take the same name. The qualification version does the same. No framework code is
changed by this, but it depends on the private attributes of `maspy/communication.py`.
