"""The image build and VM reuse checks must agree on installed sources."""
import re

import pytest

from repo_paths import REPO_ROOT


@pytest.mark.parametrize("workflow", ["ci.yml", "vm-test.yml"])
def test_image_paths(workflow):
    source = (REPO_ROOT / ".github/workflows" / workflow).read_text()
    patterns = re.findall(r"'(\^\(os-image/[^']+)'", source)
    assert len(patterns) == (2 if workflow == "vm-test.yml" else 1)
    for pattern in patterns:
        matches = re.compile(pattern).match
        assert matches("services/mitm/kosher_filter.py")
        assert not matches("projects/portal/pyproject.toml")
        for group in ("apps", "services"):
            for project in (REPO_ROOT / group).glob("*/pyproject.toml"):
                path = project.parent.relative_to(REPO_ROOT)
                assert matches(f"{path}/pyproject.toml")
                assert matches(f"{path}/src/module.py")
                assert not matches(f"{path}/tests/test_module.py")
