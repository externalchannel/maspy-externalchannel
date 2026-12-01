"""Live run of the incident scenario with JaCaMo, SPADE and JADE, each on its own transport.

JaCaMo through jacamo-rest, SPADE through XMPP and JADE through its FIPA HTTP-MTP. The MASPY
coordinator decides the JADE proposal. Runs the pair of calls: one goes to the SPADE team and
the other, refused because the team is busy, is contracted in JADE.

Usage: python live_full.py [tag]
"""
import json
import os
import subprocess
import sys
import time

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import live_jade as J  # noqa: E402  (reaproveita os utilitarios, nao o roteiro)
JADE_TLS_FLAGS, JADE_SCHEME = J.JADE_TLS_FLAGS, J.JADE_SCHEME

TAG = sys.argv[1] if len(sys.argv) > 1 else "run"
PFX = os.path.join(J.RUNS, f"full_{TAG}")
BLOG = PFX + "_boundary.jsonl"
J.BLOG = BLOG


def main():
    outs = {n: open(f"{PFX}_{n}.txt", "w", encoding="utf-8")
            for n in ("jacamo", "coordinator", "jade", "spade")}
    jw = os.path.join(HERE, "JacamoWeb")
    jac = subprocess.Popen([os.path.join(jw, "gradlew.bat"), "--offline", "run",
                            "--args=examples/incidents/incident.jcm"],
                           cwd=jw, env=J.ENV, stdout=outs["jacamo"], stderr=subprocess.STDOUT,
                           stdin=subprocess.DEVNULL)
    coord = jade = spade = None
    surface = {}
    try:
        if not J.wait(J.agent_up, 240, "JaCaMo work_order_agent"):
            return False
        time.sleep(8)
        J.register_electrician()
        time.sleep(3)
        jade = subprocess.Popen(
            [J.JAVA, "--add-opens", "java.xml/com.sun.org.apache.xerces.internal.jaxp=ALL-UNNAMED",
             "-cp", "bin;lib/jade-4.3.jar", "jade.Boot", *JADE_TLS_FLAGS,
             "-name", "jade", "-local-host", "127.0.0.1", "-local-port", "1099",
             "-jade_imtp_leap_JICP_JICPServer_acceptlocalhostonly", "true",
             "-mtp", f"jade.mtp.http.MessageTransportProtocol({JADE_SCHEME}://127.0.0.1:7778/acc)",
             "provider:power_grid.IncidentProvider"],
            cwd=os.path.join(HERE, "Jade"), env=J.ENV, stdout=outs["jade"],
            stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        if not J.wait(lambda: "waiting for a CFP" in J.text(f"{PFX}_jade.txt"), 60, "JADE provider"):
            return False
        if os.path.exists(BLOG):
            os.remove(BLOG)
        coord = subprocess.Popen([sys.executable, "-u", "incident_coordinator.py"],
                                 cwd=os.path.join(HERE, "Maspy"),
                                 env=dict(J.ENV, BOUNDARY_LOG=BLOG, PYTHONIOENCODING="utf-8"),
                                 stdout=outs["coordinator"], stderr=subprocess.STDOUT,
                                 stdin=subprocess.DEVNULL)
        if not J.wait(lambda: J.port_open("127.0.0.1", 9200), 60, "coordinator 9200"):
            return False
        time.sleep(3)
        spade = subprocess.Popen([sys.executable, "-u", "field_team.py"],
                                 cwd=os.path.join(HERE, "Spade"),
                                 env=dict(J.ENV, SPADE_EXECUTION_TIME_S="8", PYTHONIOENCODING="utf-8"),
                                 stdout=outs["spade"], stderr=subprocess.STDOUT,
                                 stdin=subprocess.DEVNULL)
        inb = lambda r: [e for e in J.read_log() if e.get("direction") == "inbound" and e.get("route") == r]
        if not J.wait(lambda: inb("/spade/available"), 120, "SPADE availability over XMPP"):
            return False
        time.sleep(1)
        # retrato da superficie exposta (porta -> enderecos em LISTENING)
        ns = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True).stdout
        watch = ("9200", "9201", "7778", "1099", "5222", "5269", "8080", "2181", "3271", "3272", "3273")
        surface = {}
        for line in ns.splitlines():
            parts = line.split()
            if len(parts) >= 4 and parts[3] == "LISTENING" and parts[1].rsplit(":", 1)[-1] in watch:
                surface.setdefault(parts[1].rsplit(":", 1)[-1], []).append(parts[1].rsplit(":", 1)[0])
        for type_, loc in (("fallen_pole", "rua C"), ("exposed_wiring", "rua D")):
            r = requests.post("http://localhost:9200/incident", timeout=5,
                              json={"type": type_, "location": loc, "urgency": "high"})
            print(f"[live] POST /incident {type_} (high) -> {r.status_code}", flush=True)
            time.sleep(2)
        J.wait(lambda: inb("/spade/completed") and inb("/jade/completed"), 90, "both completions")
        time.sleep(22)
    finally:
        for p in (spade, coord, jade):
            J.kill_tree(p)
        subprocess.run(["powershell", "-NoProfile", "-Command",
                        "Get-CimInstance Win32_Process -Filter \"Name='java.exe'\" | "
                        "Where-Object { $_.CommandLine -match 'JaCaMoLauncher|GradleDaemon' } | "
                        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"])
        try:
            jac.wait(15)
        except subprocess.TimeoutExpired:
            jac.kill()
        for f in outs.values():
            f.close()

    log = J.read_log()
    inb = lambda r: [e for e in log if e.get("direction") == "inbound" and e.get("route") == r]
    keyed = lambda r, k: any(e.get("key") == k for e in inb(r))
    expired = [e for e in log if e.get("direction") == "deadline_expired"]
    discards = [e for e in log if e.get("direction") == "discard"]
    coord_txt = J.text(f"{PFX}_coordinator.txt")
    checks = {
        "jacamo_authorized_both_natively": sum(1 for e in inb("/jacamo/ticket")
                                               if (e.get("values") or ["", ""])[1] == "authorized") >= 2,
        "spade_completed_INC-0001_over_xmpp": keyed("/spade/completed", "INC-0001"),
        "spade_refused_INC-0002_over_xmpp": keyed("/spade/refusal", "INC-0002"),
        "jade_proposal_INC-0002_over_http_mtp": keyed("/jade/proposal", "INC-0002"),
        "coordinator_accepted_the_proposal": "Accepting the proposal" in coord_txt,
        "jade_completed_INC-0002_over_http_mtp": keyed("/jade/completed", "INC-0002"),
        "no_deadline_expired": not expired,
        "no_discard": not discards,
    }
    verdict = {"checks": checks, "passed": all(checks.values()),
               "inbound": [{"route": e.get("route"), "key": e.get("key"), "sender": e.get("sender"),
                            "profile": e.get("profile"), "performative": e.get("performative")}
                           for e in log if e.get("direction") == "inbound"],
               "deadline_expired": expired, "discards": discards,
               "listening": {k: sorted(set(v)) for k, v in sorted(surface.items())}}
    print(json.dumps(verdict, ensure_ascii=False, indent=1), flush=True)
    with open(PFX + "_verdict.json", "w", encoding="utf-8") as f:
        json.dump(verdict, f, ensure_ascii=False, indent=1)
    return verdict["passed"]


if __name__ == "__main__":
    sys.exit(0 if main() else 1)
