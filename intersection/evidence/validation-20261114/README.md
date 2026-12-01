# Experiment 3 validation, 2026-11-14

`python validate.py` was run on 2026-11-14 at 11:21 (local time) on the native version, with no
change to the scenario. Verdict: **ALL OK**, nine of nine properties (`validate-experimento3.txt`).
Its three MASPY processes are live: the traffic light, the six-vehicle fleet and the intruder.
They talk only across the ExternalChannel over HTTP. Nothing uses Java, JaCaMo, SPADE, JADE or
Gemini.

## What ran

- **Channel:** `../experimento2/Maspy/external_channel.py`, sha256 `81f6cee5a4d8b66d71bdc8c23042182f1f79d09efec937a07834dbbd4eac5c1a`.
  It is the same file registered in revision 2 of experiment 2's series protocol
  (`experimento2/docs/REGISTRO.md`), and the one its series of 2026-11-13 ran with. This folder has
  no git, so the report prints the commit as `experimento2@?`; the sha256 identifies the file.
- **Environment:** Python 3.13.2, maspy-ml 2026.5.13, aiohttp 3.13.5. Ports 9700, 9710 and 9720
  were free before the run.
- **Scenario files (sha256):**

| File | SHA-256 |
|---|---|
| `shared_channel.py` | `591c7b3cae698af8b744f8acf0040dbba8461c75ef8ad04c03fa75400ae797d1` |
| `control.py` | `82bf963f19257e482aa212905f3b15cc2ebe6161be809f85b3b1936dee4e73d5` |
| `fleet.py` | `e78565a47875bbc1b9160275130f00cf65a4e50d4d5b99962363d52f2901abc4` |
| `intruder.py` | `b1f6c3891921aee95e161091b7c3d7682c0e46b2534cdac6a2e3b586a2fc7807` |
| `validate.py` | `2042f9f3271f001c5c310339bd9a3bb5b00e46fa7e8db18a03c95f0001f53312` |
| `../experimento2/Maspy/boundary_report.py` | `8579bc9d588c1ec980cd3273d8b39291c29e112eeb27ec3ad9ec6030adf8f951` |

## Results

- **Crossings:** the six vehicles crossed, all released by the real traffic light. There were
  2 phase changes, 5 vehicles waited at red, and no two conflicting axes crossed at the same time.
- **Provenance:** 18 of 18 messages between the systems arrived as `verified`. Each system saw
  the other's senders under the right names.
- **Intruder (signed with the wrong secret):** 36 sends, 24 refusals (`invalid_signature`),
  0 crossings caused. The 24 sends made while the fleet was running were all refused. The other
  12 went out after the fleet process had ended (fleet's last log entry 14:22:01 UTC, intruder's
  last send 14:22:15 UTC), so no process was listening and none could refuse them.
  `validate.py` counts the signed sends from the intruder's own log, whether or not they reached
  the fleet. The qualification runs show the same pattern (36/24, 30/23, 30/22).
- **Anonymous releases (no sender):** 24 that reached the fleet, 24 refusals
  (`unverified_sender`), 0 crossings caused.

## Files

- `log_control.jsonl`, `log_fleet.jsonl`, `log_intruder.jsonl`: the three boundary logs.
- `res_control.json`, `res_fleet.json`, `res_intruder.json`: the result files.
- `boundary_report.txt`: the three logs merged in time order.
- `validate-experimento3.txt`: the console output.
