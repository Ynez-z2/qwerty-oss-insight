"""系统使用的数据实体。"""

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class RepositorySpec:
    name: str
    url: str
    rev: str = "main"


@dataclass(frozen=True)
class AnalysisBatch:
    """分析批次实体，对应一次采集与分析运行记录。"""

    run_id: str
    created_at: str
    since: str
    until: str
    max_commits: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class RepositorySnapshot:
    run_id: str
    name: str
    url: str
    rev: str
    local_path: str
    head_sha: str


@dataclass(frozen=True)
class CommitRecord:
    run_id: str
    repository: str
    sha: str
    author_name: str
    author_email: str
    authored_at: str
    committed_at: str
    subject: str
    message: str
    is_merge: bool
    is_fix: bool
    files_changed: int
    insertions: int
    deletions: int


@dataclass(frozen=True)
class FileChangeRecord:
    run_id: str
    repository: str
    sha: str
    path: str
    insertions: int
    deletions: int


@dataclass(frozen=True)
class AstFileRecord:
    run_id: str
    repository: str
    sha: str
    path: str
    change_type: str
    is_test: bool
    status: str
    before_nodes: int
    after_nodes: int
    error: str = ""


@dataclass(frozen=True)
class AstChangeRecord:
    run_id: str
    repository: str
    sha: str
    path: str
    node_type: str
    before_count: int
    after_count: int
    increase: int
    decrease: int
    net_change: int
