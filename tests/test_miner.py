import pytest

from ossinsight.miner import is_fix_commit, mine_repository
from ossinsight.models import RepositorySnapshot


@pytest.mark.parametrize(
    "message",
    [
        "Fix connection retry",
        "Fixed a regression",
        "bugfix: handle empty response",
        "Fixing a crash",
        "DEFECT in parser",
    ],
)
def test_fix_commit_keywords(message):
    assert is_fix_commit(message)


@pytest.mark.parametrize(
    "message",
    [
        "Add fixture for client",
        "Prefix request header",
        "fixup! previous commit",
        "Update documentation",
        "issue #123 without repair keyword",
    ],
)
def test_non_fix_commit_keywords(message):
    assert not is_fix_commit(message)


def test_mine_repository_records_real_git_changes(small_repository):
    path = small_repository["path"]
    snapshot = RepositorySnapshot(
        run_id="test-run",
        name="demo",
        url=str(path),
        rev="main",
        local_path=str(path),
        head_sha=small_repository["second_sha"],
    )
    result = mine_repository(
        snapshot,
        since="2020-01-01T00:00:00+00:00",
        until="2026-12-20T23:59:59+00:00",
    )
    assert len(result.commits) == 2
    assert len(result.file_changes) == 2
    fix = next(record for record in result.commits if record.is_fix)
    assert fix.sha == small_repository["second_sha"]
    assert fix.files_changed == 1
    assert fix.insertions == 1
    assert fix.deletions == 1
    assert fix.authored_at.startswith("2024-02-03T15:00:00")
