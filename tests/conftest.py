import pytest


@pytest.fixture(autouse=True)
def no_written_scripts(monkeypatch, tmp_path):
    """Runs in the tests go through the AI path unless a test sets its own scripts folder."""
    from pipeline import written

    monkeypatch.setattr(written, "SCRIPTS_DIR", tmp_path / "no-scripts")
