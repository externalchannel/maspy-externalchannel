# ExternalChannel Monitor

A read-only web page that shows what crossed the MASPY boundary, message by message: the MASPY
processes and their agents, each channel's routes and destinations, the topology with message
counts, and every crossing, with refusals, failures and deadlines highlighted.

## Archived run

Open `index.html` in Chrome or Edge and choose **Open run folder**:

| Scenario | Folder |
|---|---|
| Incidents | `incidents/docs/evidence/series-<date>/run-NN/` |
| Intersection | `intersection/evidence/validation-<date>/` |

The files stay in the browser; nothing is uploaded. Styling comes from the Tailwind CDN; without
internet the page works unstyled.

## Live mode

Start the monitor before the scenario, pointed at the folder where the scenario writes its logs:

```
python monitor/monitor.py --newest intersection/logs     # intersection demo
python monitor/monitor.py --newest incidents/logs        # incident demo
python monitor/monitor.py --watch  <run folder>          # one fixed folder
```

Then open http://127.0.0.1:8770/. With `--newest`, the monitor follows the newest run folder. The
**Channels right now** panel polls each channel's `GET /info` every second.

`monitor.py` uses only the standard library, listens on 127.0.0.1 only, answers only its own paths
(`/`, `/app.js`, `/api/status`, `/api/events`) and reads only the run's log files. Do not run it
during an official series: it adds load to the same machine.
