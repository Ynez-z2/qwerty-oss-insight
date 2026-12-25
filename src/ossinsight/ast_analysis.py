"""组员 B 模块：用 LibCST 比较修复提交前后的 AST 节点净变化。"""

from collections import Counter
from dataclasses import dataclass
import io
import tokenize
from pathlib import PurePosixPath
from typing import Callable

import libcst as cst
from git import Repo

from ossinsight.models import (
    AstChangeRecord,
    AstFileRecord,
    CommitRecord,
    RepositorySnapshot,
)

# 排除纯格式节点，仅统计具有语义或结构意义的 CST 节点。
TRACKED_NODE_TYPES = frozenset(
    {
        "AnnAssign",
        "Arg",
        "Arguments",
        "Assert",
        "Assign",
        "Asynchronous",
        "Attribute",
        "AugAssign",
        "Await",
        "BinaryOperation",
        "BooleanOperation",
        "Break",
        "Call",
        "ClassDef",
        "Comparison",
        "ConcatenatedString",
        "Continue",
        "Decorator",
        "Del",
        "DictComp",
        "ExceptHandler",
        "For",
        "FormattedString",
        "FunctionDef",
        "GeneratorExp",
        "Global",
        "If",
        "IfExp",
        "Import",
        "ImportFrom",
        "Lambda",
        "ListComp",
        "Match",
        "MatchCase",
        "Name",
        "NamedExpr",
        "Nonlocal",
        "Param",
        "Parameters",
        "Pass",
        "Raise",
        "Return",
        "SetComp",
        "StarredElement",
        "Subscript",
        "Try",
        "TryStar",
        "UnaryOperation",
        "While",
        "With",
        "Yield",
    }
)


class NodeTypeCounter(cst.CSTVisitor):
    def __init__(self) -> None:
        super().__init__()
        self.counts: Counter[str] = Counter()

    def on_visit(self, node: cst.CSTNode) -> bool:
        node_type = type(node).__name__
        if node_type in TRACKED_NODE_TYPES:
            self.counts[node_type] += 1
        return True


@dataclass(frozen=True)
class AstResult:
    files: list[AstFileRecord]
    changes: list[AstChangeRecord]
    stats: dict[str, int]


def count_node_types(source: str) -> Counter[str]:
    module = cst.parse_module(source)
    visitor = NodeTypeCounter()
    module.visit(visitor)
    return visitor.counts


def compare_node_counts(
    before: Counter[str], after: Counter[str]
) -> dict[str, tuple[int, int, int, int, int, int]]:
    """返回各类节点的修改前、修改后、增加、减少、净变化和绝对变化。"""

    result: dict[str, tuple[int, int, int, int, int, int]] = {}
    for node_type in sorted(set(before) | set(after)):
        before_count = before[node_type]
        after_count = after[node_type]
        net_change = after_count - before_count
        increase = max(net_change, 0)
        decrease = max(-net_change, 0)
        result[node_type] = (
            before_count,
            after_count,
            increase,
            decrease,
            net_change,
            abs(net_change),
        )
    return result


def decode_python_source(data: bytes) -> str:
    encoding, _ = tokenize.detect_encoding(io.BytesIO(data).readline)
    return data.decode(encoding)


def is_test_path(path: str) -> bool:
    pure_path = PurePosixPath(path)
    return (
        any(part.lower() in {"test", "tests", "testing"} for part in pure_path.parts)
        or pure_path.name.startswith("test_")
    )


def _blob_source(blob, is_python: bool) -> str:
    if blob is None or not is_python:
        return ""
    return decode_python_source(blob.data_stream.read())


def analyze_repository_fixes(
    snapshot: RepositorySnapshot,
    fix_commits: list[CommitRecord],
    max_fix_commits: int = 0,
    progress: Callable[[int, int, str], None] | None = None,
) -> AstResult:
    repo = Repo(snapshot.local_path)
    eligible: list[tuple[CommitRecord, object]] = []
    skipped_merges = 0
    skipped_roots = 0
    for record in fix_commits:
        commit = repo.commit(record.sha)
        if len(commit.parents) > 1:
            skipped_merges += 1
        elif not commit.parents:
            skipped_roots += 1
        else:
            eligible.append((record, commit))
    if max_fix_commits > 0:
        eligible = eligible[:max_fix_commits]

    files: list[AstFileRecord] = []
    changes: list[AstChangeRecord] = []
    stats = {
        "total_fix_commits": len(fix_commits),
        "selected_fix_commits": len(eligible),
        "skipped_merge_commits": skipped_merges,
        "skipped_root_commits": skipped_roots,
        "python_file_changes": 0,
        "analyzed_files": 0,
        "parse_failures": 0,
        "decode_failures": 0,
        "fix_commits_with_python_changes": 0,
        "analyzed_fix_commits": 0,
    }
    python_commits: set[str] = set()
    analyzed_commits: set[str] = set()

    for index, (record, commit) in enumerate(eligible, start=1):
        parent = commit.parents[0]
        differences = parent.diff(commit, create_patch=False)
        for difference in differences:
            old_path = difference.a_path
            new_path = difference.b_path
            old_is_python = bool(old_path and old_path.endswith(".py"))
            new_is_python = bool(new_path and new_path.endswith(".py"))
            if not (old_is_python or new_is_python):
                continue
            path = new_path if new_is_python else str(old_path)
            stats["python_file_changes"] += 1
            python_commits.add(record.sha)
            change_type = str(difference.change_type or "M")
            common = {
                "run_id": snapshot.run_id,
                "repository": snapshot.name,
                "sha": record.sha,
                "path": path,
                "change_type": change_type,
                "is_test": is_test_path(path),
            }
            try:
                before_source = _blob_source(difference.a_blob, old_is_python)
                after_source = _blob_source(difference.b_blob, new_is_python)
            except (UnicodeDecodeError, SyntaxError, LookupError) as exc:
                stats["decode_failures"] += 1
                files.append(
                    AstFileRecord(
                        **common,
                        status="decode_error",
                        before_nodes=0,
                        after_nodes=0,
                        error=str(exc)[:1000],
                    )
                )
                continue

            try:
                before_counts = count_node_types(before_source)
            except cst.ParserSyntaxError as exc:
                stats["parse_failures"] += 1
                files.append(
                    AstFileRecord(
                        **common,
                        status="before_parse_error",
                        before_nodes=0,
                        after_nodes=0,
                        error=str(exc)[:1000],
                    )
                )
                continue
            try:
                after_counts = count_node_types(after_source)
            except cst.ParserSyntaxError as exc:
                stats["parse_failures"] += 1
                files.append(
                    AstFileRecord(
                        **common,
                        status="after_parse_error",
                        before_nodes=sum(before_counts.values()),
                        after_nodes=0,
                        error=str(exc)[:1000],
                    )
                )
                continue

            stats["analyzed_files"] += 1
            analyzed_commits.add(record.sha)
            files.append(
                AstFileRecord(
                    **common,
                    status="ok",
                    before_nodes=sum(before_counts.values()),
                    after_nodes=sum(after_counts.values()),
                )
            )
            for node_type, values in compare_node_counts(before_counts, after_counts).items():
                before_count, after_count, increase, decrease, net_change, absolute = values
                if absolute == 0:
                    continue
                changes.append(
                    AstChangeRecord(
                        run_id=snapshot.run_id,
                        repository=snapshot.name,
                        sha=record.sha,
                        path=path,
                        node_type=node_type,
                        before_count=before_count,
                        after_count=after_count,
                        increase=increase,
                        decrease=decrease,
                        net_change=net_change,
                    )
                )
        if progress is not None:
            progress(index, len(eligible), record.sha)

    stats["fix_commits_with_python_changes"] = len(python_commits)
    stats["analyzed_fix_commits"] = len(analyzed_commits)
    return AstResult(files=files, changes=changes, stats=stats)
