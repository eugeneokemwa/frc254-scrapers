#!/usr/bin/env python3
"""Fetch complete final standings for the fixed FRC254 Lichess event inventory.

Read-only runner: this script calls only public Lichess metadata/results GET
endpoints and writes local JSON artifacts. It never writes to the site repo,
updates podiums/result links, or merges standings.

Typical manual workflow invocation:
    python3 tools/fetch-online-standings.py \
      --manifest tools/online-standings-inputs.json \
      --out-dir out/online-standings
"""
from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import email.utils
import hashlib
import json
import math
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

REPO_ROOT = Path(__file__).resolve().parents[1]
ARTIFACT_FILENAMES = ("run-manifest.json", "full-standings.json", "top-three.json")
USER_AGENT = "FRC254-Lichess-Standings/1.0 (read-only; public tournament results)"
REQUEST_SPACING_SECONDS = 1.5
MAX_CONCURRENCY = 2
MAX_RETRIES = 2
REQUEST_TIMEOUT_SECONDS = 25
MAX_PLAYERS_PER_SOURCE = 10000
MAX_RESPONSE_BYTES = 15_000_000
RETRY_BACKOFF_SECONDS = (2.0, 4.0)
MAX_RETRY_AFTER_SECONDS = 120.0
EXPECTED_EVENT_IDS = {65, 156, 175, 179, 187, 188}
EXPECTED_SOURCES = {
    (65, "swiss", "BPx1rzaB"),
    (156, "swiss", "LpndV9Qo"),
    (156, "swiss", "VNCF1qiu"),
    (175, "arena", "Uoqx0lAs"),
    (179, "arena", "AeaJA8b9"),
    (179, "arena", "ygWXlAH8"),
    (179, "arena", "5IcbQBRn"),
    (187, "arena", "1Zn4WKk6"),
    (188, "arena", "NZwi8Sqh"),
}
EXPECTED_EVENT_DATA = {
    65: ("FRC254 AR3NA THURSDAYS v1", "2026-08-20", "2026-08-20", ("frc254", "ar3na", "thursdays")),
    156: ("Passion Sunday Rapid Chess Tournament", "2026-11-01", "2026-11-01", ("passion", "sunday", "rapid")),
    175: ("Fair Play Rapid Arena", "2026-11-05", "2026-11-05", ("fair", "play", "rapid")),
    179: ("Intervarsity Chess League (ICL)", "2026-11-06", "2026-11-20", ("intervarsity", "chess", "league")),
    187: ("Africa Midday Bullet Arena", "2026-11-22", "2026-11-22", ("africa", "midday", "bullet")),
    188: ("Fair Play Blitz Arena", "2026-11-21", "2026-11-21", ("fair", "play", "blitz")),
}
EXPECTED_SOURCE_LABELS = {
    (65, "swiss", "BPx1rzaB"): "Register",
    (156, "swiss", "LpndV9Qo"): "Open section",
    (156, "swiss", "VNCF1qiu"): "Beginner section",
    (175, "arena", "Uoqx0lAs"): "Join on Lichess",
    (179, "arena", "AeaJA8b9"): "Phase A (Blitz)",
    (179, "arena", "ygWXlAH8"): "Phase B (Rapid)",
    (179, "arena", "5IcbQBRn"): "Phase C (Blitz)",
    (187, "arena", "1Zn4WKk6"): "Join on Lichess",
    (188, "arena", "NZwi8Sqh"): "Join on Lichess",
}


class RunnerError(Exception):
    """A validation or source retrieval error safe to record in artifacts."""


class RequestGate:
    """Schedule all request starts at least `interval` apart across threads."""

    def __init__(self, interval: float, *, monotonic=time.monotonic, sleep=time.sleep):
        self.interval = interval
        self.monotonic = monotonic
        self.sleep = sleep
        self._lock = threading.Lock()
        self._next_start = 0.0

    def wait(self) -> None:
        with self._lock:
            now = self.monotonic()
            delay = max(0.0, self._next_start - now)
            self._next_start = max(now, self._next_start) + self.interval
        if delay:
            self.sleep(delay)


class HttpClient:
    """Small stdlib-only GET client with global spacing and bounded retries."""

    def __init__(self, *, gate: RequestGate | None = None, opener=None,
                 sleep=time.sleep, max_retries: int = MAX_RETRIES):
        self.gate = gate or RequestGate(REQUEST_SPACING_SECONDS)
        self.opener = opener or urllib.request.urlopen
        self.sleep = sleep
        self.max_retries = max_retries
        self._count_lock = threading.Lock()
        self.request_count = 0

    def _retry_after(self, header: str | None) -> float | None:
        if not header:
            return None
        try:
            return min(MAX_RETRY_AFTER_SECONDS, max(0.0, float(header)))
        except ValueError:
            try:
                when = email.utils.parsedate_to_datetime(header)
                if when.tzinfo is None:
                    when = when.replace(tzinfo=dt.timezone.utc)
                delta = (when - dt.datetime.now(dt.timezone.utc)).total_seconds()
                return min(MAX_RETRY_AFTER_SECONDS, max(0.0, delta))
            except (TypeError, ValueError, OverflowError):
                return None

    def get_text(self, url: str, accept: str = "application/json") -> str:
        request = urllib.request.Request(
            url,
            headers={"User-Agent": USER_AGENT, "Accept": accept},
            method="GET",
        )
        for attempt in range(self.max_retries + 1):
            self.gate.wait()
            with self._count_lock:
                self.request_count += 1
            try:
                with self.opener(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
                    body = response.read(MAX_RESPONSE_BYTES + 1)
                    if len(body) > MAX_RESPONSE_BYTES:
                        raise RunnerError(f"response exceeded {MAX_RESPONSE_BYTES} bytes")
                    return body.decode("utf-8", "strict")
            except urllib.error.HTTPError as exc:
                retryable = exc.code == 429 or 500 <= exc.code <= 599
                if not retryable or attempt >= self.max_retries:
                    raise RunnerError(f"HTTP {exc.code} for {url}") from exc
                delay = self._retry_after(exc.headers.get("Retry-After"))
                self.sleep(delay if delay is not None else RETRY_BACKOFF_SECONDS[min(attempt, len(RETRY_BACKOFF_SECONDS) - 1)])
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
                if attempt >= self.max_retries:
                    raise RunnerError(f"request failed for {url}: {type(exc).__name__}") from exc
                self.sleep(RETRY_BACKOFF_SECONDS[min(attempt, len(RETRY_BACKOFF_SECONDS) - 1)])
        raise RunnerError(f"request retries exhausted for {url}")


def _parse_date(value: Any, field: str) -> dt.date:
    if not isinstance(value, str):
        raise RunnerError(f"{field} must be an ISO date string")
    try:
        return dt.date.fromisoformat(value)
    except ValueError as exc:
        raise RunnerError(f"invalid ISO date in {field}: {value!r}") from exc


def validate_manifest(document: Any) -> list[dict[str, Any]]:
    """Validate exact owner-approved inventory; return normalized source inputs."""
    if not isinstance(document, dict) or document.get("schema_version") != 1:
        raise RunnerError("manifest must be an object with schema_version 1")
    if document.get("timezone") != "Africa/Nairobi":
        raise RunnerError("manifest timezone must remain Africa/Nairobi")
    events = document.get("events")
    if not isinstance(events, list) or len(events) != 6:
        raise RunnerError("manifest must contain exactly six event records")
    if document.get("expected_event_count") != 6 or document.get("expected_source_count") != 9:
        raise RunnerError("manifest count declarations must be 6 events and 9 sources")

    try:
        ZoneInfo(document["timezone"])
    except (ZoneInfoNotFoundError, KeyError) as exc:
        raise RunnerError("timezone database is missing Africa/Nairobi") from exc

    event_ids: set[int] = set()
    inputs: list[dict[str, Any]] = []
    source_keys: set[tuple[int, str, str]] = set()
    for event in events:
        if not isinstance(event, dict):
            raise RunnerError("every event entry must be an object")
        event_id = event.get("event_id")
        if not isinstance(event_id, int) or isinstance(event_id, bool) or event_id in event_ids:
            raise RunnerError("event_id values must be unique integers")
        if event_id not in EXPECTED_EVENT_DATA:
            raise RunnerError(f"event_id {event_id} is not in the fixed approved inventory")
        event_ids.add(event_id)
        title = event.get("title")
        if not isinstance(title, str) or not title.strip():
            raise RunnerError(f"event {event_id} has no title")
        start_date = _parse_date(event.get("start_date"), f"event {event_id} start_date")
        end_date = _parse_date(event.get("end_date"), f"event {event_id} end_date")
        expected_title, expected_start, expected_end, expected_terms = EXPECTED_EVENT_DATA[event_id]
        if (title, start_date.isoformat(), end_date.isoformat()) != (expected_title, expected_start, expected_end):
            raise RunnerError(f"event {event_id} title or date range differs from the fixed approved inventory")
        if end_date < start_date:
            raise RunnerError(f"event {event_id} date range is reversed")
        terms = event.get("title_terms")
        if not isinstance(terms, list) or not terms or not all(isinstance(term, str) and term for term in terms):
            raise RunnerError(f"event {event_id} must define non-empty title_terms")
        if tuple(term.casefold() for term in terms) != expected_terms:
            raise RunnerError(f"event {event_id} title_terms differ from the fixed approved inventory")
        sources = event.get("sources")
        if not isinstance(sources, list) or not sources:
            raise RunnerError(f"event {event_id} must contain source entries")

        for source in sources:
            if not isinstance(source, dict):
                raise RunnerError(f"event {event_id} source must be an object")
            kind = source.get("kind")
            if kind not in ("swiss", "arena"):
                raise RunnerError(f"event {event_id} source kind must be swiss or arena")
            url = source.get("url")
            if not isinstance(url, str):
                raise RunnerError(f"event {event_id} source URL must be a string")
            parsed = urlparse(url)
            expected_path = "swiss" if kind == "swiss" else "tournament"
            match = re.fullmatch(rf"/{expected_path}/([A-Za-z0-9]+)", parsed.path)
            if parsed.scheme != "https" or parsed.netloc != "lichess.org" or not match or parsed.query or parsed.fragment:
                raise RunnerError(f"unapproved Lichess source URL: {url!r}")
            source_id = match.group(1)
            key = (event_id, kind, source_id)
            if key in source_keys:
                raise RunnerError(f"duplicate source {url}")
            if key not in EXPECTED_SOURCES:
                raise RunnerError("source IDs/types do not match the fixed approved nine-source inventory")
            source_keys.add(key)
            label = source.get("label")
            if not isinstance(label, str) or not label.strip():
                raise RunnerError(f"source {url} needs a human-readable label")
            if label != EXPECTED_SOURCE_LABELS.get(key):
                raise RunnerError(f"source label for {url} differs from the fixed approved inventory")
            inputs.append({
                "event_id": event_id,
                "event_title": title,
                "event_start_date": start_date.isoformat(),
                "event_end_date": end_date.isoformat(),
                "title_terms": [term.casefold() for term in terms],
                "label": label,
                "kind": kind,
                "source_id": source_id,
                "source_url": url,
            })

    if event_ids != EXPECTED_EVENT_IDS:
        raise RunnerError(f"event ID inventory mismatch: {sorted(event_ids)}")
    if source_keys != EXPECTED_SOURCES:
        raise RunnerError("source IDs/types do not match the fixed approved nine-source inventory")
    if len(inputs) != 9:
        raise RunnerError(f"expected exactly nine source URLs, found {len(inputs)}")
    return inputs


def parse_start_time(value: Any) -> dt.datetime:
    """Accept API ISO timestamps or epoch milliseconds; reject ambiguous naive times."""
    if isinstance(value, bool) or value is None:
        raise RunnerError("metadata is missing a valid startsAt value")
    if isinstance(value, (int, float)) or (isinstance(value, str) and value.isdigit()):
        try:
            return dt.datetime.fromtimestamp(float(value) / 1000.0, tz=dt.timezone.utc)
        except (ValueError, OverflowError, OSError) as exc:
            raise RunnerError("metadata startsAt epoch is invalid") from exc
    if isinstance(value, str):
        try:
            parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise RunnerError("metadata startsAt timestamp is invalid") from exc
        if parsed.tzinfo is None:
            raise RunnerError("metadata startsAt must include a timezone")
        return parsed.astimezone(dt.timezone.utc)
    raise RunnerError("metadata startsAt has an unsupported type")


def parse_json(text: str, label: str) -> dict[str, Any]:
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise RunnerError(f"invalid JSON in {label}") from exc
    if not isinstance(payload, dict):
        raise RunnerError(f"{label} response must be a JSON object")
    return payload


def validate_metadata(source: dict[str, Any], metadata: dict[str, Any]) -> dict[str, Any]:
    """Require title, expected local date, non-zero player count, and finality."""
    name = metadata.get("fullName") or metadata.get("name")
    if not isinstance(name, str) or not name.strip():
        raise RunnerError("metadata does not contain a tournament name")
    title_tokens = set(re.findall(r"[a-z0-9]+", name.casefold()))
    missing_terms = [term for term in source["title_terms"] if term not in title_tokens]
    if missing_terms:
        raise RunnerError(f"metadata title identity mismatch; missing terms: {', '.join(missing_terms)}")

    starts_at = parse_start_time(metadata.get("startsAt"))
    timezone = ZoneInfo("Africa/Nairobi")
    local_day = starts_at.astimezone(timezone).date()
    first_day = dt.date.fromisoformat(source["event_start_date"])
    last_day = dt.date.fromisoformat(source["event_end_date"])
    if not first_day <= local_day <= last_day:
        raise RunnerError(
            f"event date mismatch: metadata date {local_day.isoformat()} outside "
            f"{first_day.isoformat()}..{last_day.isoformat()} Africa/Nairobi"
        )

    if source["kind"] == "swiss":
        final = metadata.get("status") == "finished"
    else:
        final = metadata.get("isFinished") is True
    if not final:
        final_label = "status=finished" if source["kind"] == "swiss" else "isFinished=true"
        raise RunnerError(f"source is not final ({final_label} required)")

    raw_count = metadata.get("nbPlayers")
    if isinstance(raw_count, bool):
        raise RunnerError("metadata nbPlayers is invalid")
    if isinstance(raw_count, int):
        player_count = int(raw_count)
    elif isinstance(raw_count, float) and math.isfinite(raw_count) and raw_count.is_integer():
        player_count = int(raw_count)
    elif isinstance(raw_count, str) and re.fullmatch(r"[0-9]+", raw_count.strip()):
        player_count = int(raw_count.strip())
    else:
        raise RunnerError("metadata nbPlayers must be an integral number")
    if player_count < 1:
        raise RunnerError("metadata nbPlayers must be greater than zero")
    if player_count > MAX_PLAYERS_PER_SOURCE:
        raise RunnerError(f"nbPlayers {player_count} exceeds safety cap {MAX_PLAYERS_PER_SOURCE}")

    return {
        "name": name,
        "starts_at_utc": starts_at.isoformat().replace("+00:00", "Z"),
        "starts_at_nairobi_date": local_day.isoformat(),
        "nb_players": player_count,
        "final": True,
    }


def _positive_int(value: Any, field: str) -> int:
    if isinstance(value, bool):
        raise RunnerError(f"standings row {field} must be a positive integer")
    if isinstance(value, int):
        number = int(value)
    elif isinstance(value, float) and math.isfinite(value) and value.is_integer():
        number = int(value)
    elif isinstance(value, str) and re.fullmatch(r"[0-9]+", value.strip()):
        number = int(value.strip())
    else:
        raise RunnerError(f"standings row {field} must be a positive integer")
    if number < 1:
        raise RunnerError(f"standings row {field} must be a positive integer")
    return number


def parse_standings(text: str, expected_count: int) -> list[dict[str, Any]]:
    """Require all expected unique rows and a plausible, covered top-three ranking."""
    if expected_count < 1:
        raise RunnerError("expected standings count must be positive")
    rows: list[dict[str, Any]] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            raw = json.loads(line)
        except json.JSONDecodeError as exc:
            raise RunnerError(f"invalid NDJSON standings row at line {line_no}") from exc
        if not isinstance(raw, dict):
            raise RunnerError(f"standings row at line {line_no} must be a JSON object")
        rank = _positive_int(raw.get("rank"), "rank")
        if rank > expected_count:
            raise RunnerError(f"standings row rank {rank} exceeds nbPlayers {expected_count}")
        username = raw.get("username")
        if not isinstance(username, str) or not username.strip():
            raise RunnerError(f"standings row at line {line_no} has no username")
        normalized_user = username.strip().casefold()
        if any(row["username"].casefold() == normalized_user for row in rows):
            raise RunnerError(f"duplicate username in standings: {username}")
        result: dict[str, Any] = {"rank": rank, "username": username.strip()}
        for key in ("title", "rating", "performance", "score", "points", "tieBreak"):
            value = raw.get(key)
            if value is not None and isinstance(value, (str, int, float)) and not isinstance(value, bool):
                result[key] = value
        if isinstance(raw.get("absent"), bool):
            result["absent"] = raw["absent"]
        rows.append(result)

    if len(rows) != expected_count:
        raise RunnerError(f"standings completeness mismatch: expected {expected_count} rows, received {len(rows)}")
    rows.sort(key=lambda row: (row["rank"], row["username"].casefold()))
    podium_rows = [row for row in rows if row["rank"] <= 3]
    if rows[0]["rank"] != 1:
        raise RunnerError("standings do not contain a first-place rank")
    if len(podium_rows) < min(3, expected_count):
        raise RunnerError("standings do not cover the expected top-three places")
    return rows


def api_urls(source: dict[str, Any], expected_count: int) -> tuple[str, str]:
    source_id = source["source_id"]
    if source["kind"] == "swiss":
        return (
            f"https://lichess.org/api/swiss/{source_id}",
            f"https://lichess.org/api/swiss/{source_id}/results?nb={expected_count}",
        )
    return (
        f"https://lichess.org/api/tournament/{source_id}",
        f"https://lichess.org/api/tournament/{source_id}/results?nb={expected_count}",
    )


def fetch_source(source: dict[str, Any], client: HttpClient) -> dict[str, Any]:
    """Retrieve and validate one source sequentially (metadata first, then standings)."""
    metadata_url, _ = api_urls(source, 1)
    metadata = parse_json(client.get_text(metadata_url), f"metadata for {source['source_url']}")
    verified_meta = validate_metadata(source, metadata)
    _, standings_url = api_urls(source, verified_meta["nb_players"])
    standings_text = client.get_text(standings_url, "application/x-ndjson")
    rows = parse_standings(standings_text, verified_meta["nb_players"])
    top_three = [row for row in rows if row["rank"] <= 3]
    return {
        "status": "SUCCEEDED",
        "event_id": source["event_id"],
        "event_title": source["event_title"],
        "source_label": source["label"],
        "kind": source["kind"],
        "source_id": source["source_id"],
        "source_url": source["source_url"],
        "metadata": verified_meta,
        "row_count": len(rows),
        "standings": rows,
        "top_three": top_three,
    }


def _atomic_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def _clear_previous_artifacts(output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    for filename in ARTIFACT_FILENAMES:
        path = output_dir / filename
        try:
            path.unlink()
        except FileNotFoundError:
            pass


def _validated_cli_output_dir(output_dir: Path) -> Path:
    root = REPO_ROOT.resolve()
    base = (REPO_ROOT / "out").resolve()
    if base == root or root not in base.parents:
        raise RunnerError("runner out directory must not resolve outside the runner repository")
    resolved = output_dir.resolve()
    if resolved == base or base not in resolved.parents:
        raise RunnerError("CLI output directory must be a subdirectory of the runner repository's out/")
    return resolved


def run(manifest_path: Path, output_dir: Path, *, client: HttpClient | None = None,
        worker_count: int = MAX_CONCURRENCY) -> dict[str, Any]:
    """Execute all fixed sources and always emit explicit completeness artifacts."""
    _clear_previous_artifacts(output_dir)
    if worker_count < 1 or worker_count > MAX_CONCURRENCY:
        raise RunnerError(f"worker_count must be between 1 and {MAX_CONCURRENCY}")
    manifest_bytes = manifest_path.read_bytes()
    try:
        manifest_doc = json.loads(manifest_bytes)
    except json.JSONDecodeError as exc:
        raise RunnerError("input manifest is not valid JSON") from exc
    sources = validate_manifest(manifest_doc)
    http = client or HttpClient()
    results_by_url: dict[str, dict[str, Any]] = {}

    def work(source: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        try:
            result = fetch_source(source, http)
        except Exception as exc:
            result = {
                "status": "FAIL",
                "event_id": source["event_id"],
                "event_title": source["event_title"],
                "source_label": source["label"],
                "kind": source["kind"],
                "source_id": source["source_id"],
                "source_url": source["source_url"],
                "error": str(exc) or type(exc).__name__,
            }
        return source["source_url"], result

    with concurrent.futures.ThreadPoolExecutor(max_workers=worker_count) as executor:
        futures = [executor.submit(work, source) for source in sources]
        for future in concurrent.futures.as_completed(futures):
            url, result = future.result()
            results_by_url[url] = result

    ordered = [results_by_url[source["source_url"]] for source in sources]
    successful = [result for result in ordered if result["status"] == "SUCCEEDED"]
    failed = [result for result in ordered if result["status"] != "SUCCEEDED"]
    complete = len(successful) == len(sources) and not failed
    run_manifest = {
        "schema_version": 1,
        "generated_at_utc": dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z"),
        "run_id": os.environ.get("GITHUB_RUN_ID"),
        "commit": os.environ.get("GITHUB_SHA"),
        "ref": os.environ.get("GITHUB_REF"),
        "complete": complete,
        "status": "SUCCEEDED" if complete else "FAIL",
        "expected_event_count": 6,
        "expected_source_count": 9,
        "successful_source_count": len(successful),
        "failed_source_count": len(failed),
        "request_count": http.request_count,
        "request_policy": {
            "max_concurrency": MAX_CONCURRENCY,
            "used_concurrency": worker_count,
            "minimum_request_spacing_seconds": REQUEST_SPACING_SECONDS,
            "max_retries": MAX_RETRIES,
            "timeout_seconds": REQUEST_TIMEOUT_SECONDS,
            "max_players_per_source": MAX_PLAYERS_PER_SOURCE,
        },
        "input_manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
        "sources": [
            {key: value for key, value in result.items() if key not in ("standings", "top_three")}
            for result in ordered
        ],
    }
    full_standings = {
        "schema_version": 1,
        "complete": complete,
        "expected_source_count": 9,
        "included_successful_source_count": len(successful),
        "sources": [
            {key: value for key, value in result.items() if key != "top_three"}
            for result in successful
        ],
    }
    podiums = {
        "schema_version": 1,
        "complete": complete,
        "expected_source_count": 9,
        "included_successful_source_count": len(successful),
        "sources": [
            {key: value for key, value in result.items() if key not in ("standings", "row_count")}
            for result in successful
        ],
    }
    _atomic_json(output_dir / "run-manifest.json", run_manifest)
    _atomic_json(output_dir / "full-standings.json", full_standings)
    _atomic_json(output_dir / "top-three.json", podiums)
    return run_manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=REPO_ROOT / "tools/online-standings-inputs.json")
    parser.add_argument("--out-dir", type=Path, default=REPO_ROOT / "out/online-standings")
    parser.add_argument("--workers", type=int, default=MAX_CONCURRENCY,
                        help=f"source concurrency (maximum {MAX_CONCURRENCY})")
    args = parser.parse_args(argv)
    try:
        output_dir = _validated_cli_output_dir(args.out_dir)
        result = run(args.manifest, output_dir, worker_count=args.workers)
    except Exception as exc:
        print(f"runner setup failed: {exc}", file=sys.stderr)
        return 2
    print(
        f"Lichess standings: {result['successful_source_count']}/{result['expected_source_count']} "
        f"sources complete; requests={result['request_count']}; status={result['status']}"
    )
    print(f"Artifacts: {output_dir}")
    return 0 if result["complete"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
