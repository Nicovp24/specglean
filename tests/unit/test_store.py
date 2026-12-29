import sqlite3
from pathlib import Path

import pytest

from specglean.capture.model import Exchange
from specglean.capture.redact import Redactor
from specglean.store import Store, StoreError


def test_round_trip(tmp_path: Path) -> None:
    redactor = Redactor()
    location = redactor.location("https://shop.test/api/products/1?page=2")
    exchange = Exchange(
        method="GET",
        location=location,
        page=None,
        executed=True,
        status=200,
        response_body=redactor.shape({"items": [{"id": 1}], "next": None}),
    )
    with Store.open(tmp_path / "a.db") as store:
        session_id = store.start_session([location])
        store.add_exchange(session_id, exchange)
        store.add_blocked(session_id, "robots", "GET", "https://shop.test")
        store.add_blocked(session_id, "robots", "GET", "https://shop.test")
        store.finish_session(session_id, "completed")
    with Store.open(tmp_path / "a.db") as store:
        assert store.latest_session() == session_id
        assert store.exchanges(session_id) == [exchange]
        assert store.blocked(session_id)[0].count == 2
        row = store.session(session_id)
        assert row is not None
        assert (row.start, row.stop_reason) == ([location], "completed")
        assert store.session(99) is None


def test_refuses_foreign_files(tmp_path: Path) -> None:
    text = tmp_path / "notes.txt"
    text.write_text("not a database, just a long enough text file" * 5)
    other = tmp_path / "other.db"
    connection = sqlite3.connect(other)
    connection.execute("CREATE TABLE mine (id INTEGER)")
    connection.close()
    for path in (text, other):
        before = path.read_bytes()
        with pytest.raises(StoreError), Store.open(path):
            pass
        assert path.read_bytes() == before
