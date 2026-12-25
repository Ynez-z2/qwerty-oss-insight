"""组员 A 模块：提交历史与文件变更挖掘。"""

from dataclasses import dataclass
from datetime import timezone
import re

from git import Repo

from ossinsight.models import CommitRecord, FileChangeRecord, RepositorySnapshot

FIX_PATTERN = re.compile(
    r"\b(?:fix(?:e[sd]|ing)?|bug(?:fix)?|regression|crash|defect)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class MiningResult:
    commits: list[CommitRecord]
    file_changes: list[FileChangeRecord]


def is_fix_commit(message: str) -> bool:
    """按完整单词识别修复提交，避免把 fixture 误判为 fix。"""

    return FIX_PATTERN.search(message) is not None


def mine_repository(
    snapshot: RepositorySnapshot,
    since: str,
    until: str,
    max_commits: int = 0,
) -> MiningResult:
    repo = Repo(snapshot.local_path)
    options: dict[str, str | int] = {"since": since, "until": until}
    if max_commits > 0:
        options["max_count"] = max_commits

    commits: list[CommitRecord] = []
    file_changes: list[FileChangeRecord] = []
    for commit in repo.iter_commits(rev=snapshot.rev, **options):
        message = str(commit.message)
        is_merge = len(commit.parents) > 1
        stats = {} if is_merge else commit.stats.files
        authored_at = commit.authored_datetime.astimezone(timezone.utc).isoformat()
        committed_at = commit.committed_datetime.astimezone(timezone.utc).isoformat()
        insertions = sum(int(item["insertions"]) for item in stats.values())
        deletions = sum(int(item["deletions"]) for item in stats.values())
        commits.append(
            CommitRecord(
                run_id=snapshot.run_id,
                repository=snapshot.name,
                sha=commit.hexsha,
                author_name=str(commit.author.name or "unknown"),
                author_email=str(commit.author.email or "unknown"),
                authored_at=authored_at,
                committed_at=committed_at,
                subject=str(commit.summary),
                message=message,
                is_merge=is_merge,
                is_fix=is_fix_commit(message),
                files_changed=len(stats),
                insertions=insertions,
                deletions=deletions,
            )
        )
        for path, item in stats.items():
            file_changes.append(
                FileChangeRecord(
                    run_id=snapshot.run_id,
                    repository=snapshot.name,
                    sha=commit.hexsha,
                    path=path,
                    insertions=int(item["insertions"]),
                    deletions=int(item["deletions"]),
                )
            )
    return MiningResult(commits=commits, file_changes=file_changes)
