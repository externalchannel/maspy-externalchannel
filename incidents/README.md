# Incident scenario — MASPY with JaCaMo, SPADE and JADE

Incident coordination at a power utility. A MASPY coordinator receives calls, asks the work order
system (JaCaMo) for authorization, dispatches the standby field team (SPADE) or, when the team
cannot take the job, contracts a provider through Contract Net (JADE). Free-text calls are
structured by Gemini.

Each platform talks to the boundary through its own mechanism:

| Platform | Mechanism |
|---|---|
| JaCaMo | a plain Jason `.send(URL, tell, ...)` through jacamo-rest |
| SPADE | XMPP messaging (`spade:x:metadata` form), through the XMPP server SPADE embeds |
| JADE | FIPA HTTP-MTP with mutual TLS (`IncidentProvider` is a plain `ContractNetResponder`) |

## Folders

| Folder | Contents |
|---|---|
| `Maspy/` | the ExternalChannel (`external_channel.py`), its transports (`fipa_mtp_transport.py`, `xmpp_transport.py`), the coordinator (`incident_coordinator.py`), the input windows, the validator (`validate.py`) and its batteries (`check_*.py`) |
| `Spade/` | the field team (`field_team.py`) |
| `Jade/` | the provider (`src/power_grid/IncidentProvider.java`) and the JADE library |
| `JacamoWeb/` | jacamo-web, with the work order application in `examples/incidents/` |
| `scripts/` | the six window launchers used by `start_demo.bat` |
| `security/` | `setup_mtp_tls.py`, which creates the TLS identities |
| `docs/` | series protocol and its registration, replacement criterion, evidence |

## Installation

```bash
pip install -r requirements.txt
```

Read the header of `requirements.txt` first: on PyPI, `maspy` is an unrelated library; the BDI
framework is `maspy-ml`.

For the full demonstration only:

- JDK 17 (JaCaMo and JADE);
- `GEMINI_API_KEY` in `Maspy/.env` (one line: `GEMINI_API_KEY=your-key-here`), for free-text calls;
- TLS identities for the HTTP-MTP: `python security/setup_mtp_tls.py` (the launchers also run it).
  Certificates go to `~/.maspy/mtp_ca` and JADE's keystores to `Jade/tls`; no secret is written in
  the code or in the repository.

## Running

### Validation of the properties — nothing needs to be up

```bash
cd Maspy
python validate.py P1 P3 P4 P5 P9 P10 P11 P13 P14 P15 P16 P17 P18   # properties of the channel
python validate.py                                                  # all, including P2, P7, P8
```

P7 calls Gemini. `python mutate_native_transports.py` breaks the transports one defect at a time and
checks that the batteries catch each one.

### What this machine can run

```bash
python Maspy/check_environment.py
```

### Full demonstration

Double-click [`start_demo.bat`](start_demo.bat). It opens six windows (1 JaCaMo, 2 JADE,
3 coordinator, 4 call input, 5 SPADE team, 6 staff roster) and shows the script:

1. in window 4, any call: denied, because there is no qualified electrician on shift;
2. in window 6, `electrician`: puts the qualified electrician on shift, and JaCaMo authorizes the
   pending call on its own;
3. in window 4, `pair`: two calls in sequence; one goes to the SPADE team, the other is refused
   because the team is busy and is contracted in JADE.

Without windows: `python live_full.py [tag]`.

### Series of runs

[`docs/series-protocol.md`](docs/series-protocol.md) defines the series of ten full runs (conditions,
script, criteria); [`docs/REGISTRO.md`](docs/REGISTRO.md) records its registration. `Maspy/series_run.py`
runs one attempt and archives its records; `Maspy/series_analysis.py` analyses them.

## Security

Mutual TLS on the HTTP-MTP: JADE's certificate is trusted for `provider@jade`, so its messages are
`transport_authenticated`, and the `/jade/*` routes require that. The channel, its ACC and JADE
listen on 127.0.0.1; the ACC limits the body size; the CA's private key is deleted once the
identities are issued; JADE's keystore passwords are read from a file outside the repository.

Declared limitations: SPADE's embedded XMPP server cannot be authenticated (its keys ship with the
pyjabber package) and also listens on the machine's network address; jacamo-rest (8080) and
CArtAgO (3273) listen on the network without authentication.

## License

MIT for the files written for this project — see [`LICENSE`](../LICENSE). jacamo-web and JADE keep
their own terms — see [`THIRD_PARTY_NOTICES.md`](../THIRD_PARTY_NOTICES.md).
