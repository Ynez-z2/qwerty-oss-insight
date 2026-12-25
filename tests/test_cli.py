import json
from pathlib import Path

import pytest

from ossinsight.cli import load_config, main


def test_config_requires_timezone(tmp_path: Path):
    path = tmp_path / "bad.json"
    path.write_text(
        json.dumps(
            {
                "since": "2020-01-01",
                "until": "2026-12-20",
                "repositories": [{"name": "demo", "url": "x", "rev": "main"}],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="时区"):
        load_config(path)


def test_complete_cli_pipeline(small_repository, tmp_path: Path):
    config = tmp_path / "repositories.json"
    config.write_text(
        json.dumps(
            {
                "since": "2020-01-01T00:00:00+00:00",
                "until": "2026-12-20T23:59:59+00:00",
                "max_commits": 0,
                "repositories": [
                    {
                        "name": "demo",
                        "url": str(small_repository["path"]),
                        "rev": small_repository["branch"],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    database = tmp_path / "results" / "results.sqlite3"
    output = tmp_path / "results"
    figures = tmp_path / "figures"
    exit_code = main(
        [
            "all",
            "--config",
            str(config),
            "--work-dir",
            str(tmp_path / "clones"),
            "--database",
            str(database),
            "--output",
            str(output),
            "--figures",
            str(figures),
        ]
    )
    assert exit_code == 0
    summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
    assert summary["commit_summary"][0]["commits"] == 2
    assert summary["commit_summary"][0]["fix_commits"] == 1
    assert summary["ast_summary"][0]["analyzed_files"] == 1
    assert summary["dataset_files"]["commit_rows"] == 2
    assert database.exists()
    assert (output / "commits.csv").exists()
    assert (output / "ast_changes.csv").exists()
    assert (output / "run_manifest.json").exists()
    assert (figures / "01_commits_by_year.png").stat().st_size > 0
    assert (figures / "07_ast_node_changes.png").stat().st_size > 0
