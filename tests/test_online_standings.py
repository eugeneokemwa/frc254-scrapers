from __future__ import annotations

import email.message
import importlib.util
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools" / "fetch-online-standings.py"
spec = importlib.util.spec_from_file_location("fetch_online_standings", SCRIPT)
runner = importlib.util.module_from_spec(spec)
assert spec and spec.loader
spec.loader.exec_module(runner)
MANIFEST_PATH = ROOT / "tools" / "online-standings-inputs.json"


def load_manifest():
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


def rows_jsonl(count=3):
    return "\n".join(json.dumps({
        "rank": rank,
        "username": f"Player{rank}",
        "rating": 1500 + rank,
        "performance": 1600 + rank,
        "points": 8 - rank,
    }) for rank in range(1, count + 1)) + "\n"


def metadata_for(source, *, finished=True, date=None, name=None, count=3):
    local_date = date or source["event_start_date"]
    stamp = f"{local_date}T12:00:00+03:00"
    if source["kind"] == "swiss":
        return {
            "name": name or source["event_title"],
            "startsAt": stamp,
            "status": "finished" if finished else "started",
            "nbPlayers": count,
        }
    return {
        "fullName": name or source["event_title"],
        "startsAt": stamp,
        "isFinished": finished,
        "nbPlayers": count,
    }


class NoopGate:
    def wait(self):
        pass


class StubClient:
    def __init__(self, *, fail_source_id=None):
        self.request_count = 0
        self.fail_source_id = fail_source_id

    def get_text(self, url, accept="application/json"):
        self.request_count += 1
        source_id = url.split("/")[-2] if "/results?" in url else url.rsplit("/", 1)[-1]
        is_results = "/results?" in url
        if source_id == self.fail_source_id and not is_results:
            return json.dumps({
                "name": "Unrelated tournament",
                "fullName": "Unrelated tournament",
                "startsAt": "2026-11-01T12:00:00Z",
                "status": "finished",
                "isFinished": True,
                "nbPlayers": 3,
            })
        if is_results:
            return rows_jsonl(3)
        # The test URLs encode kind and ID; the expected title/date is supplied by the test mapping.
        return self.metadata_by_id[source_id]


class RunnerValidationTests(unittest.TestCase):
    def test_exact_six_event_nine_source_inventory(self):
        inputs = runner.validate_manifest(load_manifest())
        self.assertEqual(len(inputs), 9)
        self.assertEqual({item["event_id"] for item in inputs}, {65, 156, 175, 179, 187, 188})
        self.assertEqual({(item["event_id"], item["kind"], item["source_id"]) for item in inputs},
                         runner.EXPECTED_SOURCES)

    def test_rejects_unapproved_url_and_wrong_inventory(self):
        document = load_manifest()
        document["events"][0]["sources"][0]["url"] = "https://example.com/swiss/BPx1rzaB"
        with self.assertRaisesRegex(runner.RunnerError, "unapproved Lichess source URL"):
            runner.validate_manifest(document)
        document = load_manifest()
        document["events"][0]["sources"][0]["url"] = "https://lichess.org/swiss/OtherId"
        with self.assertRaisesRegex(runner.RunnerError, "fixed approved nine-source inventory"):
            runner.validate_manifest(document)

    def test_manifest_titles_dates_terms_and_labels_are_pinned(self):
        mutations = [
            (lambda doc: doc["events"][0].update(title="Different event"), "title or date range"),
            (lambda doc: doc["events"][0].update(start_date="2026-08-21"), "title or date range"),
            (lambda doc: doc["events"][0].update(title_terms=["different"]), "title_terms"),
            (lambda doc: doc["events"][0]["sources"][0].update(label="Different section"), "source label"),
        ]
        for mutate, message in mutations:
            document = load_manifest()
            mutate(document)
            with self.subTest(message=message), self.assertRaisesRegex(runner.RunnerError, message):
                runner.validate_manifest(document)

    def test_accepts_finished_swiss_and_arena_metadata(self):
        source = runner.validate_manifest(load_manifest())[0]
        swiss = metadata_for(source)
        verified = runner.validate_metadata(source, swiss)
        self.assertTrue(verified["final"])
        self.assertEqual(verified["nb_players"], 3)
        arena = next(item for item in runner.validate_manifest(load_manifest()) if item["kind"] == "arena")
        verified_arena = runner.validate_metadata(arena, metadata_for(arena))
        self.assertEqual(verified_arena["starts_at_nairobi_date"], arena["event_start_date"])

    def test_rejects_nonfinal_wrong_title_and_wrong_date(self):
        source = runner.validate_manifest(load_manifest())[0]
        with self.assertRaisesRegex(runner.RunnerError, "not final"):
            runner.validate_metadata(source, metadata_for(source, finished=False))
        with self.assertRaisesRegex(runner.RunnerError, "identity mismatch"):
            runner.validate_metadata(source, metadata_for(source, name="Unrelated chess Swiss"))
        with self.assertRaisesRegex(runner.RunnerError, "date mismatch"):
            runner.validate_metadata(source, metadata_for(source, date="2026-08-21"))

    def test_rejects_fractional_participant_count(self):
        source = runner.validate_manifest(load_manifest())[0]
        metadata = metadata_for(source)
        metadata["nbPlayers"] = 3.9
        with self.assertRaisesRegex(runner.RunnerError, "integral number"):
            runner.validate_metadata(source, metadata)

    def test_start_time_accepts_epoch_millis_and_rejects_naive(self):
        stamp = runner.parse_start_time("2026-11-01T09:00:00Z")
        self.assertEqual(stamp.isoformat(), "2026-11-01T09:00:00+00:00")
        epoch_ms = int(stamp.timestamp() * 1000)
        self.assertEqual(runner.parse_start_time(epoch_ms), stamp)
        with self.assertRaisesRegex(runner.RunnerError, "must include a timezone"):
            runner.parse_start_time("2026-11-01T09:00:00")

    def test_requires_exact_unique_standings_rows_and_keeps_ties(self):
        rows = runner.parse_standings(rows_jsonl(3), expected_count=3)
        self.assertEqual([row["rank"] for row in rows], [1, 2, 3])
        tied = "\n".join([
            json.dumps({"rank": 1, "username": "A"}),
            json.dumps({"rank": 1, "username": "B"}),
            json.dumps({"rank": 3, "username": "C"}),
        ])
        self.assertEqual(len(runner.parse_standings(tied, 3)), 3)
        with self.assertRaisesRegex(runner.RunnerError, "completeness mismatch"):
            runner.parse_standings(rows_jsonl(2), expected_count=3)
        duplicates = rows_jsonl(2) + json.dumps({"rank": 3, "username": "PLAYER1"})
        with self.assertRaisesRegex(runner.RunnerError, "duplicate username"):
            runner.parse_standings(duplicates, expected_count=3)

    def test_rejects_impossible_ranks_and_missing_podium_coverage(self):
        impossible = "\n".join(json.dumps({"rank": rank, "username": f"P{rank}"}) for rank in (4, 5, 6))
        with self.assertRaisesRegex(runner.RunnerError, "exceeds nbPlayers"):
            runner.parse_standings(impossible, expected_count=3)
        no_first = "\n".join(json.dumps({"rank": rank, "username": f"P{i}"})
                                for i, rank in enumerate((2, 3, 3), start=1))
        with self.assertRaisesRegex(runner.RunnerError, "first-place rank"):
            runner.parse_standings(no_first, expected_count=3)
        uncovered = "\n".join(json.dumps({"rank": rank, "username": f"P{i}"})
                                for i, rank in enumerate((1, 4, 5, 5, 5), start=1))
        with self.assertRaisesRegex(runner.RunnerError, "top-three places"):
            runner.parse_standings(uncovered, expected_count=5)

    def test_request_gate_spaces_request_starts(self):
        clock = {"now": 0.0}
        delays = []

        def sleep(seconds):
            delays.append(seconds)
            clock["now"] += seconds

        gate = runner.RequestGate(1.5, monotonic=lambda: clock["now"], sleep=sleep)
        gate.wait()
        gate.wait()
        gate.wait()
        self.assertEqual(delays, [1.5, 1.5])

    def test_http_client_retries_only_within_fixed_bound(self):
        calls = []
        delays = []

        def always_429(request, timeout):
            calls.append(request.full_url)
            headers = email.message.Message()
            headers["Retry-After"] = "0"
            raise urllib.error.HTTPError(request.full_url, 429, "Too Many Requests", headers, None)

        client = runner.HttpClient(gate=NoopGate(), opener=always_429, sleep=delays.append)
        with self.assertRaisesRegex(runner.RunnerError, "HTTP 429"):
            client.get_text("https://lichess.org/api/swiss/BPx1rzaB")
        self.assertEqual(len(calls), runner.MAX_RETRIES + 1)
        self.assertEqual(client.request_count, runner.MAX_RETRIES + 1)

    def test_artifacts_are_full_and_mark_partial_runs_incomplete(self):
        manifest = load_manifest()
        sources = runner.validate_manifest(manifest)
        for client in (StubClient(), StubClient(fail_source_id="BPx1rzaB")):
            client.metadata_by_id = {
                source["source_id"]: json.dumps(metadata_for(source))
                for source in sources
            }
            with tempfile.TemporaryDirectory() as temp:
                result = runner.run(MANIFEST_PATH, Path(temp), client=client, worker_count=2)
                full = json.loads((Path(temp) / "full-standings.json").read_text())
                top = json.loads((Path(temp) / "top-three.json").read_text())
                run_manifest = json.loads((Path(temp) / "run-manifest.json").read_text())
                if client.fail_source_id:
                    self.assertFalse(result["complete"])
                    self.assertFalse(full["complete"])
                    self.assertEqual(full["included_successful_source_count"], 8)
                    self.assertEqual(run_manifest["failed_source_count"], 1)
                else:
                    self.assertTrue(result["complete"])
                    self.assertEqual(len(full["sources"]), 9)
                    self.assertTrue(all(len(source["standings"]) == 3 for source in full["sources"]))
                    self.assertEqual(len(top["sources"]), 9)
                    self.assertTrue(top["complete"])

    def test_rejects_worker_count_above_two(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaisesRegex(runner.RunnerError, "between 1 and 2"):
                runner.run(MANIFEST_PATH, Path(temp), client=StubClient(), worker_count=3)

    def test_clears_stale_artifacts_before_invalid_manifest_failure(self):
        with tempfile.TemporaryDirectory() as temp:
            output_dir = Path(temp) / "out"
            output_dir.mkdir()
            for filename in runner.ARTIFACT_FILENAMES:
                (output_dir / filename).write_text('{"complete": true}', encoding="utf-8")
            bad_manifest = Path(temp) / "bad.json"
            bad_manifest.write_text("not json", encoding="utf-8")
            with self.assertRaisesRegex(runner.RunnerError, "not valid JSON"):
                runner.run(bad_manifest, output_dir, client=StubClient())
            self.assertFalse(any((output_dir / filename).exists() for filename in runner.ARTIFACT_FILENAMES))

    def test_cli_output_directory_is_confined_to_runner_out(self):
        accepted = runner._validated_cli_output_dir(runner.REPO_ROOT / "out" / "online-standings")
        self.assertTrue(accepted.is_relative_to((runner.REPO_ROOT / "out").resolve()))
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaisesRegex(runner.RunnerError, "subdirectory of the runner repository's out"):
                runner._validated_cli_output_dir(Path(temp))


if __name__ == "__main__":
    unittest.main()
