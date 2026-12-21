from pathlib import Path

import pytest
from git import Repo


@pytest.fixture
def small_repository(tmp_path: Path):
    path = tmp_path / "source-repository"
    repo = Repo.init(path, initial_branch="main")
    with repo.config_writer() as config:
        config.set_value("user", "name", "Course Tester")
        config.set_value("user", "email", "tester@example.com")
    module = path / "module.py"
    module.write_text("value = 1\n", encoding="utf-8")
    repo.index.add(["module.py"])
    first = repo.index.commit(
        "Initial implementation",
        author_date="2024-01-02T12:00:00",
        commit_date="2024-01-02T12:00:00",
    )
    module.write_text("value = abs(1)\n", encoding="utf-8")
    repo.index.add(["module.py"])
    second = repo.index.commit(
        "Fix incorrect absolute value",
        author_date="2024-02-03T15:00:00",
        commit_date="2024-02-03T15:00:00",
    )
    return {
        "path": path,
        "repo": repo,
        "branch": repo.active_branch.name,
        "first_sha": first.hexsha,
        "second_sha": second.hexsha,
    }
