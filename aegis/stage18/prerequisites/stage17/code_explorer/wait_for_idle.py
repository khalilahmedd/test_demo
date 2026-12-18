"""Observe a stable idle model before the Core rollout; never cancels model work."""
import json
import sys
import time
import urllib.error
import urllib.request

endpoint = "http://qwen3-inference.kalisec-ai.svc.cluster.local:8080/slots"
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
deadline = time.monotonic() + 900
idle_samples = 0

while time.monotonic() < deadline:
    try:
        with opener.open(endpoint, timeout=10) as response:
            raw = response.read(1048577)
        if len(raw) > 1048576:
            raise ValueError("Oversized slots response")
        slots = json.loads(raw)
        if not isinstance(slots, list) or not slots:
            raise ValueError("Unexpected slots response")
        if any(not isinstance(slot, dict) or
               type(slot.get("is_processing")) is not bool for slot in slots):
            raise ValueError("Missing processing state")
        busy = sum(slot["is_processing"] for slot in slots)
        if busy:
            idle_samples = 0
            print("Waiting for existing inference: %d busy slot(s)." % busy, flush=True)
        else:
            idle_samples += 1
            print("Model idle observation %d/3." % idle_samples, flush=True)
            if idle_samples >= 3:
                print("Stable idle observed; close planner tabs until rollout finishes.", flush=True)
                sys.exit(0)
    except urllib.error.HTTPError as ex:
        idle_samples = 0
        if ex.code in (401, 403, 404, 501):
            sys.exit("Cannot observe model slots (HTTP %d); Core was not changed." % ex.code)
        print("Slots HTTP status %d; waiting." % ex.code, flush=True)
    except Exception as ex:
        idle_samples = 0
        print("Slots check %s; waiting." % type(ex).__name__, flush=True)
    time.sleep(5)

sys.exit("Model did not reach stable idle within 15 minutes; Core was not changed.")

