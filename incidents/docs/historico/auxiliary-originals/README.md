# Original auxiliary files

The evidence READMEs record the SHA-256 of the auxiliary files that produced that evidence:
validators, integrity checker and the intersection scripts. Before publication, the development
history was removed from the comments of these files and the folder names changed (`experimento2`
became `incidents`, `experimento3` became `intersection`). Their code is otherwise the same, so the
published files no longer have the recorded SHA-256.

The files below are the originals, byte for byte, kept so that the recorded digests can be checked.
They use the old folder names and do not run in the published layout.

| File | SHA-256 | Recorded in |
|---|---|---|
| `experimento2/Maspy/validate.py` | `d86fcfbc20276317b90bc45335471705192cdabc6ec1e3587dd33d46221bab93` | `docs/evidence/validation-20261115/README.md` |
| `experimento2/Maspy/check_maspy_integrity.py` | `8aff32de1910a4c831b9d3d40371b3769347386dacdb6eb293d8ad3c3078a6e3` | `docs/evidence/integrity-20261114/README.md` |
| `experimento2/Maspy/boundary_report.py` | `8579bc9d588c1ec980cd3273d8b39291c29e112eeb27ec3ad9ec6030adf8f951` | `intersection/evidence/validation-20261114/README.md` |
| `experimento3/shared_channel.py` | `591c7b3cae698af8b744f8acf0040dbba8461c75ef8ad04c03fa75400ae797d1` | `intersection/evidence/validation-20261114/README.md` |
| `experimento3/control.py` | `82bf963f19257e482aa212905f3b15cc2ebe6161be809f85b3b1936dee4e73d5` | `intersection/evidence/validation-20261114/README.md` |
| `experimento3/fleet.py` | `e78565a47875bbc1b9160275130f00cf65a4e50d4d5b99962363d52f2901abc4` | `intersection/evidence/validation-20261114/README.md` |
| `experimento3/intruder.py` | `b1f6c3891921aee95e161091b7c3d7682c0e46b2534cdac6a2e3b586a2fc7807` | `intersection/evidence/validation-20261114/README.md` |
| `experimento3/validate.py` | `2042f9f3271f001c5c310339bd9a3bb5b00e46fa7e8db18a03c95f0001f53312` | `intersection/evidence/validation-20261114/README.md` |

`boundary_report.py` has one change beyond comments: on 2026-11-18, after this validation, the
summary line of the report was corrected so that messages handed over to the JADE ACC or to the
XMPP server are no longer counted as failures. The entries of the report did not change.
