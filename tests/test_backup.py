"""The backup in a second place, what the person sees when it is not made, and bringing it back."""
import contextlib
import json
import os
import shutil
import sqlite3
import zipfile

import pytest
from conftest import SAMPLES
from fake_ollama import RECEIPT
from fastapi.testclient import TestClient
from test_energy import pdf

from hesb_lens import backup
from hesb_lens.db import Store
from hesb_lens.web.app import create_app


def open_app(settings):
    app = create_app(settings, start_worker=False)
    c = TestClient(app, base_url="http://127.0.0.1:8765")
    c.store, c.worker, c.backup = app.state.store, app.state.worker, app.state.backup
    return c


@pytest.fixture
def usb(tmp_path):
    (tmp_path / "usb").mkdir()
    return tmp_path / "usb"


@pytest.fixture
def client(settings, ollama):
    ollama.replies = [RECEIPT, {"category": "Groceries", "items": []}]
    c = open_app(settings)
    c.post("/upload", files={"files": ("receipt.png", (SAMPLES / "receipt.png").read_bytes())})
    c.worker.step()
    return c


def zips(usb):
    return sorted((usb / backup.FOLDER).glob("*.zip"))


def add(store, n):
    data = f"file {n}".encode()
    return store.add(f"{n}.png", backup.hashlib.sha256(data).hexdigest(), data)


def due(b):
    b._next = 0.0
    return b.look()


def test_a_backup_is_made_by_itself_and_only_when_something_changed(client, usb):
    b = client.backup
    assert b.state()["level"] == "off" and not b.look()
    assert b.choose(str(usb)) == "" and b.look()
    assert len(zips(usb)) == 1 and b.state()["level"] == "good"
    with zipfile.ZipFile(zips(usb)[0]) as z:
        names = set(z.namelist())
        assert {"data/hesb-lens.db", "data/documents/1/original", "data/documents/1/page-0.jpg", "data/documents/1/reading.json"} <= names
        assert z.read("data/documents/1/original") == (SAMPLES / "receipt.png").read_bytes()
    assert not due(b) and len(zips(usb)) == 1
    client.store.approve_ready()
    b._next = backup.time.monotonic() + 100
    assert not b.look() and b.state()["level"] == "soon"
    assert due(b) and b.state()["level"] == "good" and len(zips(usb)) == 2
    assert not list(client.store.folder.glob(backup.TEMP + "*"))


def test_an_unplugged_drive_is_shown_on_every_page_and_caught_up_later(client, usb, tmp_path):
    b = client.backup
    b.choose(str(usb)), b.look()
    usb.rename(tmp_path / "pocket")
    b.look()
    assert b.state()["level"] == "good" and "not plugged in now" in client.get("/backup").text  # nothing is at risk yet
    client.store.approve_ready()
    b.look()
    assert b.state()["level"] == "bad" and "not there" in b.state()["problem"]
    for url in ("/overview", "/documents", "/energy", "/settings"):
        text = client.get(url).text
        assert '<b>No backup was made.</b>' in text and 'id="saving" role="status" >' in text, url
    assert "No backup was made" in client.get("/backup").text
    assert client.get("/status").json()["backup"]["level"] == "bad"
    (tmp_path / "pocket").rename(usb)
    assert b.look() and b.state()["level"] == "good" and len(zips(usb)) == 2  # at once, without waiting
    assert 'role="status" hidden' in client.get("/overview").text


def test_another_drive_letter_is_found_and_another_drive_is_not_used(client, tmp_path, monkeypatch):
    e, f = tmp_path / "E", tmp_path / "F"
    e.mkdir(), f.mkdir()
    monkeypatch.setattr(backup, "drives", lambda: [(str(e), "ONE"), (str(f), "TWO")])
    b = client.backup
    assert b.choose(str(e)) == "" and b.look()
    f.rmdir(), e.rename(f), e.mkdir()  # the same drive has another letter, and a strange one took its old letter
    client.store.approve_ready()
    assert due(b) and b.state()["place"].startswith(str(f)) and not list(e.iterdir())
    shutil.rmtree(f), f.mkdir()  # pulled out, and another drive took this letter too
    client.store.requeue(1)
    assert not due(b) and "another one" in b.state()["problem"] and not list(e.iterdir())


def test_a_drive_that_goes_away_halfway_leaves_no_false_backup(client, usb, monkeypatch):
    b = client.backup
    b.choose(str(usb))
    real = os.fsync
    monkeypatch.setattr(backup.os, "fsync", lambda n: (_ for _ in ()).throw(OSError(5, "Input/output error")))
    assert not b.look() and b.state()["level"] == "bad" and "Input/output error" in b.state()["problem"]
    assert not list((usb / backup.FOLDER).glob("*.zip*"))
    monkeypatch.setattr(backup.os, "fsync", real)
    (usb / backup.FOLDER / "HESB-Lens-2026-01-01-01.01.01.zip.part").write_bytes(b"half")
    assert due(b) and not list((usb / backup.FOLDER).glob("*.part"))


def test_a_full_drive_and_a_deleted_backup(client, usb, monkeypatch):
    b = client.backup
    b.choose(str(usb))
    monkeypatch.setattr(backup.shutil, "disk_usage", lambda p: shutil._ntuple_diskusage(10, 9, 1))
    assert not b.look() and "not enough room" in b.state()["problem"] and not zips(usb)
    monkeypatch.undo()
    assert due(b)
    zips(usb)[0].unlink()
    assert due(b) and len(zips(usb)) == 1


def test_places_that_make_no_sense_are_refused(client, usb, tmp_path):
    for bad in ("", "usb", str(tmp_path / "nothing"), str(client.store.folder), str(client.store.folder / "documents"), str(backup.ROOT)):
        assert client.backup.choose(bad), bad
    r = client.post("/backup/place", data={"other": str(tmp_path / "nothing")})
    assert "cannot open" in r.text and client.backup.state()["level"] == "off"
    assert client.post("/backup/place", data={"place": str(usb)}, follow_redirects=False).status_code == 303
    client.backup.look()
    assert "same disk" in client.get("/backup").text and "not locked with a password" in client.get("/backup").text
    one = tmp_path / "OneDrive - School"
    one.mkdir()
    client.backup.choose(str(one)), client.backup.look()
    text = client.get("/backup").text
    assert "HESB Lens cannot see whether that worked" in text and "same disk" not in text


def test_restore_brings_everything_back_on_a_new_computer(client, usb, settings, tmp_path):
    client.store.save_folder("Kitchen")
    client.store.approve_ready()
    before = client.store.document(1)
    client.backup.choose(str(usb)), client.backup.look()

    new = settings.model_copy(update={"data_dir": tmp_path / "new"})
    c = open_app(new)
    assert c.backup.choose(str(usb)) == "" and not c.backup.look()  # an empty HESB Lens makes no backup beside real ones
    assert "Waiting for your choice" in c.get("/backup").text and len(zips(usb)) == 1
    name = zips(usb)[0].name
    assert c.post("/backup/restore", data={"file": name}, follow_redirects=False).status_code == 303
    assert "is ready" in c.get("/backup").text and "Close HESB Lens and open it again" in c.get("/overview").text and not c.store.document(1)
    add(c.store, 5)  # added after the choice: it is set aside, not lost

    c = open_app(new)
    after = c.store.document(1)
    assert after == before and c.store.folders()[0]["name"] == "Kitchen"
    assert (c.store.dir(1) / "original").read_bytes() == (SAMPLES / "receipt.png").read_bytes() and c.get("/documents/1/page/0.jpg").status_code == 200
    assert "is back" in c.get("/backup").text and c.backup.waiting() is None
    aside = next(new.data_dir.glob(backup.ASIDE + "*"))
    assert Store(aside).counts()["queued"] == 1 and (aside / "documents/1/original").read_bytes() == b"file 5"
    assert "is back" not in open_app(new).get("/backup").text


def test_a_restore_that_was_cut_off_goes_on(client, usb, settings, monkeypatch):
    client.backup.choose(str(usb)), client.backup.look()
    client.store.delete(1)
    add(client.store, 7)
    name = zips(usb)[0].name
    real, moves = backup._move, []

    def cut(old, new):
        moves.append(old.name)
        if len(moves) == stop:
            raise KeyboardInterrupt
        real(old, new)

    for stop in range(1, 6):
        assert client.backup.prepare(name) == ""
        moves.clear()
        monkeypatch.setattr(backup, "_move", cut)
        with contextlib.suppress(KeyboardInterrupt):  # without a WAL file there are fewer moves
            backup.finish_restore(settings.data_dir)
        monkeypatch.setattr(backup, "_move", real)
        backup.finish_restore(settings.data_dir)
        store = Store(settings.data_dir)
        assert store.document(1)["name"] == "receipt.png" and (store.dir(1) / "original").read_bytes() == (SAMPLES / "receipt.png").read_bytes()
        assert not (settings.data_dir / backup.READY).exists()
        shutil.rmtree(next(settings.data_dir.glob(backup.ASIDE + "*")))


def test_damaged_newer_and_foreign_files_change_nothing(client, usb, monkeypatch):
    b = client.backup
    b.choose(str(usb)), b.look()
    good = zips(usb)[0]
    data = bytearray(good.read_bytes())
    at = data.find((SAMPLES / "receipt.png").read_bytes()[:200])
    data[at + 500] ^= 255
    bad = good.with_name("HESB-Lens-2026-01-02-03.04.05.zip")
    bad.write_bytes(data)
    assert "damaged" in b.prepare(bad.name) and b.waiting() is None
    for name in ("../x.zip", "HESB-Lens-2026-01-02-03.04.06.zip", ""):
        assert "cannot be opened" in b.prepare(name)
    with zipfile.ZipFile(good) as z, zipfile.ZipFile(bad, "w") as out:  # a document is missing, and one file wants to leave the folder
        for i in z.namelist():
            if not i.endswith("original"):
                out.writestr(i, z.read(i))
        out.writestr("data/documents/1/../../../evil", b"x")
    assert "a document is missing" in b.prepare(bad.name) and not list(client.store.folder.parent.rglob("evil"))
    monkeypatch.setattr(backup, "__version__", "7.0.0")
    assert "Install the newer version" in b.prepare(good.name)
    assert b.waiting() is None and client.store.document(1) and not list(client.store.folder.glob(backup.TEMP + "*"))
    monkeypatch.undo()
    assert b.prepare(good.name) == "" and b.waiting()
    client.post("/backup/restore/cancel")
    assert b.waiting() is None and backup.finish_restore(client.store.folder) is None and client.store.document(1)


def test_old_backups_are_tidied_but_never_those_of_another_computer(client, usb):
    b = client.backup
    b.choose(str(usb)), b.look()
    folder = usb / backup.FOLDER

    def fake(day, hour, source):
        with zipfile.ZipFile(folder / f"HESB-Lens-2026-11-{day:02d}-{hour:02d}.00.00.zip", "w") as z:
            z.writestr(backup.ABOUT, json.dumps({"made_at": f"2026-11-{day:02d}T{hour:02d}:00:00", "documents": 1, "version": "7.25.0", "source": source}))
    for day in range(1, 11):
        fake(day, 9, b.memory["source"]), fake(day, 18, b.memory["source"])
    fake(1, 1, "other")
    b._tidy(folder)
    left = [f.name[10:-4] for f in zips(usb)]
    assert "2026-11-01-01.00.00" in left and len(left) == 9  # the other one, today, the evening of 6 days, and one more to have the 3 newest
    assert {f"2026-11-{d:02d}-18.00.00" for d in range(5, 11)} <= set(left) and "2026-11-10-09.00.00" in left


def test_one_damaged_document_does_not_stop_the_backup(client, usb):
    add(client.store, 2)
    (client.store.dir(1) / "original").write_bytes(b"broken")
    b = client.backup
    b.choose(str(usb))
    assert b.look() and b.state()["last"]["missing"] == [1]
    assert "stored file of document 1" in client.get("/backup").text and b.prepare(zips(usb)[0].name) == ""


def test_a_document_deleted_during_the_backup(client, usb, monkeypatch):
    add(client.store, 2)
    b, real = client.backup, backup.Backup._add
    monkeypatch.setattr(backup.Backup, "_add", lambda self, z, i, sha, name: (i == 2 and self.store.delete(2), real(self, z, i, sha, name))[1])
    b.choose(str(usb))
    assert b.look() and b.state()["last"]["documents"] == 1 and len(zips(usb)) == 1


def test_stop_and_damaged_database(client, usb):
    b = client.backup
    b.choose(str(usb)), b.look()
    b.ask()
    assert b._asked and b.state()["working"]
    size = client.store.path.stat().st_size
    with client.store.connect() as c:
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    whole = client.store.path.read_bytes()
    client.store.path.write_bytes(whole[:5000] + b"\xff" * (size - 5000))
    assert not b.look(True) and "could not be read" in b.state()["problem"] and len(zips(usb)) == 1
    client.store.path.write_bytes(whole)
    client.post("/backup/stop")
    assert b.state()["level"] == "off" and len(zips(usb)) == 1 and sqlite3.connect(client.store.path).execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 1


def test_bills_that_came_out_of_one_pdf_are_whole(client, usb, settings):
    """They have the fingerprint of the whole PDF, not of their own file."""
    many = pdf("Tempoh Bil 01.11.2024 - 30.11.2024 kWh", "page two", "Tempoh Bil 01.12.2024 - 31.12.2024")
    for n, name in enumerate(("bills.pdf", "a very long name " * 15 + ".pdf")):
        client.post("/upload", files={"files": (name, many + b"\n" * n)})
    ids = [d["id"] for d in client.store.documents()[0] if d["id"] > 1]
    assert len(ids) == 4
    b = client.backup
    b.choose(str(usb))
    assert b.look() and b.state()["last"]["missing"] == [] and "missing or damaged" not in client.get("/backup").text
    good = zips(usb)[0]
    assert b.prepare(good.name) == "" and b.waiting()["documents"] == 5
    b.cancel()
    bad = good.with_name("HESB-Lens-2026-01-02-03.04.05.zip")
    with zipfile.ZipFile(good) as z, zipfile.ZipFile(bad, "w") as out:  # another whole PDF in the place of one bill
        for i in z.namelist():
            out.writestr(i, pdf("another bill") if i == f"data/documents/{ids[0]}/original" else z.read(i))
    assert "a document is missing" in b.prepare(bad.name) and b.waiting() is None
    (client.store.dir(ids[1]) / "original").write_bytes(b"broken")
    (client.store.dir(ids[2]) / "original").unlink()
    b.ask()
    assert b.look(True) and sorted(b.state()["last"]["missing"]) == sorted(ids[1:3])
