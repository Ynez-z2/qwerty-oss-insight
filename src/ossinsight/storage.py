"""SQLite 持久化层，默认数据库文件名为 results.sqlite3。"""

import json
import sqlite3
from dataclasses import asdict
from pathlib import Path
from typing import Iterable

from ossinsight.models import (
    AstChangeRecord,
    AstFileRecord,
    CommitRecord,
    FileChangeRecord,
    RepositorySnapshot,
    AnalysisBatch,
)


class ResultStore:
    def __init__(self, database: str | Path):
        self.path = Path(database)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(self.path)
        self.connection.row_factory = sqlite3.Row
        self.connection.executescript(
            """
            PRAGMA foreign_keys = ON;
            CREATE TABLE IF NOT EXISTS analysis_runs (
                run_id TEXT PRIMARY KEY,
                created_at TEXT NOT NULL,
                since TEXT NOT NULL,
                until TEXT NOT NULL,
                max_commits INTEGER NOT NULL,
                config_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS repositories (
                run_id TEXT NOT NULL,
                name TEXT NOT NULL,
                url TEXT NOT NULL,
                rev TEXT NOT NULL,
                local_path TEXT NOT NULL,
                head_sha TEXT NOT NULL,
                PRIMARY KEY (run_id, name),
                FOREIGN KEY (run_id) REFERENCES analysis_runs(run_id)
            );
            CREATE TABLE IF NOT EXISTS commits (
                run_id TEXT NOT NULL,
                repository TEXT NOT NULL,
                sha TEXT NOT NULL,
                author_name TEXT NOT NULL,
                author_email TEXT NOT NULL,
                authored_at TEXT NOT NULL,
                committed_at TEXT NOT NULL,
                subject TEXT NOT NULL,
                message TEXT NOT NULL,
                is_merge INTEGER NOT NULL,
                is_fix INTEGER NOT NULL,
                files_changed INTEGER NOT NULL,
                insertions INTEGER NOT NULL,
                deletions INTEGER NOT NULL,
                PRIMARY KEY (run_id, repository, sha),
                FOREIGN KEY (run_id) REFERENCES analysis_runs(run_id)
            );
            CREATE TABLE IF NOT EXISTS file_changes (
                run_id TEXT NOT NULL,
                repository TEXT NOT NULL,
                sha TEXT NOT NULL,
                path TEXT NOT NULL,
                insertions INTEGER NOT NULL,
                deletions INTEGER NOT NULL,
                PRIMARY KEY (run_id, repository, sha, path),
                FOREIGN KEY (run_id) REFERENCES analysis_runs(run_id)
            );
            CREATE TABLE IF NOT EXISTS ast_files (
                run_id TEXT NOT NULL,
                repository TEXT NOT NULL,
                sha TEXT NOT NULL,
                path TEXT NOT NULL,
                change_type TEXT NOT NULL,
                is_test INTEGER NOT NULL,
                status TEXT NOT NULL,
                before_nodes INTEGER NOT NULL,
                after_nodes INTEGER NOT NULL,
                error TEXT NOT NULL,
                PRIMARY KEY (run_id, repository, sha, path),
                FOREIGN KEY (run_id) REFERENCES analysis_runs(run_id)
            );
            CREATE TABLE IF NOT EXISTS ast_changes (
                run_id TEXT NOT NULL,
                repository TEXT NOT NULL,
                sha TEXT NOT NULL,
                path TEXT NOT NULL,
                node_type TEXT NOT NULL,
                before_count INTEGER NOT NULL,
                after_count INTEGER NOT NULL,
                increase INTEGER NOT NULL,
                decrease INTEGER NOT NULL,
                net_change INTEGER NOT NULL,
                PRIMARY KEY (run_id, repository, sha, path, node_type),
                FOREIGN KEY (run_id) REFERENCES analysis_runs(run_id)
            );
            CREATE TABLE IF NOT EXISTS ast_statistics (
                run_id TEXT NOT NULL,
                repository TEXT NOT NULL,
                metric TEXT NOT NULL,
                value INTEGER NOT NULL,
                PRIMARY KEY (run_id, repository, metric),
                FOREIGN KEY (run_id) REFERENCES analysis_runs(run_id)
            );
            CREATE INDEX IF NOT EXISTS idx_commits_run_repo
                ON commits(run_id, repository);
            CREATE INDEX IF NOT EXISTS idx_ast_changes_run_repo
                ON ast_changes(run_id, repository);
            """
        )
        self.connection.commit()

    def close(self) -> None:
        self.connection.close()

    def __enter__(self) -> "ResultStore":
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()

    def create_run(
        self,
        run: AnalysisBatch,
        snapshots: Iterable[RepositorySnapshot],
        config: dict,
    ) -> None:
        with self.connection:
            self.connection.execute(
                """INSERT INTO analysis_runs
                (run_id, created_at, since, until, max_commits, config_json)
                VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    run.run_id,
                    run.created_at,
                    run.since,
                    run.until,
                    run.max_commits,
                    json.dumps(config, ensure_ascii=False, sort_keys=True),
                ),
            )
            self.connection.executemany(
                """INSERT INTO repositories
                (run_id, name, url, rev, local_path, head_sha)
                VALUES (:run_id, :name, :url, :rev, :local_path, :head_sha)""",
                [asdict(snapshot) for snapshot in snapshots],
            )

    def insert_commits(self, records: Iterable[CommitRecord]) -> None:
        rows = [asdict(record) for record in records]
        if not rows:
            return
        with self.connection:
            self.connection.executemany(
                """INSERT INTO commits VALUES (
                :run_id, :repository, :sha, :author_name, :author_email,
                :authored_at, :committed_at, :subject, :message, :is_merge,
                :is_fix, :files_changed, :insertions, :deletions)""",
                rows,
            )

    def insert_file_changes(self, records: Iterable[FileChangeRecord]) -> None:
        rows = [asdict(record) for record in records]
        if not rows:
            return
        with self.connection:
            self.connection.executemany(
                """INSERT INTO file_changes VALUES (
                :run_id, :repository, :sha, :path, :insertions, :deletions)""",
                rows,
            )

    def insert_ast_results(
        self,
        files: Iterable[AstFileRecord],
        changes: Iterable[AstChangeRecord],
    ) -> None:
        file_rows = [asdict(record) for record in files]
        change_rows = [asdict(record) for record in changes]
        with self.connection:
            if file_rows:
                self.connection.executemany(
                    """INSERT INTO ast_files VALUES (
                    :run_id, :repository, :sha, :path, :change_type, :is_test,
                    :status, :before_nodes, :after_nodes, :error)""",
                    file_rows,
                )
            if change_rows:
                self.connection.executemany(
                    """INSERT INTO ast_changes VALUES (
                    :run_id, :repository, :sha, :path, :node_type,
                    :before_count, :after_count, :increase, :decrease, :net_change)""",
                    change_rows,
                )

    def insert_ast_statistics(
        self, run_id: str, repository: str, statistics: dict[str, int]
    ) -> None:
        with self.connection:
            self.connection.executemany(
                """INSERT INTO ast_statistics (run_id, repository, metric, value)
                VALUES (?, ?, ?, ?)""",
                [
                    (run_id, repository, metric, value)
                    for metric, value in sorted(statistics.items())
                ],
            )

    def latest_run_id(self) -> str:
        row = self.connection.execute(
            "SELECT run_id FROM analysis_runs ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
        if row is None:
            raise ValueError("数据库中没有分析批次，请先运行 mine 或 all。")
        return str(row["run_id"])

    def get_run(self, run_id: str) -> sqlite3.Row:
        row = self.connection.execute(
            "SELECT * FROM analysis_runs WHERE run_id = ?", (run_id,)
        ).fetchone()
        if row is None:
            raise ValueError(f"找不到分析批次：{run_id}")
        return row

    def get_snapshots(self, run_id: str) -> list[RepositorySnapshot]:
        rows = self.connection.execute(
            "SELECT * FROM repositories WHERE run_id = ? ORDER BY name", (run_id,)
        ).fetchall()
        return [
            RepositorySnapshot(
                run_id=row["run_id"],
                name=row["name"],
                url=row["url"],
                rev=row["rev"],
                local_path=row["local_path"],
                head_sha=row["head_sha"],
            )
            for row in rows
        ]

    def get_fix_commits(self, run_id: str, repository: str) -> list[CommitRecord]:
        rows = self.connection.execute(
            """SELECT * FROM commits
            WHERE run_id = ? AND repository = ? AND is_fix = 1
            ORDER BY authored_at DESC, sha DESC""",
            (run_id, repository),
        ).fetchall()
        return [
            CommitRecord(
                **{
                    key: row[key]
                    for key in (
                        "run_id",
                        "repository",
                        "sha",
                        "author_name",
                        "author_email",
                        "authored_at",
                        "committed_at",
                        "subject",
                        "message",
                        "files_changed",
                        "insertions",
                        "deletions",
                    )
                },
                is_merge=bool(row["is_merge"]),
                is_fix=bool(row["is_fix"]),
            )
            for row in rows
        ]
