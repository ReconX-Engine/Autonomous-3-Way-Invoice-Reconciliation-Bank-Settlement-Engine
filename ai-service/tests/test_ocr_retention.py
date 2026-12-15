import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ocr_retention import cleanup_expired_data, mark_document_failed


class FakePipeline:
    def __init__(self, client):
        self.client = client
        self.operations = []

    def hset(self, name, mapping):
        self.operations.append(("hset", name, mapping))
        return self

    def expire(self, name, seconds):
        self.operations.append(("expire", name, seconds))
        return self

    def xack(self, name, group, message_id):
        self.operations.append(("xack", name, group, message_id))
        return self

    def xdel(self, name, message_id):
        self.operations.append(("xdel", name, message_id))
        return self

    def xadd(self, name, fields):
        self.operations.append(("xadd", name, fields))
        return self

    def execute(self):
        for operation in self.operations:
            getattr(self.client, operation[0])(*operation[1:])
        return []


class FakeRedis:
    def __init__(self):
        self.streams = {}
        self.hashes = {}
        self.workers = {}
        self.pending = {}
        self.locks = {}
        self.acknowledged = []

    def xtrim(self, name, minid):
        cutoff = _stream_id(minid)
        entries = self.streams.get(name, [])
        kept = [entry for entry in entries if _stream_id(entry[0]) >= cutoff]
        removed = len(entries) - len(kept)
        self.streams[name] = kept
        return removed

    def xrange(self, name, min, max, count):
        minimum, minimum_exclusive = _range_id(min)
        maximum, maximum_exclusive = _range_id(max)
        found = []
        for entry in self.streams.get(name, []):
            entry_id = _stream_id(entry[0])
            if entry_id < minimum or (minimum_exclusive and entry_id == minimum):
                continue
            if entry_id > maximum or (maximum_exclusive and entry_id == maximum):
                continue
            found.append(entry)
            if len(found) == count:
                break
        return found

    def xpending_range(self, name, group, minimum, maximum, count):
        idle = self.pending.get(minimum)
        if idle is None:
            return []
        return [{"time_since_delivered": idle}]

    def zrangebyscore(self, name, min, max):
        minimum = float(min)
        if max == "+inf":
            return [
                worker_id
                for worker_id, score in self.workers.items()
                if minimum <= score
            ]
        maximum = float(max)
        return [
            worker_id
            for worker_id, score in self.workers.items()
            if minimum <= score <= maximum
        ]

    def hget(self, name, key):
        return self.hashes.get(name, {}).get(key)

    def hset(self, name, mapping):
        self.hashes.setdefault(name, {}).update(mapping)

    def expire(self, name, seconds):
        return True

    def xack(self, name, group, message_id):
        self.acknowledged.append(message_id)
        return 1

    def xdel(self, name, message_id):
        entries = self.streams.get(name, [])
        self.streams[name] = [entry for entry in entries if entry[0] != message_id]
        return 1

    def xadd(self, name, fields):
        self.streams.setdefault(name, []).append(("9999999999999-0", fields))
        return "9999999999999-0"

    def pipeline(self, transaction=True):
        return FakePipeline(self)

    def set(self, name, value, nx, ex):
        if nx and name in self.locks:
            return None
        self.locks[name] = value
        return True

    def eval(self, script, numkeys, name, token):
        if self.locks.get(name) == token:
            del self.locks[name]
            return 1
        return 0


def _stream_id(value):
    value = value.lstrip("(")
    milliseconds, sequence = value.split("-", 1)
    return int(milliseconds), int(sequence)


def _range_id(value):
    exclusive = value.startswith("(")
    if value in ("-", "+"):
        return ((0, 0) if value == "-" else (2**63 - 1, 2**63 - 1)), False
    return _stream_id(value), exclusive


class OCRRetentionTests(unittest.TestCase):
    def setUp(self):
        self.client = FakeRedis()
        self.now = datetime.fromtimestamp(2_000_000_000, timezone.utc)
        self.cutoff_ms = int(
            (self.now.timestamp() - 7 * 24 * 60 * 60) * 1000
        )
        self.old_id = f"{self.cutoff_ms - 1000}-0"
        self.recent_id = f"{self.cutoff_ms + 1000}-0"

    def test_expired_jobs_are_failed_and_old_history_is_pruned(self):
        job = {
            "job_id": "job-old",
            "document_id": "document-old",
            "file_path": "uploads/old.pdf",
        }
        self.client.streams["ocr:jobs"] = [
            (self.old_id, {"payload": json.dumps(job)}),
            (
                self.recent_id,
                {"payload": json.dumps({"job_id": "job-recent"})},
            ),
        ]
        self.client.streams["ocr:metrics"] = [
            (self.old_id, {"data": "{}"}),
            (self.recent_id, {"data": "{}"}),
        ]
        self.client.streams["ocr:jobs:dead"] = [
            (self.old_id, {"payload": "{}"}),
            (self.recent_id, {"payload": "{}"}),
        ]
        self.client.hashes["ocr:job:job-old"] = {"status": "queued"}
        failed_documents = []

        def update_document(expired_job, status, error=None):
            failed_documents.append((expired_job, status, error))

        result = cleanup_expired_data(
            self.client,
            "worker-1",
            7,
            update_document,
            now=self.now,
        )

        self.assertEqual(result, {"events": 1, "dead_letters": 1, "jobs": 1})
        self.assertEqual(self.client.hashes["ocr:job:job-old"]["status"], "failed")
        self.assertEqual(failed_documents[0][0], job)
        self.assertEqual(failed_documents[0][1], "failed")
        self.assertIn("7 days", failed_documents[0][2])
        self.assertEqual(
            [entry[0] for entry in self.client.streams["ocr:jobs"]],
            [self.recent_id],
        )
        self.assertEqual(
            [entry[0] for entry in self.client.streams["ocr:metrics"]],
            [self.recent_id, "9999999999999-0"],
        )
        self.assertEqual(
            [entry[0] for entry in self.client.streams["ocr:jobs:dead"]],
            [self.recent_id],
        )
        self.assertEqual(self.client.acknowledged, [self.old_id])

    def test_active_and_recently_delivered_jobs_are_preserved(self):
        active_job = {"job_id": "job-active"}
        recently_delivered_job = {"job_id": "job-recently-delivered"}
        self.client.streams["ocr:jobs"] = [
            (self.old_id, {"payload": json.dumps(active_job)}),
            (
                f"{self.old_id.split('-')[0]}-1",
                {"payload": json.dumps(recently_delivered_job)},
            ),
        ]
        self.client.workers["worker-1"] = self.now.timestamp() - 10
        self.client.hashes["ocr:worker:worker-1"] = {
            "status": "processing",
            "current_job_id": "job-active",
        }
        self.client.pending[f"{self.old_id.split('-')[0]}-1"] = timedelta(seconds=5)
        failed_documents = []

        result = cleanup_expired_data(
            self.client,
            "worker-2",
            7,
            lambda expired_job, error: failed_documents.append(expired_job),
            now=self.now,
        )

        self.assertEqual(result["jobs"], 0)
        self.assertEqual(len(failed_documents), 0)
        self.assertEqual(len(self.client.streams["ocr:jobs"]), 2)

    def test_missing_database_document_does_not_prevent_failure_recording(self):
        def missing_document(*args, **kwargs):
            raise ValueError("No PDF document found")

        updated = mark_document_failed(
            {"job_id": "job-without-row"},
            "PDF file is missing",
            missing_document,
        )

        self.assertFalse(updated)

    def test_existing_database_document_is_marked_failed(self):
        updates = []

        def update(job, status, error=None):
            updates.append((job, status, error))

        updated = mark_document_failed(
            {"job_id": "job-with-row"},
            "PDF file is missing",
            update,
        )

        self.assertTrue(updated)
        self.assertEqual(updates[0][1], "failed")
        self.assertEqual(updates[0][2], "PDF file is missing")


if __name__ == "__main__":
    unittest.main()
