"""Observe model slots and durable jobs before a controlled application rollout.

This is an observation, not a global maintenance lock. Stop submitting new work
while it runs. No work is cancelled and no assessment target is contacted.
"""
import json
import contextlib
import io
import os
import sys
import time
import urllib.error
import urllib.request

ENDPOINT = "http://qwen3-inference.kalisec-ai.svc.cluster.local:8080/slots"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def slots_busy(opener):
    with opener.open(ENDPOINT, timeout=10) as response:
        raw = response.read(65537)
    if len(raw) > 65536:
        raise ValueError("Invalid slot response")
    slots = json.loads(raw)
    if not isinstance(slots, list) or not 1 <= len(slots) <= 32:
        raise ValueError("Invalid slot response")
    if any(not isinstance(slot, dict) or type(slot.get("is_processing")) is not bool for slot in slots):
        raise ValueError("Invalid slot state")
    return sum(slot["is_processing"] for slot in slots)


def jobs_busy(repository, org, subject, evidence_repository=None):
    count = 0
    for repo, table in ((repository, "source_intake.jobs"),
                        (evidence_repository, "assessment_context.jobs")):
        if repo is None:
            continue
        with repo.connection(org, subject) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT count(*) FROM " + table +
                            " WHERE organization_id=%s AND owner_subject=%s AND status IN ('queued','running')",
                            (org, subject))
                count += cur.fetchone()[0]
    return count


def main():
    # Importing app registers routes; it does not run ASGI startup hooks.
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        from app import app
    repository = app.state.source_intake_repository
    evidence = app.state.assessment_context_repository
    org, subject = os.environ["LOCAL_ORG_ID"], os.environ["LOCAL_USERNAME"]
    enabled = os.getenv("KALIL_QWEN_ENABLED", "false").lower() == "true"
    if enabled and os.getenv("KALIL_QWEN_URL", ENDPOINT[:-6]).rstrip('/') != ENDPOINT[:-6]:
        raise RuntimeError("Private model endpoint differs from the reviewed configuration")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    deadline, idle_samples = time.monotonic() + 900, 0
    while time.monotonic() < deadline:
        try:
            pending = jobs_busy(repository, org, subject, evidence)
            busy = slots_busy(opener) if enabled else 0
            if busy or pending:
                idle_samples = 0
                print(f"Waiting: {busy} busy model slot(s), {pending} queued/running source or evidence job(s).", flush=True)
            else:
                idle_samples += 1
                print(f"Idle observation {idle_samples}/3.", flush=True)
                if idle_samples == 3:
                    print("Stable idle observed. Keep assessment and source work paused until rollout finishes.", flush=True)
                    return 0
        except urllib.error.HTTPError as error:
            idle_samples = 0
            if error.code in (301, 302, 303, 307, 308, 401, 403, 404, 501):
                sys.exit("Cannot observe private model slots; no Core rollout attempted.")
            print("Model observation unavailable; waiting.", flush=True)
        except Exception as error:
            idle_samples = 0
            print("Work observation unavailable (" + type(error).__name__ + "); waiting.", flush=True)
        time.sleep(5)
    sys.exit("Work did not drain within 15 minutes; no Core rollout attempted.")


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        raise SystemExit("Work observation stopped: " + type(error).__name__)
