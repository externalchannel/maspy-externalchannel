# ExternalChannel for MASPY

Artifact of a master's dissertation (PPGCC, UTFPR — Ponta Grossa, Brazil).

The **ExternalChannel** is a specialization of MASPY's `Channel` that lets MASPY agents exchange
messages with agents of other platforms, each through that platform's own mechanism, without
changing the framework and without changing how the agents communicate. Incoming messages become
beliefs or goals in the agents; outgoing messages are converted and sent by the boundary.

## Contents

| Folder | What it is |
|---|---|
| [`incidents/`](incidents/) | Incident scenario (power utility): a MASPY coordinator with JaCaMo (jacamo-rest), SPADE (XMPP) and JADE (FIPA HTTP-MTP). The ExternalChannel is [`incidents/Maspy/external_channel.py`](incidents/Maspy/external_channel.py). |
| [`intersection/`](intersection/) | Intersection scenario: two MASPY systems in separate processes, using the same ExternalChannel, imported from `incidents/Maspy`. |
| [`monitor/`](monitor/) | Optional web page that shows what crossed the boundary, live or from an archived run. |

## Quick start (Python only, no Java, no API key)

```bash
pip install --no-deps -r incidents/requirements-lock.txt   # exact versions of the validated environment
cd incidents/Maspy
python validate.py P1 P3 P4 P5 P9 P10 P11 P13 P14 P15 P16 P17 P18   # properties of the channel
cd ../../intersection
python validate.py                                                  # properties E1 to E5'''
```

## Full demonstrations

- Incident scenario: [`incidents/start_demo.bat`](incidents/start_demo.bat). Needs JDK 17 and a
  Gemini API key; see [`incidents/README.md`](incidents/README.md).
- Intersection scenario: [`intersection/start_demo.bat`](intersection/start_demo.bat). Python only.

## Evaluated version and evidence

- The version evaluated in the dissertation has `incidents/Maspy/external_channel.py` with SHA-256
  `81f6cee5a4d8b66d71bdc8c23042182f1f79d09efec937a07834dbbd4eac5c1a`.
- [`incidents/docs/REGISTRO.md`](incidents/docs/REGISTRO.md) records the SHA-256 of the 18 files of
  the series protocol (scenario, channel, transports and analysis tools). These files are kept
  byte for byte.
- Revision 1 of the series protocol, its registration and the files revision 2 changed are kept
  unchanged in `incidents/docs/historico/`.
- Evidence: `incidents/docs/evidence/` (series of ten full runs, the earlier series of revision 1,
  its pilots, MASPY integrity check, validation of the properties) and `intersection/evidence/`
  (validation of the intersection scenario). In the archived evidence, the Windows account name in
  local paths was replaced by `user`; nothing else was changed.
- The evidence READMEs also record the SHA-256 of auxiliary files (validators, integrity checker,
  intersection scripts). Before publication, the development history was removed from their
  comments and the folder names changed; their code is otherwise the same. The originals, with the
  recorded digests, are in
  [`incidents/docs/historico/auxiliary-originals/`](incidents/docs/historico/auxiliary-originals/).
- Property counts: the test run of 2026-11-15 covers 16 properties (P1 to P18, without P6 and P12;
  its README said 17 until 2026-12-01), and the run of 2026-11-13 cited in `incidents/docs/REGISTRO.md`
  covers 15 (the same without P7), not the 16 written there.

## Folder names in the registered files

The registered files and the archived evidence refer to `incidents/` as `experimento2` and to
`intersection/` as `experimento3`, the names of these folders when the evidence was produced.
Because the registered files are kept byte for byte, the old names remain in them.

## License

MIT for the files written for this project — see [`LICENSE`](LICENSE). Third-party material
(jacamo-web, JADE) keeps its own terms — see [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).
