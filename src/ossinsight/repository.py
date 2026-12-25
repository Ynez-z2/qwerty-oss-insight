"""使用 GitPython 准备固定版本的真实开源仓库。"""

from pathlib import Path

from git import Repo

from ossinsight.models import RepositorySnapshot, RepositorySpec


def prepare_repository(
    spec: RepositorySpec, work_dir: str | Path, run_id: str
) -> RepositorySnapshot:
    destination = Path(work_dir).expanduser().resolve() / spec.name
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        repo = Repo(destination)
    else:
        repo = Repo.clone_from(spec.url, destination)

    try:
        head_sha = repo.commit(spec.rev).hexsha
    except Exception as exc:
        raise ValueError(
            f"仓库 {spec.name} 中找不到版本 {spec.rev}，请检查 repositories.json。"
        ) from exc

    return RepositorySnapshot(
        run_id=run_id,
        name=spec.name,
        url=spec.url,
        rev=spec.rev,
        local_path=str(destination),
        head_sha=head_sha,
    )
