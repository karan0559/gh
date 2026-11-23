"""The dataset fetcher: safe extraction and the no-token path. No network is used."""

from __future__ import annotations

import io
import zipfile

import pytest

from scripts.fetch_olist import EXPECTED_FILES, extract, main


def archive(names: list[str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        for name in names:
            bundle.writestr(name, "a,b\n1,2\n")
    return buffer.getvalue()


def test_only_the_expected_files_are_extracted_flat(tmp_path):
    names = [*sorted(EXPECTED_FILES), "../../evil.csv", "nested/extra.txt"]
    written = extract(archive(names), tmp_path / "out")
    assert set(written) == EXPECTED_FILES
    assert not (tmp_path / "evil.csv").exists()
    assert {path.name for path in (tmp_path / "out").iterdir()} == EXPECTED_FILES


def test_a_partial_archive_is_refused(tmp_path):
    with pytest.raises(ValueError, match="missing"):
        extract(archive(sorted(EXPECTED_FILES)[:3]), tmp_path)


def test_no_token_gives_a_clear_message(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("KAGGLE_USERNAME", raising=False)
    monkeypatch.delenv("KAGGLE_KEY", raising=False)
    monkeypatch.setenv("KAGGLE_CONFIG", str(tmp_path / "none.json"))
    assert main(["--out", str(tmp_path / "data")]) == 2
    assert "No Kaggle token" in capsys.readouterr().err


def test_the_fixture_option_writes_loadable_files(tmp_path):
    assert main(["--out", str(tmp_path / "data"), "--fixture"]) == 0
    assert {path.name for path in (tmp_path / "data").glob("*.csv")} == EXPECTED_FILES
