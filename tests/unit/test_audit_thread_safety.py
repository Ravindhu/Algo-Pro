"""Audit log is written from several dashboard daemon threads at once.

Flow stage: Audit log
Status: IMPLEMENTED 2026-11-30

Two defects the full suite surfaced as a PytestUnhandledThreadExceptionWarning:
1. Concurrent AuditLog.append calls interleaved and split a hash-chained record,
   corrupting the file for every later read_all().
2. holiday_refresh.refresh() advertises "never raises", but its error path called
   audit_append, which could raise on a corrupt/contended file and escape the thread.
"""
import json
import threading

from quant.audit.log import AuditLog
from quant.data import holiday_refresh as hr


def test_concurrent_appends_keep_the_chain_readable_and_valid(tmp_path):
    path = tmp_path / "audit.jsonl"
    AuditLog(path)  # create file
    workers = 8
    per_worker = 40

    def writer(tag):
        for i in range(per_worker):
            AuditLog(path).append("event", {"tag": tag, "i": i})

    threads = [threading.Thread(target=writer, args=(t,)) for t in range(workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    log = AuditLog(path)
    rows = log.read_all()                      # must not raise on "Extra data"
    assert len(rows) == workers * per_worker   # no lost or merged lines
    assert log.verify() is True                # hash chain intact end to end


def test_refresh_never_raises_even_when_audit_append_raises(tmp_path):
    """A failing audit write in the error path must not escape the refresh thread."""
    csv_path = tmp_path / "holidays.csv"
    csv_path.write_text("date,exchange,name\n2026-12-25,NSE,Christmas\n", encoding="utf-8")

    def broken_audit(kind, data):
        raise ValueError("audit file corrupt")

    def boom(year):
        raise OSError("OpenAlgo unreachable")

    res = hr.refresh(
        hr.dt.datetime.now(hr.IST), base_url="http://x", api_key_provider=lambda: "k",
        csv_path=csv_path, state_path=tmp_path / "state.json",
        audit_append=broken_audit, payload_fn=boom,
    )
    assert res["status"] == "failed"           # reported, not raised
    assert json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))["popup_required"] is True
