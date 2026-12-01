# Intersection scenario — MASPY with MASPY

Two MASPY systems, each in its own process, with its own `Admin` and memory, cooperate across the
boundary. Both use the same ExternalChannel, imported from `../incidents/Maspy`; there is no copy
of it here.

Vehicles ask the traffic light for passage, stating their axis (NS or EW); the traffic light
releases whoever is on green and holds the others. An intruder claims to be the traffic light.

| Process | MASPY system | Agents | Port |
|---|---|---|---|
| `control.py` | `control` | the traffic light | 9700 |
| `fleet.py` | `fleet` | six vehicles | 9710 |
| `intruder.py` | claims to be `control` | a fake traffic light, without the secret | 9720 |

Messages between the systems carry an HMAC-SHA256 signature computed with a shared secret; the
fleet's routes accept only verified provenance.

## Requirements

```bash
pip install -r requirements.txt
```

The `incidents/` folder must be next to this one: [`shared_channel.py`](shared_channel.py) imports
the ExternalChannel from `../incidents/Maspy`. No Java, no external platform, no API key.

## Validation

```bash
python validate.py
```

About 30 seconds. It starts the three processes, reads the boundary logs of both systems and
checks nine properties:

| | |
|---|---|
| **E1** | the channel is the one in `incidents`, and there is no copy here (path and SHA-256 are printed) |
| **E2** | no protocol identifier inside the agents |
| **E3** | every vehicle crossed, released by the real traffic light |
| **E4** | no instant with conflicting axes crossing together |
| **E4'** | there was real contention: a phase change and a vehicle held at red |
| **E5** | every message between the systems arrived as `verified` |
| **E5'** | each system identifies the other's senders by the right name |
| **E5''** | the intruder's forged messages were refused (invalid signature) and made nobody cross |
| **E5'''** | its releases with no sender were refused (unverified sender) and made nobody cross |

E4', E5'' and E5''' require that the situation actually happened, so that a property cannot pass
without being exercised. A readable copy of each run is kept in `logs/validate_<stamp>/`.

## Demonstration

```
start_demo.bat
```

Opens one window per process, with the boundary log scrolling live (`[INBOUND ]`, `[OUTBOUND]`,
`[DELIVERY]`, `[DISCARD ]`). It demonstrates; it does not verify — the verdict comes from
`validate.py`. Do not run both at the same time: they use the same ports.

Archived validation: [`evidence/validation-20261114/`](evidence/validation-20261114/).
