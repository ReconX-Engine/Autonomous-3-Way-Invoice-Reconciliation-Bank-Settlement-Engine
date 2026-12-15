import json
import logging
from datetime import datetime, timedelta, timezone

EVENT_STREAM = "ocr:metrics"
JOB_STREAM = "ocr:jobs"
DEAD_LETTER_STREAM = "ocr:jobs:dead"
WORKER_REGISTRY = "ocr:workers:last_seen"
WORKER_KEY_PREFIX = "ocr:worker:"
WORKER_TTL_SECONDS = 90
JOB_STATUS_TTL_SECONDS = 7 * 24 * 60 * 60
GROUP = "ocr-workers"
RETENTION_LOCK_KEY = "ocr:retention:lock"
RETENTION_LOCK_TTL_SECONDS = 60 * 60
PENDING_GRACE_SECONDS = 60

RELEASE_LOCK_SCRIPT = """
if redis.call("GET", KEYS[1]) == ARGV[1] then
    return redis.call("DEL", KEYS[1])
end
return 0
"""


def mark_document_failed(job, error, update_document):
    try:
        update_document(job, "failed", error=error)
    except ValueError as exc:
        logging.error(
            "could not update document status; job will still be recorded as failed job_id=%s error=%s",
            job.get("job_id", ""),
            exc,
        )
        return False
    return True


def _live_worker_jobs(client, now, worker_ttl_seconds):
    worker_ids = client.zrangebyscore(
        WORKER_REGISTRY,
        min=now - worker_ttl_seconds,
        max="+inf",
    )
    active_jobs = set()
    for worker_id in worker_ids:
        worker_key = WORKER_KEY_PREFIX + worker_id
        if client.hget(worker_key, "status") == "processing":
            job_id = client.hget(worker_key, "current_job_id")
            if job_id:
                active_jobs.add(job_id)
    return active_jobs


def _has_fresh_delivery(client, message_id):
    pending = client.xpending_range(
        JOB_STREAM,
        GROUP,
        message_id,
        message_id,
        1,
    )
    return bool(
        pending
        and pending[0]["time_since_delivered"]
        < timedelta(seconds=PENDING_GRACE_SECONDS)
    )


def _delete_expired_entry(
    client,
    message_id,
    job,
    retention_days,
    update_document_callback,
):
    job_id = job.get("job_id", "")
    document_id = job.get("document_id", "")
    error = f"OCR job expired after {retention_days} days in the Redis queue"
    if job_id:
        mark_document_failed(job, error, update_document_callback)

    timestamp = datetime.now(timezone.utc).isoformat()
    event = {
        "event": "JOB_EXPIRED",
        "component": "ocr-worker",
        "timestamp": timestamp,
        "job_id": job_id,
        "document_id": document_id,
        "error_type": "RetentionExpired",
        "retention_days": retention_days,
    }
    pipeline = client.pipeline(transaction=True)
    if job_id:
        pipeline.hset(
            "ocr:job:" + job_id,
            mapping={
                "job_id": job_id,
                "document_id": document_id,
                "status": "failed",
                "error": error,
            },
        )
        pipeline.expire("ocr:job:" + job_id, JOB_STATUS_TTL_SECONDS)
    pipeline.xack(JOB_STREAM, GROUP, message_id)
    pipeline.xdel(JOB_STREAM, message_id)
    pipeline.xadd(EVENT_STREAM, {"data": json.dumps(event)})
    pipeline.execute()
    logging.warning(
        "event=JOB_EXPIRED component=ocr-worker job_id=%s document_id=%s retention_days=%s",
        job_id or "-",
        document_id or "-",
        retention_days,
    )


def cleanup_expired_data(
    client,
    worker_id,
    retention_days,
    update_document_callback,
    now=None,
):
    if retention_days < 1:
        raise ValueError("OCR retention days must be at least 1")
    current_time = now or datetime.now(timezone.utc)
    if current_time.tzinfo is None:
        current_time = current_time.replace(tzinfo=timezone.utc)
    now_seconds = current_time.timestamp()
    cutoff_ms = int((now_seconds - retention_days * 24 * 60 * 60) * 1000)
    cutoff_id = f"{cutoff_ms}-0"
    lock_token = f"{worker_id}:{current_time.timestamp()}"
    if not client.set(
        RETENTION_LOCK_KEY,
        lock_token,
        nx=True,
        ex=RETENTION_LOCK_TTL_SECONDS,
    ):
        return {"events": 0, "dead_letters": 0, "jobs": 0}

    try:
        removed_events = client.xtrim(EVENT_STREAM, minid=cutoff_id)
        removed_dead_letters = client.xtrim(DEAD_LETTER_STREAM, minid=cutoff_id)
        active_jobs = _live_worker_jobs(
            client,
            now_seconds,
            WORKER_TTL_SECONDS,
        )
        expired_jobs = 0
        range_start = "-"

        while True:
            entries = client.xrange(
                JOB_STREAM,
                min=range_start,
                max=f"({cutoff_id}",
                count=100,
            )
            if not entries:
                break

            for message_id, fields in entries:
                range_start = f"({message_id}"
                raw_payload = fields.get("payload", "")
                try:
                    job = json.loads(raw_payload)
                except (TypeError, json.JSONDecodeError):
                    job = None

                if not isinstance(job, dict) or not job.get("job_id"):
                    job = {
                        "job_id": "",
                        "document_id": "",
                    }
                else:
                    job_id = job["job_id"]
                    status = client.hget("ocr:job:" + job_id, "status")
                    if status in ("done", "failed"):
                        pipeline = client.pipeline(transaction=True)
                        pipeline.xack(JOB_STREAM, GROUP, message_id)
                        pipeline.xdel(JOB_STREAM, message_id)
                        pipeline.execute()
                        continue
                    if job_id in active_jobs or _has_fresh_delivery(client, message_id):
                        continue

                _delete_expired_entry(
                    client,
                    message_id,
                    job,
                    retention_days,
                    update_document_callback,
                )
                expired_jobs += 1

        return {
            "events": removed_events,
            "dead_letters": removed_dead_letters,
            "jobs": expired_jobs,
        }
    finally:
        client.eval(RELEASE_LOCK_SCRIPT, 1, RETENTION_LOCK_KEY, lock_token)
