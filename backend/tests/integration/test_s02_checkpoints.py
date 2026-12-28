import json
import subprocess
import sys


def test_cross_process_restore_and_tamper_detection():
    out = subprocess.run([sys.executable, "spikes/s02/run.py"], capture_output=True, text=True, check=True).stdout
    r = json.loads(out)
    assert r["process_A"]["state"].endswith("IDLE_WITH_PENDING_REQUESTS")
    assert r["process_B_restore"]["state"].endswith("IDLE")
    assert r["process_B_restore"]["outputs"] == ["topicX|Pick for topicX|a"]  # state + custom types survived restart
    assert r["tamper"].startswith("rejected") and r["wrong_key"] == "rejected"
