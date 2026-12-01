# Automated test suite, full run, 2026-11-15

`python Maspy/validate.py` ran on 2026-11-15 from 21:25:42 to 21:32:00 (-0300), on the registered
version of revision 2. The verdict is **PROTOCOL MET**: all 16 properties passed, P7 included
(`validate-experimento2.txt`).

This is the dated run of the test suite. The earlier run of 2026-11-13 left out P7, because of
rule 2.7 on the day of the series.

## What ran

- **Channel:** `Maspy/external_channel.py`, sha256 `81f6cee5a4d8b66d71bdc8c23042182f1f79d09efec937a07834dbbd4eac5c1a`.
- **Runner:** `Maspy/validate.py`, sha256 `d86fcfbc20276317b90bc45335471705192cdabc6ec1e3587dd33d46221bab93`.
- **Registered files:** before and after the run, the 18 files listed in `docs/REGISTRO.md` matched their registered hashes.
- **Language model:** P7 calls Gemini. The key was read from `Maspy/.env`, as the adapter does, and never printed; the output contains no key.
- **Environment:** the same machine and installation as the series of 2026-11-13. No other run was going on, and no Java or Python process was left behind afterwards.

## Results

| Property | Checks |
|---|---|
| P1 | 2/2 criteria |
| P2 | 25 (5 + 6 + 8 + 6) |
| P3 | 11 |
| P4 | 11 |
| P5 | the P3 and P4 checks |
| P7 | 8 |
| P8 | 8 |
| P9 | 10 |
| P10 | 13 |
| P11 | 8 |
| P13 | 21 |
| P14 | 8 |
| P15 | 13 |
| P16 | 14 |
| P17 | 9 |
| P18 | 28 |

The counts for P1 to P17 are the same as in the qualification run of 2026-10-09. P18 is new: it
covers the native transports (JADE HTTP-MTP and SPADE XMPP).
