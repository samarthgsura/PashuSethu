"""Ear tag scanner (TESTING.md, FF). Reading real pictures is checked in a browser; these tests guard what it relies on."""
import shutil
import subprocess
from pathlib import Path

import pytest
from sqlalchemy import text

from test_outbreaks import as_person

STATIC = Path(__file__).parent.parent / "app" / "static"
SCAN = (STATIC / "scan.js").read_text(encoding="utf-8")


def found(api, tag):
    answer = api.get("/animals", params={"ear_tag": tag})
    assert answer.status_code == 200
    return [a["animal_id"] for a in answer.json()["animals"]]


def test_FF1_a_scanned_tag_finds_only_your_own_animals(visitor):
    tags = dict(visitor.db.execute(text("SELECT animal_id, ear_tag FROM animals")).all())
    assert found(as_person(visitor, "farmer", 1), tags[1]) == [1]
    assert found(visitor, tags[3]) == []  # Geetha's cow: Ramesh does not even learn that the tag exists
    assert found(as_person(visitor, "paravet", 1), tags[2]) == [2] and found(visitor, tags[3]) == []
    visitor.cookies.clear()
    assert visitor.get("/animals", params={"ear_tag": tags[1]}).status_code == 401


def test_FF2_page_files(visitor):
    page = visitor.get("/admin")
    order = [page.text.index(f"/{name}.js") for name in ("admin", "barcode", "scan")]
    assert order == sorted(order)
    for name in ("barcode.js", "scan.js"):
        answer = visitor.get(f"/{name}")
        assert answer.status_code == 200 and answer.headers["content-type"].startswith("text/javascript")
    assert "unsafe" not in page.headers["content-security-policy"]


def test_FF3_pictures_never_leave_the_device():
    code = SCAN + (STATIC / "barcode.js").read_text(encoding="utf-8")
    for way_out in ("fetch(", "api(", "ask(", "XMLHttpRequest", "sendBeacon", "toDataURL", "toBlob", "http"):
        assert way_out not in code, way_out


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node.js")
def test_FF4_reads_barcodes():
    """Turned, dark and noisy barcodes are read; wrong, hidden or other barcodes are refused. See scanner_check.js."""
    done = subprocess.run(["node", str(Path(__file__).parent / "scanner_check.js")], capture_output=True, text=True, timeout=120)
    assert done.stdout.strip() == "ok", done.stdout + done.stderr
