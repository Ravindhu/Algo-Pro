"""The supervisor journal rotates once it is full, so it cannot grow forever."""
from pathlib import Path

from quant.engines.core import supervisor as sv


def test_small_journal_is_not_rotated(tmp_path: Path) -> None:
    target = tmp_path / "supervisor_journal.jsonl"
    target.write_text("x" * 100, encoding="utf-8")

    sv._rotate_journal_if_large(target, max_bytes=1000)

    assert target.exists()
    assert not (tmp_path / "supervisor_journal.jsonl.1").exists()


def test_full_journal_moves_aside_and_replaces_old_copy(tmp_path: Path) -> None:
    target = tmp_path / "supervisor_journal.jsonl"
    old_copy = tmp_path / "supervisor_journal.jsonl.1"
    old_copy.write_text("old", encoding="utf-8")
    target.write_text("y" * 2000, encoding="utf-8")

    sv._rotate_journal_if_large(target, max_bytes=1000)

    assert not target.exists()
    assert old_copy.read_text(encoding="utf-8") == "y" * 2000


def test_missing_journal_is_a_no_op(tmp_path: Path) -> None:
    sv._rotate_journal_if_large(tmp_path / "absent.jsonl", max_bytes=10)
    assert list(tmp_path.iterdir()) == []


def test_event_appends_to_a_fresh_journal_after_rotation(tmp_path: Path) -> None:
    target = tmp_path / "supervisor_journal.jsonl"
    target.write_text("z" * (sv.JOURNAL_MAX_BYTES + 1), encoding="utf-8")

    cfg = sv.SupervisorConfig(journal_path=str(target))
    s = sv.Supervisor(cfg, log=lambda _line: None)
    s._event("probe", note="after rotation")

    assert (tmp_path / "supervisor_journal.jsonl.1").exists()
    lines = target.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert '"kind": "probe"' in lines[0]
