import pytest

from gtk_test_support import pytest_configure, pytest_ignore_collect, pytest_report_header  # noqa: F401


@pytest.fixture(autouse=True)
def _own_state_dir(tmp_path, monkeypatch):
    """When Activity was last looked at lives in the account's state
    folder (seen.py); a test must never write the developer's."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
