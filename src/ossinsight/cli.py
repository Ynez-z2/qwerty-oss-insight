"""oss-insight 命令行入口。"""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from uuid import uuid4

from ossinsight import __version__
from ossinsight.ast_analysis import analyze_repository_fixes
from ossinsight.miner import mine_repository
from ossinsight.models import AnalysisBatch, RepositorySpec
from ossinsight.reporting import export_results
from ossinsight.repository import prepare_repository
from ossinsight.storage import ResultStore

NAME_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+$")


def load_config(path: str | Path) -> dict:
    config_path = Path(path)
    with config_path.open(encoding="utf-8") as handle:
        config = json.load(handle)
    for key in ("since", "until", "repositories"):
        if key not in config:
            raise ValueError(f"配置缺少字段：{key}")
    since = datetime.fromisoformat(config["since"])
    until = datetime.fromisoformat(config["until"])
    if since.tzinfo is None or until.tzinfo is None:
        raise ValueError("since 和 until 必须包含时区，例如 +00:00。")
    if since > until:
        raise ValueError("since 不能晚于 until。")
    config["max_commits"] = int(config.get("max_commits", 0))
    if config["max_commits"] < 0:
        raise ValueError("max_commits 不能小于 0；0 表示不限制。")
    if not config["repositories"]:
        raise ValueError("repositories 至少需要一个仓库。")
    names: set[str] = set()
    for item in config["repositories"]:
        for key in ("name", "url", "rev"):
            if not item.get(key):
                raise ValueError(f"每个仓库都必须填写 {key}。")
        if not NAME_PATTERN.fullmatch(item["name"]):
            raise ValueError(f"仓库名称只能包含字母、数字、点、下划线和连字符：{item['name']}")
        if item["name"] in names:
            raise ValueError(f"仓库名称重复：{item['name']}")
        names.add(item["name"])
    return config


def run_mine(config_path: str, work_dir: str, database: str) -> str:
    config = load_config(config_path)
    created_at = datetime.now(timezone.utc).isoformat()
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]
    run = AnalysisBatch(
        run_id=run_id,
        created_at=created_at,
        since=config["since"],
        until=config["until"],
        max_commits=config["max_commits"],
    )
    snapshots = []
    for item in config["repositories"]:
        spec = RepositorySpec(name=item["name"], url=item["url"], rev=item["rev"])
        print(f"[仓库] 准备 {spec.name}（{spec.rev}）", flush=True)
        snapshots.append(prepare_repository(spec, work_dir, run_id))

    with ResultStore(database) as store:
        store.create_run(run, snapshots, config)
        for snapshot in snapshots:
            print(f"[提交] 挖掘 {snapshot.name} @ {snapshot.head_sha[:12]}", flush=True)
            result = mine_repository(
                snapshot,
                since=run.since,
                until=run.until,
                max_commits=run.max_commits,
            )
            store.insert_commits(result.commits)
            store.insert_file_changes(result.file_changes)
            print(
                f"[提交] {snapshot.name}: {len(result.commits)} 个提交，"
                f"{len(result.file_changes)} 条文件变更",
                flush=True,
            )
    print(f"[批次] {run_id}", flush=True)
    return run_id


def run_ast(database: str, run_id: str | None, max_fix_commits: int = 0) -> str:
    if max_fix_commits < 0:
        raise ValueError("max_fix_commits 不能小于 0；0 表示不限制。")
    with ResultStore(database) as store:
        selected_run = run_id or store.latest_run_id()
        snapshots = store.get_snapshots(selected_run)
        for snapshot in snapshots:
            fixes = store.get_fix_commits(selected_run, snapshot.name)
            print(f"[AST] {snapshot.name}: 候选修复提交 {len(fixes)} 个", flush=True)

            def show_progress(current: int, total: int, sha: str) -> None:
                if current == total or current % 25 == 0:
                    print(f"[AST] {snapshot.name}: {current}/{total} ({sha[:12]})", flush=True)

            result = analyze_repository_fixes(
                snapshot,
                fixes,
                max_fix_commits=max_fix_commits,
                progress=show_progress,
            )
            store.insert_ast_results(result.files, result.changes)
            store.insert_ast_statistics(selected_run, snapshot.name, result.stats)
            print(
                f"[AST] {snapshot.name}: 成功分析 {result.stats['analyzed_files']} 个文件，"
                f"记录 {len(result.changes)} 条节点变化",
                flush=True,
            )
    return selected_run


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="oss-insight",
        description="使用 GitPython 与 LibCST 分析开源 Python 仓库的提交规律和修复提交。",
    )
    parser.add_argument("--version", action="version", version=__version__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    mine = subparsers.add_parser("mine", help="克隆仓库并采集提交与文件变更")
    mine.add_argument("--config", default="repositories.json")
    mine.add_argument("--work-dir", default=".repositories")
    mine.add_argument("--database", default="data/results/results.sqlite3")

    ast = subparsers.add_parser("ast", help="分析指定批次的修复提交 AST")
    ast.add_argument("--database", default="data/results/results.sqlite3")
    ast.add_argument("--run-id")
    ast.add_argument("--max-fix-commits", type=int, default=0)

    export = subparsers.add_parser("export", help="导出 CSV、JSON 和图表")
    export.add_argument("--database", default="data/results/results.sqlite3")
    export.add_argument("--run-id")
    export.add_argument("--output", default="data/results")
    export.add_argument("--figures", default="figures")

    all_command = subparsers.add_parser("all", help="依次执行采集、AST 分析和结果导出")
    all_command.add_argument("--config", default="repositories.json")
    all_command.add_argument("--work-dir", default=".repositories")
    all_command.add_argument("--database", default="data/results/results.sqlite3")
    all_command.add_argument("--output", default="data/results")
    all_command.add_argument("--figures", default="figures")
    all_command.add_argument("--max-fix-commits", type=int, default=0)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "mine":
            run_mine(args.config, args.work_dir, args.database)
        elif args.command == "ast":
            run_ast(args.database, args.run_id, args.max_fix_commits)
        elif args.command == "export":
            summary = export_results(args.database, args.output, args.figures, args.run_id)
            print(f"[导出] 批次 {summary['run']['run_id']}，结果位于 {args.output}", flush=True)
        elif args.command == "all":
            run_id = run_mine(args.config, args.work_dir, args.database)
            run_ast(args.database, run_id, args.max_fix_commits)
            summary = export_results(args.database, args.output, args.figures, run_id)
            print(f"[完成] 批次 {run_id}，结果位于 {args.output}", flush=True)
    except (ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
