"""Durable worker for bounded review of already-imported evidence.

Only pre-generation busy is retried. A transport failure after generation starts
is terminal, so a timeout cannot silently duplicate a model request.
"""
import logging
import re
import threading

from fastapi import HTTPException

LOGGER = logging.getLogger("uvicorn.error")


def process_job(repository, org, subject, job, reviewer=None):
    if reviewer is None:
        from .evidence_qwen import review as reviewer
    try:
        repository.authorize(org, subject, True)
        result = reviewer(job["manifest"])
        repository.progress(org, subject, job, "saving")
        repository.complete_job(org, subject, job, result)
        LOGGER.info("evidence_review_end job=%s outcome=succeeded", job["id"])
        return "succeeded"
    except HTTPException as exc:
        if exc.status_code == 429 and exc.detail == "EVIDENCE_MODEL_BUSY":
            try:
                outcome = repository.retry_busy(org, subject, job)
                LOGGER.info("evidence_review_wait job=%s outcome=%s", job["id"], outcome)
                return outcome
            except Exception:
                LOGGER.warning("evidence_review_end job=%s outcome=interrupted", job["id"])
                return "interrupted"
        code = exc.detail
    except Exception:
        code = "EVIDENCE_REVIEW_FAILED"
    if not isinstance(code, str) or re.fullmatch(r"EVIDENCE_[A-Z0-9_]+", code) is None:
        code = "EVIDENCE_REVIEW_FAILED"
    try:
        repository.fail_job(org, subject, job, code)
    except Exception:
        # If storage or role access is lost, leave the lease for explicit expiry.
        code = "EVIDENCE_STORAGE_UNAVAILABLE"
    LOGGER.warning("evidence_review_end job=%s outcome=failed code=%s", job["id"], code)
    return "failed"


class EvidenceRunner:
    def __init__(self, repository, org, subject):
        self.repository, self.org, self.subject = repository, org, subject
        self.event = threading.Event()
        self.thread = None

    def start(self):
        if not self.org or not self.subject:
            LOGGER.warning("evidence_runner_unavailable code=EVIDENCE_IDENTITY_UNAVAILABLE")
            return
        if self.thread is not None and self.thread.is_alive():
            return
        self.event.clear()
        self.thread = threading.Thread(target=self._run, name="kalisec-evidence-runner", daemon=True)
        self.thread.start()

    def stop(self):
        self.event.set()
        if self.thread is not None:
            self.thread.join(timeout=2)

    def _run(self):
        while not self.event.is_set():
            try:
                self.repository.expire_jobs(self.org, self.subject)
                job = self.repository.claim_job(self.org, self.subject)
                if job is not None:
                    process_job(self.repository, self.org, self.subject, job)
                    continue
            except Exception:
                LOGGER.warning("evidence_runner_wait code=EVIDENCE_RUNNER_UNAVAILABLE")
            self.event.wait(5)
