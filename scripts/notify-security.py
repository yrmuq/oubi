"""Send the optional scheduled Trivy summary after the scanner exits."""
import json
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

hook = os.environ.get("OUBI_SECURITY_WEBHOOK")
if not hook:
    sys.exit(0)
if urlsplit(hook).scheme != "https":
    sys.exit("The security scan webhook must use HTTPS")
findings = json.loads(Path(sys.argv[1]).read_text())["findings"]
if not findings:
    sys.exit(0)
counts = ", ".join(f"{level}: {sum(row['severity'] == level for row in findings)}"
                   for level in ("CRITICAL", "HIGH", "MEDIUM", "LOW", "UNKNOWN"))
run = f"{os.environ['GITHUB_SERVER_URL']}/{os.environ['GITHUB_REPOSITORY']}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
data = json.dumps({"text": f"Oubi Trivy dependency scan\n{counts}\n[Full report]({run})"}).encode()
try:
    with urlopen(Request(hook, data=data, headers={"Content-Type": "application/json"}, method="POST"), timeout=15):
        pass
except OSError:
    sys.exit("The security scan notification could not be delivered")
