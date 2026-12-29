import pytest

from tools.jury import invite, update
from tools.pack import check


def test_invite_encoding(tmp_path):
    url, phrase = invite("whatsapp:+15550100001", "join sample-only")
    assert url == "https://wa.me/15550100001?text=join%20sample-only"
    (tmp_path / "README").mkdir()
    paths = [tmp_path / "README.md", tmp_path / "README/README.md"]
    for p in paths:
        p.write_text("<!-- LIVE:BEGIN -->\n<!-- LIVE:END -->")
    update(tmp_path, url, phrase)
    assert all(
        phrase in p.read_text("utf8") and url in p.read_text("utf8") for p in paths
    )
    assert (tmp_path / "LIVE_DEMO.txt").read_text("utf8").splitlines()[0] == url
    update(tmp_path, "", "")
    assert not any(url in p.read_text("utf8") for p in paths)


def test_no_placeholder():
    assert invite("", "") == ("", "")
    with pytest.raises(ValueError):
        invite("+12345678901", "bad phrase")


def test_no_secrets():
    with pytest.raises(ValueError):
        check("file", b"sk-" + b"a" * 30, [])
    with pytest.raises(ValueError):
        check("file", b"value=12345678", [b"12345678"])
