from ossinsight.models import AnalysisBatch, CommitRecord, RepositorySnapshot
from ossinsight.storage import ResultStore


def test_analysis_batch_and_commit_round_trip(tmp_path):
    database = tmp_path / "results.sqlite3"
    run = AnalysisBatch(
        run_id="run-001",
        created_at="2026-12-20T10:00:00+00:00",
        since="2020-01-01T00:00:00+00:00",
        until="2026-12-20T23:59:59+00:00",
        max_commits=0,
    )
    snapshot = RepositorySnapshot(
        run_id=run.run_id,
        name="demo",
        url="https://example.com/demo.git",
        rev="main",
        local_path="/tmp/demo",
        head_sha="abc123",
    )
    commit = CommitRecord(
        run_id=run.run_id,
        repository="demo",
        sha="abc123",
        author_name="Tester",
        author_email="tester@example.com",
        authored_at="2024-01-01T00:00:00+00:00",
        committed_at="2024-01-01T00:00:00+00:00",
        subject="Fix example",
        message="Fix example",
        is_merge=False,
        is_fix=True,
        files_changed=1,
        insertions=2,
        deletions=1,
    )
    with ResultStore(database) as store:
        store.create_run(run, [snapshot], {"repositories": []})
        store.insert_commits([commit])
        assert store.latest_run_id() == "run-001"
        assert store.get_run(run.run_id)["max_commits"] == 0
        assert store.get_snapshots(run.run_id)[0].head_sha == "abc123"
        loaded = store.get_fix_commits(run.run_id, "demo")
        assert loaded == [commit]
        assert isinstance(loaded[0].is_fix, bool)
    assert database.name == "results.sqlite3"
