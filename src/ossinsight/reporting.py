"""导出可复核数据集、汇总表和 Matplotlib 图表。"""

import csv
from dataclasses import asdict
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt

from ossinsight.storage import ResultStore

COLORS = {"requests": "#2563A6", "Flask": "#D97706"}
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def _rows(store: ResultStore, query: str, parameters: tuple = ()) -> list[dict[str, Any]]:
    return [dict(row) for row in store.connection.execute(query, parameters).fetchall()]


def _write_csv(path: Path, rows: list[dict[str, Any]], columns: list[str] | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if columns is None:
        columns = list(rows[0]) if rows else []
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _commit_summary(store: ResultStore, run_id: str) -> list[dict[str, Any]]:
    rows = _rows(
        store,
        """SELECT repository, COUNT(*) AS commits,
        SUM(is_fix) AS fix_commits, SUM(is_merge) AS merge_commits,
        COUNT(*) - SUM(is_merge) AS non_merge_commits,
        COUNT(DISTINCT LOWER(author_email)) AS author_emails,
        SUM(files_changed) AS file_changes, SUM(insertions) AS insertions,
        SUM(deletions) AS deletions, MIN(committed_at) AS first_commit,
        MAX(committed_at) AS last_commit
        FROM commits WHERE run_id = ? GROUP BY repository ORDER BY repository""",
        (run_id,),
    )
    for row in rows:
        row["fix_ratio_percent"] = round(100 * row["fix_commits"] / row["commits"], 2)
    return rows


def _yearly(store: ResultStore, run_id: str) -> list[dict[str, Any]]:
    return _rows(
        store,
        """SELECT repository, CAST(substr(committed_at, 1, 4) AS INTEGER) AS year,
        COUNT(*) AS commits, SUM(is_fix) AS fix_commits
        FROM commits WHERE run_id = ? GROUP BY repository, year
        ORDER BY year, repository""",
        (run_id,),
    )


def _monthly(store: ResultStore, run_id: str) -> list[dict[str, Any]]:
    return _rows(
        store,
        """SELECT repository, substr(committed_at, 1, 7) AS month,
        COUNT(*) AS commits, SUM(is_fix) AS fix_commits
        FROM commits WHERE run_id = ? GROUP BY repository, month
        ORDER BY month, repository""",
        (run_id,),
    )


def _weekday(store: ResultStore, run_id: str) -> list[dict[str, Any]]:
    counts: dict[tuple[str, int], int] = {}
    rows = _rows(
        store,
        "SELECT repository, committed_at FROM commits WHERE run_id = ?",
        (run_id,),
    )
    for row in rows:
        day = datetime.fromisoformat(row["committed_at"]).weekday()
        key = (row["repository"], day)
        counts[key] = counts.get(key, 0) + 1
    repositories = sorted({row["repository"] for row in rows})
    return [
        {
            "repository": repository,
            "weekday": WEEKDAYS[day],
            "weekday_number": day + 1,
            "commits": counts.get((repository, day), 0),
        }
        for repository in repositories
        for day in range(7)
    ]


def _top_authors(store: ResultStore, run_id: str) -> list[dict[str, Any]]:
    return _rows(
        store,
        """SELECT repository, MIN(author_name) AS author_name,
        LOWER(author_email) AS author_email, COUNT(*) AS commits,
        SUM(is_fix) AS fix_commits, SUM(insertions) AS insertions,
        SUM(deletions) AS deletions
        FROM commits WHERE run_id = ?
        GROUP BY repository, LOWER(author_email)
        ORDER BY repository, commits DESC, author_email""",
        (run_id,),
    )


def _top_files(store: ResultStore, run_id: str) -> list[dict[str, Any]]:
    return _rows(
        store,
        """SELECT repository, path, COUNT(DISTINCT sha) AS commits,
        SUM(insertions) AS insertions, SUM(deletions) AS deletions
        FROM file_changes WHERE run_id = ? GROUP BY repository, path
        ORDER BY repository, commits DESC, path""",
        (run_id,),
    )


def _ast_nodes(store: ResultStore, run_id: str) -> list[dict[str, Any]]:
    return _rows(
        store,
        """SELECT repository, node_type, SUM(before_count) AS before_count,
        SUM(after_count) AS after_count, SUM(increase) AS increase,
        SUM(decrease) AS decrease, SUM(net_change) AS net_change,
        SUM(ABS(net_change)) AS absolute_change,
        COUNT(DISTINCT sha || ':' || path) AS affected_files
        FROM ast_changes WHERE run_id = ? GROUP BY repository, node_type
        ORDER BY repository, absolute_change DESC, node_type""",
        (run_id,),
    )


def _ast_scope(store: ResultStore, run_id: str) -> list[dict[str, Any]]:
    return _rows(
        store,
        """SELECT c.repository, CASE f.is_test WHEN 1 THEN 'tests' ELSE 'source' END AS scope,
        SUM(ABS(c.net_change)) AS absolute_change,
        COUNT(DISTINCT c.sha || ':' || c.path) AS affected_files
        FROM ast_changes c JOIN ast_files f
        ON c.run_id = f.run_id AND c.repository = f.repository
        AND c.sha = f.sha AND c.path = f.path
        WHERE c.run_id = ? GROUP BY c.repository, scope
        ORDER BY c.repository, scope""",
        (run_id,),
    )


def _ast_file_status(store: ResultStore, run_id: str) -> list[dict[str, Any]]:
    return _rows(
        store,
        """SELECT repository, status, is_test, COUNT(*) AS files,
        COUNT(DISTINCT sha) AS commits FROM ast_files
        WHERE run_id = ? GROUP BY repository, status, is_test
        ORDER BY repository, status, is_test""",
        (run_id,),
    )


def _ast_summary(
    store: ResultStore, run_id: str, nodes: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    statistics = _rows(
        store,
        """SELECT repository, metric, value FROM ast_statistics
        WHERE run_id = ? ORDER BY repository, metric""",
        (run_id,),
    )
    by_repository: dict[str, dict[str, Any]] = {}
    for row in statistics:
        target = by_repository.setdefault(row["repository"], {"repository": row["repository"]})
        target[row["metric"]] = row["value"]
    for repository, target in by_repository.items():
        repo_nodes = [row for row in nodes if row["repository"] == repository]
        target["changed_node_types"] = len(repo_nodes)
        target["total_absolute_change"] = sum(row["absolute_change"] for row in repo_nodes)
        analyzed = target.get("analyzed_files", 0)
        target["analyzed_file_success_rate_percent"] = (
            round(100 * analyzed / target["python_file_changes"], 2)
            if target.get("python_file_changes", 0)
            else 0.0
        )
    return [by_repository[key] for key in sorted(by_repository)]


def _repository_names(summary: dict[str, Any]) -> list[str]:
    return [row["repository"] for row in summary["commit_summary"]]


def _color(repository: str) -> str:
    return COLORS.get(repository, "#4B7F52")


def _save_figure(figure: plt.Figure, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(destination, dpi=180, bbox_inches="tight", facecolor="white")
    plt.close(figure)


def _plot_yearly(rows: list[dict[str, Any]], destination: Path) -> None:
    if not rows:
        return
    repositories = sorted({row["repository"] for row in rows})
    years = sorted({row["year"] for row in rows})
    figure, axis = plt.subplots(figsize=(10, 5.2))
    width = 0.8 / len(repositories)
    for repo_index, repository in enumerate(repositories):
        values = {row["year"]: row["commits"] for row in rows if row["repository"] == repository}
        positions = [index - 0.4 + width * (repo_index + 0.5) for index in range(len(years))]
        axis.bar(
            positions,
            [values.get(year, 0) for year in years],
            width=width,
            label=repository,
            color=_color(repository),
        )
    axis.set(title="Annual commit activity", xlabel="Year", ylabel="Commits", xticks=range(len(years)))
    axis.set_xticklabels([str(year) for year in years])
    axis.legend(frameon=False)
    _save_figure(figure, destination)


def _plot_monthly(rows: list[dict[str, Any]], destination: Path) -> None:
    if not rows:
        return
    figure, axis = plt.subplots(figsize=(11, 5.2))
    for repository in sorted({row["repository"] for row in rows}):
        selected = [row for row in rows if row["repository"] == repository]
        dates = [datetime.strptime(row["month"], "%Y-%m") for row in selected]
        axis.plot(
            dates,
            [row["commits"] for row in selected],
            label=repository,
            color=_color(repository),
            linewidth=1.7,
        )
    axis.set(title="Monthly commit activity", xlabel="Month (UTC)", ylabel="Commits")
    axis.xaxis.set_major_locator(mdates.MonthLocator(interval=6))
    axis.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
    axis.legend(frameon=False)
    figure.autofmt_xdate(rotation=35)
    _save_figure(figure, destination)


def _plot_weekday(rows: list[dict[str, Any]], destination: Path) -> None:
    if not rows:
        return
    repositories = sorted({row["repository"] for row in rows})
    figure, axis = plt.subplots(figsize=(10, 5))
    width = 0.8 / len(repositories)
    for repo_index, repository in enumerate(repositories):
        selected = [row for row in rows if row["repository"] == repository]
        positions = [index - 0.4 + width * (repo_index + 0.5) for index in range(7)]
        axis.bar(
            positions,
            [row["commits"] for row in selected],
            width=width,
            label=repository,
            color=_color(repository),
        )
    axis.set(title="Commit activity by weekday", xlabel="Weekday (UTC)", ylabel="Commits")
    axis.set_xticks(range(7), WEEKDAYS)
    axis.legend(frameon=False)
    _save_figure(figure, destination)


def _plot_authors(rows: list[dict[str, Any]], destination: Path) -> None:
    repositories = sorted({row["repository"] for row in rows})
    if not repositories:
        return
    figure, axes = plt.subplots(1, len(repositories), figsize=(13, 5.8))
    if len(repositories) == 1:
        axes = [axes]
    for axis, repository in zip(axes, repositories):
        selected = [row for row in rows if row["repository"] == repository][:8]
        selected.reverse()
        labels = [row["author_name"] for row in selected]
        axis.barh(labels, [row["commits"] for row in selected], color=_color(repository))
        axis.set(title=repository, xlabel="Commits")
    figure.suptitle("Most active author identities (top 8)")
    figure.tight_layout()
    _save_figure(figure, destination)


def _plot_fixes(rows: list[dict[str, Any]], destination: Path) -> None:
    if not rows:
        return
    repositories = [row["repository"] for row in rows]
    figure, axes = plt.subplots(1, 2, figsize=(11, 4.8))
    positions = list(range(len(repositories)))
    regular = [row["commits"] - row["fix_commits"] for row in rows]
    fixes = [row["fix_commits"] for row in rows]
    axes[0].bar(positions, regular, label="Other commits", color="#94A3B8")
    axes[0].bar(positions, fixes, bottom=regular, label="Fix-labelled commits", color="#C2415D")
    axes[0].set_xticks(positions, repositories)
    axes[0].set(ylabel="Commits", title="Commit composition")
    axes[0].legend(frameon=False)
    ratios = [row["fix_ratio_percent"] for row in rows]
    axes[1].bar(positions, ratios, color=[_color(repository) for repository in repositories])
    axes[1].set_xticks(positions, repositories)
    axes[1].set(ylabel="Percent", title="Fix-labelled commit ratio", ylim=(0, max(ratios) * 1.25 or 1))
    for index, ratio in enumerate(ratios):
        axes[1].text(index, ratio, f"{ratio:.2f}%", ha="center", va="bottom")
    figure.tight_layout()
    _save_figure(figure, destination)


def _plot_files(rows: list[dict[str, Any]], destination: Path) -> None:
    repositories = sorted({row["repository"] for row in rows})
    if not repositories:
        return
    figure, axes = plt.subplots(1, len(repositories), figsize=(14, 6))
    if len(repositories) == 1:
        axes = [axes]
    for axis, repository in zip(axes, repositories):
        selected = [row for row in rows if row["repository"] == repository][:8]
        selected.reverse()
        axis.barh(
            [row["path"] for row in selected],
            [row["commits"] for row in selected],
            color=_color(repository),
        )
        axis.set(title=repository, xlabel="Commits touching file")
        axis.tick_params(axis="y", labelsize=8)
    figure.suptitle("Frequently changed files (top 8)")
    figure.tight_layout()
    _save_figure(figure, destination)


def _plot_ast(rows: list[dict[str, Any]], destination: Path) -> None:
    repositories = sorted({row["repository"] for row in rows})
    if not repositories:
        return
    figure, axes = plt.subplots(1, len(repositories), figsize=(13, 6.5))
    if len(repositories) == 1:
        axes = [axes]
    for axis, repository in zip(axes, repositories):
        selected = [row for row in rows if row["repository"] == repository][:12]
        selected.reverse()
        labels = [row["node_type"] for row in selected]
        positions = list(range(len(selected)))
        axis.barh(
            positions,
            [row["increase"] for row in selected],
            label="Net increase",
            color="#2A9D8F",
        )
        axis.barh(
            positions,
            [-row["decrease"] for row in selected],
            label="Net decrease",
            color="#C2415D",
        )
        axis.set_yticks(positions, labels)
        axis.axvline(0, color="#334155", linewidth=0.8)
        axis.set(title=repository, xlabel="AST node net change")
        axis.legend(frameon=False, fontsize=8)
    figure.suptitle("Top AST node changes in fix-labelled commits")
    figure.tight_layout()
    _save_figure(figure, destination)


def _plot_ast_scope(rows: list[dict[str, Any]], destination: Path) -> None:
    if not rows:
        return
    repositories = sorted({row["repository"] for row in rows})
    figure, axis = plt.subplots(figsize=(8, 4.8))
    width = 0.35
    for scope_index, scope in enumerate(["source", "tests"]):
        values = {
            row["repository"]: row["absolute_change"]
            for row in rows
            if row["scope"] == scope
        }
        positions = [index + (scope_index - 0.5) * width for index in range(len(repositories))]
        axis.bar(
            positions,
            [values.get(repository, 0) for repository in repositories],
            width=width,
            label=scope,
            color=["#2A9D8F", "#7C5CBF"][scope_index],
        )
    axis.set_xticks(range(len(repositories)), repositories)
    axis.set(title="AST net-change volume by code scope", ylabel="Absolute net change")
    axis.legend(frameon=False)
    _save_figure(figure, destination)


def export_results(
    database: str | Path,
    output_dir: str | Path,
    figures_dir: str | Path,
    run_id: str | None = None,
) -> dict[str, Any]:
    output = Path(output_dir)
    figures = Path(figures_dir)
    with ResultStore(database) as store:
        selected_run = run_id or store.latest_run_id()
        run = dict(store.get_run(selected_run))
        run["config"] = json.loads(run.pop("config_json"))
        snapshots = [asdict(item) for item in store.get_snapshots(selected_run)]

        raw_queries = {
            "commits.csv": "SELECT * FROM commits WHERE run_id = ? ORDER BY repository, committed_at, sha",
            "file_changes.csv": "SELECT * FROM file_changes WHERE run_id = ? ORDER BY repository, sha, path",
            "ast_files.csv": "SELECT * FROM ast_files WHERE run_id = ? ORDER BY repository, sha, path",
            "ast_changes.csv": "SELECT * FROM ast_changes WHERE run_id = ? ORDER BY repository, sha, path, node_type",
        }
        for filename, query in raw_queries.items():
            cursor = store.connection.execute(query, (selected_run,))
            columns = [item[0] for item in cursor.description]
            rows = [dict(row) for row in cursor.fetchall()]
            _write_csv(output / filename, rows, columns)

        summary = {
            "run": run,
            "repositories": snapshots,
            "commit_summary": _commit_summary(store, selected_run),
            "commits_by_year": _yearly(store, selected_run),
            "commits_by_month": _monthly(store, selected_run),
            "commits_by_weekday": _weekday(store, selected_run),
            "top_authors": _top_authors(store, selected_run),
            "top_files": _top_files(store, selected_run),
            "ast_node_summary": _ast_nodes(store, selected_run),
            "ast_scope_summary": _ast_scope(store, selected_run),
            "ast_file_status": _ast_file_status(store, selected_run),
            "exported_at": datetime.now(timezone.utc).isoformat(),
        }
        summary["ast_summary"] = _ast_summary(store, selected_run, summary["ast_node_summary"])
        summary["dataset_files"] = {
            "commit_rows": sum(row["commits"] for row in summary["commit_summary"]),
            "file_change_rows": sum(row["file_changes"] for row in summary["commit_summary"]),
            "ast_file_rows": len(summary["ast_file_status"])
            and sum(row["files"] for row in summary["ast_file_status"]),
            "ast_change_rows": store.connection.execute(
                "SELECT COUNT(*) FROM ast_changes WHERE run_id = ?", (selected_run,)
            ).fetchone()[0],
        }

    for name in (
        "commit_summary",
        "commits_by_year",
        "commits_by_month",
        "commits_by_weekday",
        "top_authors",
        "top_files",
        "ast_node_summary",
        "ast_scope_summary",
        "ast_file_status",
        "ast_summary",
    ):
        _write_csv(output / f"{name}.csv", summary[name])
    _write_json(output / "summary.json", summary)
    manifest = {
        "run": run,
        "repositories": snapshots,
        "dataset_files": summary["dataset_files"],
        "metric_definitions": {
            "fix_commit": "提交信息匹配完整单词 fix/fixes/fixing、bug/bugfix、regression、crash 或 defect。",
            "ast_increase": "max(修改后节点数-修改前节点数, 0)。",
            "ast_decrease": "max(修改前节点数-修改后节点数, 0)。",
            "ast_absolute_change": "abs(修改后节点数-修改前节点数)，衡量净结构变化而非全部编辑量。",
            "time_zone": "时间窗口和年/月/周统计使用 committer date，并统一转换为 UTC。",
            "author_identity": "仅将作者邮箱转换为小写后聚合，不合并不同邮箱或依赖机器人账号。",
        },
    }
    _write_json(output / "run_manifest.json", manifest)

    plt.style.use("seaborn-v0_8-whitegrid")
    _plot_yearly(summary["commits_by_year"], figures / "01_commits_by_year.png")
    _plot_monthly(summary["commits_by_month"], figures / "02_monthly_activity.png")
    _plot_weekday(summary["commits_by_weekday"], figures / "03_weekday_activity.png")
    _plot_authors(summary["top_authors"], figures / "04_author_activity.png")
    _plot_fixes(summary["commit_summary"], figures / "05_fix_commit_overview.png")
    _plot_files(summary["top_files"], figures / "06_top_files.png")
    _plot_ast(summary["ast_node_summary"], figures / "07_ast_node_changes.png")
    _plot_ast_scope(summary["ast_scope_summary"], figures / "08_ast_scope.png")
    return summary
