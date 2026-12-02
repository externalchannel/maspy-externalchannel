"""Live run of the JADE path of the incident scenario.

Starts JaCaMo (authorizes the call), the MASPY coordinator with the FIPA HTTP-MTP transport and
JADE with the IncidentProvider, and checks the Contract Net exchange: cfp, propose and the
accept-proposal sent by the coordinator.

Usage: python live_jade.py [tag] [accept|reject]
"""
import json
import os
import socket
import subprocess
import sys
import time

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
TAG = sys.argv[1] if len(sys.argv) > 1 else "run"
MODE = sys.argv[2] if len(sys.argv) > 2 else "accept"
RUNS = os.path.join(HERE, "runs")
PFX = os.path.join(RUNS, f"jade_{TAG}_{MODE}")
BLOG = PFX + "_boundary.jsonl"
os.makedirs(RUNS, exist_ok=True)
sys.path.insert(0, os.path.join(HERE, "Maspy"))
from staff_roster import _jacamo_ip, register_electrician  # noqa: E402

ENV = dict(os.environ)
ENV.setdefault("JAVA_TOOL_OPTIONS", r"-Djdk.net.unixdomain.tmpdir=C:\tmp\uds")
JAVA = os.path.join(os.environ.get("JAVA_HOME", r"C:\Program Files\Java\jdk-17"), "bin", "java.exe")
# S3: JADE with its OFFICIAL HTTPS parameters (mutual TLS), unless JADE_MTP_SECURE=0
SECURE = os.environ.get("JADE_MTP_SECURE", "1") == "1"
JADE_SCHEME = "https" if SECURE else "http"
if SECURE:
    sys.path.insert(0, os.path.join(HERE, "security"))
    import setup_mtp_tls  # noqa: E402
    JADE_TLS_FLAGS = setup_mtp_tls.main()["jade_flags"]
else:
    JADE_TLS_FLAGS = []


def port_open(host, port):
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex((host, port)) == 0


def wait(cond, timeout, what):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            print(f"[live] {what}: ok", flush=True)
            return True
        time.sleep(1)
    print(f"[live] {what}: TIMEOUT", flush=True)
    return False


def agent_up():
    try:
        return requests.get(f"http://{_jacamo_ip()}:8080/agents/work_order_agent",
                            timeout=3).status_code == 200
    except requests.RequestException:
        return False


def read_log():
    out = []
    if os.path.exists(BLOG):
        for line in open(BLOG, encoding="utf-8"):
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
    return out


def text(path):
    return open(path, encoding="utf-8", errors="replace").read() if os.path.exists(path) else ""


def refuses_without_client_cert(port):
    """S3 negative check: a TLS client WITHOUT a certificate must be refused."""
    import ssl as _ssl
    ctx = _ssl.create_default_context(cafile=os.path.join(os.path.expanduser("~"), ".maspy", "mtp_ca", "ca_cert.pem"))
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=5) as raw:
            with ctx.wrap_socket(raw, server_hostname="127.0.0.1") as tls:
                tls.sendall(b"POST /acc HTTP/1.1\r\nHost: x\r\nContent-Length: 0\r\n\r\n")
                data = tls.recv(64)          # TLS 1.3: the refusal arrives on first read
                return not data
    except (OSError, _ssl.SSLError):
        return True


def kill_tree(p):
    if p and p.poll() is None:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)


def stop_jacamo(jacamo_web):
    """Stops the JaCaMo started from this jacamo-web folder and the Gradle daemon running it.

    Only the JaCaMo whose command line contains this folder is stopped, and only the daemon
    that is its parent; Java processes of other projects are left alone.
    """
    folder = os.path.abspath(jacamo_web).lower().replace("'", "''")
    script = (
        "$java = Get-CimInstance Win32_Process -Filter \"Name='java.exe'\"; "
        "$apps = @($java | Where-Object { $_.CommandLine -match 'JaCaMoLauncher' -and "
        f"$_.CommandLine.ToLower().Contains('{folder}') }}); "
        "$parents = @($apps | ForEach-Object { $_.ParentProcessId }); "
        "$apps | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }; "
        "$java | Where-Object { $parents -contains $_.ProcessId -and $_.CommandLine -match 'GradleDaemon' } | "
        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True)


def main():
    outs = {n: open(f"{PFX}_{n}.txt", "w", encoding="utf-8")
            for n in ("jacamo", "coordinator", "jade")}
    jw = os.path.join(HERE, "JacamoWeb")
    jac = subprocess.Popen([os.path.join(jw, "gradlew.bat"), "--offline", "run",
                            "--args=examples/incidents/incident.jcm"],
                           cwd=jw, env=ENV, stdout=outs["jacamo"], stderr=subprocess.STDOUT,
                           stdin=subprocess.DEVNULL)
    coord = jade = None
    no_cert = {}
    try:
        if not wait(agent_up, 240, "JaCaMo work_order_agent"):
            return False
        time.sleep(8)
        register_electrician()
        time.sleep(3)

        jade = subprocess.Popen(
            [JAVA, "--add-opens", "java.xml/com.sun.org.apache.xerces.internal.jaxp=ALL-UNNAMED",
             "-cp", "bin;lib/jade-4.3.jar", "jade.Boot", *JADE_TLS_FLAGS,
             "-name", "jade", "-local-host", "127.0.0.1", "-local-port", "1099",
             "-jade_imtp_leap_JICP_JICPServer_acceptlocalhostonly", "true",
             "-mtp", f"jade.mtp.http.MessageTransportProtocol({JADE_SCHEME}://127.0.0.1:7778/acc)",
             "provider:power_grid.IncidentProvider"],
            cwd=os.path.join(HERE, "Jade"), env=ENV, stdout=outs["jade"],
            stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        if not wait(lambda: "waiting for a CFP" in text(f"{PFX}_jade.txt"), 60, "JADE provider"):
            return False

        if os.path.exists(BLOG):
            os.remove(BLOG)
        cenv = dict(ENV, BOUNDARY_LOG=BLOG, PYTHONIOENCODING="utf-8")
        if MODE == "reject":
            cenv["MARKET_BUDGET"] = "100"
        coord = subprocess.Popen([sys.executable, "-u", "incident_coordinator.py"],
                                 cwd=os.path.join(HERE, "Maspy"), env=cenv,
                                 stdout=outs["coordinator"], stderr=subprocess.STDOUT,
                                 stdin=subprocess.DEVNULL)
        if not wait(lambda: port_open("127.0.0.1", 9200), 60, "coordinator 9200"):
            return False
        time.sleep(3)
        no_cert = ({"maspy_acc": refuses_without_client_cert(9201),
                    "jade_acc": refuses_without_client_cert(7778)} if SECURE else {})
        if SECURE:
            # S2 negative: a forged proposal over plain HTTP, claiming to be provider@jade
            forged = requests.post("http://localhost:9200/jade/proposal", timeout=5, json={
                "performative": "propose", "sender": "provider@jade", "receiver": "coordinator_1@maspy",
                "content": "incident_id=INC-9999;team=intruder;cost=1;eta_min=1",
                "conversation_id": "INC-9999"})
            no_cert["forged_status"] = forged.status_code

        r = requests.post("http://localhost:9200/incident", timeout=5,
                          json={"type": "damaged_pole", "location": "rua E", "urgency": "medium"})
        print(f"[live] POST /incident (medium) -> {r.status_code}", flush=True)
        done = (lambda: any(e.get("route") == "/jade/completed" for e in read_log())) \
            if MODE == "accept" else \
            (lambda: any(e.get("direction") == "outbound" and e.get("destination") == "jade_decline"
                         for e in read_log()))
        wait(done, 60, "end of the negotiation")
        time.sleep(25)   # past the 20 s deadline of jade_provider / jade_award
    finally:
        kill_tree(coord)
        kill_tree(jade)
        stop_jacamo(jw)
        try:
            jac.wait(15)
        except subprocess.TimeoutExpired:
            jac.kill()
        for f in outs.values():
            f.close()

    log = read_log()
    jade_txt = text(f"{PFX}_jade.txt")
    coord_txt = text(f"{PFX}_coordinator.txt")
    outb = lambda d: [e for e in log if e.get("direction") == "outbound" and e.get("destination") == d]
    inb = lambda r: [e for e in log if e.get("direction") == "inbound" and e.get("route") == r]
    sends = [e for e in log if e.get("direction") == "send" and str(e.get("url", "")).startswith(("fipa+http://", "fipa+https://"))]
    expired = [e for e in log if e.get("direction") == "deadline_expired"
               and str(e.get("destination", "")).startswith("jade")]
    # the forged proposal of the S2 negative check is EXPECTED to be discarded
    forged_discards = [e for e in log if e.get("direction") == "discard"
                       and e.get("reason") == "unverified_sender" and "/jade/proposal" in str(e.get("detail"))]
    discards = [e for e in log if e.get("direction") == "discard" and e not in forged_discards]
    proposal = inb("/jade/proposal")
    checks = {
        "cfp_sent_over_http_mtp": bool(outb("jade_provider")) and any(s.get("outcome", "").startswith("status 200") for s in sends),
        "proposal_received_from_provider": any(e.get("sender") == "provider@jade" and e.get("key") == "INC-0001"
                                               and e.get("profile") == "fipa" for e in proposal),
        "no_acl_parse_error_in_jade": "TokenMgrError" not in jade_txt and "CodecException" not in jade_txt
                                      and "ParseException" not in jade_txt,
        "no_unrouted_or_refused_inbound": not discards,
        "no_jade_deadline_expired": not expired,
    }
    if SECURE:
        checks["tls_maspy_acc_refuses_client_without_cert"] = no_cert.get("maspy_acc", False)
        checks["tls_jade_acc_refuses_client_without_cert"] = no_cert.get("jade_acc", False)
        checks["s2_jade_crossings_transport_authenticated"] = bool(proposal) and all(
            e.get("provenance") == "transport_authenticated" for e in proposal + inb("/jade/completed"))
        checks["s2_forged_plain_http_proposal_refused"] = (
            no_cert.get("forged_status") == 401 and bool(forged_discards)
            and not any(e.get("key") == "INC-9999" for e in inb("/jade/proposal")))
        checks["tls_used_both_ways"] = bool(sends) and all(str(s.get("url", "")).startswith("fipa+https://") for s in sends)             and "https://127.0.0.1:7778/acc" in jade_txt
    if MODE == "accept":
        checks.update({
            "coordinator_decided_accept": "Accepting the proposal" in coord_txt,
            "accept_proposal_sent": any(e.get("performative") == "accept-proposal" for e in outb("jade_award")),
            "provider_executed": "Proposal accepted!" in jade_txt,
            "completion_received_with_key": any(e.get("key") == "INC-0001" and e.get("sender") == "provider@jade"
                                                for e in inb("/jade/completed")),
        })
    else:
        checks.update({
            "coordinator_decided_decline": "Declining the proposal" in coord_txt,
            "reject_proposal_sent": any(e.get("performative") == "reject-proposal" for e in outb("jade_decline")),
            "provider_did_not_execute": "Proposal accepted!" not in jade_txt,
            "no_completion": not inb("/jade/completed"),
        })
    verdict = {"mode": MODE, "checks": checks, "passed": all(checks.values()),
               "proposal": [{"key": e.get("key"), "sender": e.get("sender"), "values": e.get("values")} for e in proposal],
               "send_results": [s.get("outcome") for s in sends],
               "discards": discards, "jade_deadlines_expired": expired}
    print(json.dumps(verdict, ensure_ascii=False, indent=1), flush=True)
    with open(PFX + "_verdict.json", "w", encoding="utf-8") as f:
        json.dump(verdict, f, ensure_ascii=False, indent=1)
    return verdict["passed"]


if __name__ == "__main__":
    sys.exit(0 if main() else 1)
