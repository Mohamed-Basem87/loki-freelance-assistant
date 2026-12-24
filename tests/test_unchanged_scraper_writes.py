"""Regression tests for skipping unchanged scraper snapshot writes.

The Upwork cycle rewrites its entire historical snapshot every 60 seconds even
when no record changed. These tests pin the change-aware write path while
preserving diagnostics, reporting, and the uncapped merged history.
"""
import asyncio
import json
import os

import pytest

from scraper import direct_common, upwork_scraper
from scraper.direct_common import atomic_write_json, write_json_if_changed


def _upwork_job(index, title=None):
    return {
        "Platform": "Upwork",
        "Source": "Upwork",
        "Link": f"https://www.upwork.com/jobs/~{index:06d}",
        "Title": title or f"Project {index}",
        "Description": f"Description for project {index}",
        "Company": f"Client {index}",
        "_discovered_ts": 1_700_000_000.0 + index,
    }


def _stub_upwork_cycle(monkeypatch, tmp_path, jobs, alert=None):
    """Wire upwork.run() to fake HTTP/discovery and isolated runtime files."""
    output = tmp_path / "upwork_jobs.json"
    state = tmp_path / "upwork_seen_jobs_state.json"
    monkeypatch.setattr(upwork_scraper, "OUTPUT_FILE", output)
    monkeypatch.setattr(upwork_scraper, "STATE_FILE", state)

    async def fake_scrape():
        if alert:
            upwork_scraper.DISCOVERY_ALERTS.append(alert)
        return list(jobs)

    async def fake_details(items):
        return items

    monkeypatch.setattr(upwork_scraper, "scrape_upwork", fake_scrape)
    monkeypatch.setattr(upwork_scraper, "scrape_upwork_details", fake_details)
    monkeypatch.setattr(
        upwork_scraper,
        "filter_fresh_jobs",
        lambda items, **kwargs: (list(items), []),
    )
    monkeypatch.setattr(upwork_scraper, "to_output_schema", lambda items: list(items))
    return output, state


class _WriteCounter:
    """Count real atomic-write primitives without changing their behavior."""

    def __init__(self, monkeypatch):
        self.replaces = []
        self.fsyncs = 0
        self.serialized_writes = 0
        real_replace = os.replace
        real_fsync = os.fsync
        real_serialized_write = direct_common._atomic_write_serialized_json

        def counting_replace(src, dst, *args, **kwargs):
            self.replaces.append((os.fspath(src), os.fspath(dst)))
            return real_replace(src, dst, *args, **kwargs)

        def counting_fsync(fd, *args, **kwargs):
            self.fsyncs += 1
            return real_fsync(fd, *args, **kwargs)

        def counting_serialized_write(path, serialized):
            self.serialized_writes += 1
            return real_serialized_write(path, serialized)

        monkeypatch.setattr(os, "replace", counting_replace)
        monkeypatch.setattr(os, "fsync", counting_fsync)
        monkeypatch.setattr(
            direct_common, "_atomic_write_serialized_json", counting_serialized_write
        )


def _forbid_atomic_write(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("atomic_write_json must not be called for unchanged data")

    monkeypatch.setattr(upwork_scraper, "atomic_write_json", forbidden)
    monkeypatch.setattr(direct_common, "atomic_write_json", forbidden)


def _cycle_end_result(capsys):
    lines = capsys.readouterr().out.splitlines()
    cycle_lines = [line for line in lines if line.startswith("[Upwork] cycle_end ")]
    assert len(cycle_lines) == 1
    return json.loads(cycle_lines[0].split("cycle_end ", 1)[1]), lines


def test_unchanged_upwork_snapshot_skips_write_but_keeps_diagnostics(
    monkeypatch, tmp_path, capsys
):
    job = _upwork_job(1)
    output, state = _stub_upwork_cycle(monkeypatch, tmp_path, [job], alert="probe alert")
    atomic_write_json(output, [job])
    original_bytes = output.read_bytes()
    original_mtime_ns = output.stat().st_mtime_ns

    counter = _WriteCounter(monkeypatch)
    _forbid_atomic_write(monkeypatch)

    result = asyncio.run(upwork_scraper.run())

    assert counter.serialized_writes == 0
    assert counter.replaces == []
    assert counter.fsyncs == 0
    assert output.read_bytes() == original_bytes
    assert output.stat().st_mtime_ns == original_mtime_ns

    diagnostics, lines = _cycle_end_result(capsys)
    assert result == diagnostics
    assert set(result) == {
        "platform",
        "source_id",
        "discovered",
        "fresh",
        "output",
        "snapshot_total",
        "new_since_last_run",
        "alerts",
        "duration_seconds",
    }
    assert result["platform"] == "Upwork"
    assert result["source_id"] == "upwork"
    assert result["discovered"] == 1
    assert result["fresh"] == 1
    assert result["output"] == 1
    assert result["snapshot_total"] == 1
    assert result["new_since_last_run"] == 1
    assert result["alerts"] == ["probe alert"]
    assert isinstance(result["duration_seconds"], (int, float))
    assert any("[Cross-run tracking] New vs. previous polls:" in line for line in lines)
    assert "[ALERT] probe alert" in lines
    assert json.loads(state.read_text(encoding="utf-8")) == [
        f"{job['Platform']}|{job['Link']}"
    ]


def test_changed_upwork_snapshot_writes_new_records(monkeypatch, tmp_path, capsys):
    old_job = _upwork_job(1)
    new_job = _upwork_job(2)
    output, _ = _stub_upwork_cycle(monkeypatch, tmp_path, [old_job, new_job])
    atomic_write_json(output, [old_job])

    counter = _WriteCounter(monkeypatch)

    result = asyncio.run(upwork_scraper.run())

    assert counter.serialized_writes == 1
    assert len(counter.replaces) == 1
    assert counter.fsyncs >= 1
    # _merge_snapshot puts fresh records first, then unseen existing records.
    assert json.loads(output.read_text(encoding="utf-8")) == [old_job, new_job]
    assert result["snapshot_total"] == 2
    assert result["new_since_last_run"] == 2
    assert list(tmp_path.glob(".*.tmp")) == []


def test_malformed_existing_snapshot_is_repaired(monkeypatch, tmp_path, capsys):
    job = _upwork_job(7)
    output, _ = _stub_upwork_cycle(monkeypatch, tmp_path, [job])
    output.write_text('[{"Link": "https://www.upwork.com/jobs/~broken"', encoding="utf-8")

    counter = _WriteCounter(monkeypatch)

    result = asyncio.run(upwork_scraper.run())

    assert counter.serialized_writes == 1
    assert len(counter.replaces) == 1
    assert json.loads(output.read_text(encoding="utf-8")) == [job]
    assert result["snapshot_total"] == 1


def test_write_json_if_changed_preserves_utf8_and_atomic_replacement(
    monkeypatch, tmp_path
):
    payload = {
        "title": "تطوير تطبيق بالذكاء الاصطناعي — 日本語 🚀",
        "notes": ["café", "مرحبا", "中文测试"],
    }
    target = tmp_path / "nested" / "multilingual.json"
    counter = _WriteCounter(monkeypatch)

    assert write_json_if_changed(target, payload) is True
    assert counter.serialized_writes == 1
    assert len(counter.replaces) == 1
    src, dst = counter.replaces[0]
    assert os.path.dirname(src) == os.path.dirname(dst) == str(target.parent)
    expected = json.dumps(payload, ensure_ascii=False, indent=2)
    assert target.read_text(encoding="utf-8") == expected
    assert "تطوير تطبيق" in target.read_text(encoding="utf-8")
    assert list(target.parent.glob(".*.tmp")) == []

    assert write_json_if_changed(target, payload) is False
    assert counter.serialized_writes == 1
    assert len(counter.replaces) == 1

    updated = dict(payload, title="مهمة جديدة — Updated")
    assert write_json_if_changed(target, updated) is True
    assert counter.serialized_writes == 2
    assert len(counter.replaces) == 2
    assert json.loads(target.read_text(encoding="utf-8")) == updated

    # Unreadable (invalid UTF-8) existing files are replaced too.
    target.write_bytes(b"\xff\xfe\x00not-utf8")
    assert write_json_if_changed(target, payload) is True
    assert json.loads(target.read_text(encoding="utf-8")) == payload


@pytest.mark.parametrize("existing_count", [1001, 1200])
def test_upwork_merged_history_has_no_final_cap(
    monkeypatch, tmp_path, capsys, existing_count
):
    existing = [_upwork_job(i) for i in range(existing_count)]
    fresh = [_upwork_job(existing_count + i) for i in range(5)]
    output, _ = _stub_upwork_cycle(monkeypatch, tmp_path, fresh)
    atomic_write_json(output, existing)
    assert len(upwork_scraper._merge_snapshot(existing, fresh)) == existing_count + 5

    counter = _WriteCounter(monkeypatch)

    result = asyncio.run(upwork_scraper.run())

    assert counter.serialized_writes == 1
    written = json.loads(output.read_text(encoding="utf-8"))
    assert len(written) == existing_count + 5
    assert result["snapshot_total"] == existing_count + 5
    assert {record["Link"] for record in written} == {
        job["Link"] for job in existing + fresh
    }
