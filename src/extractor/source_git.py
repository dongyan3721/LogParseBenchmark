"""Read Git provenance for a donor without falling back to a parent repository."""
from pathlib import Path
import subprocess


def source_git(repo: Path, *args: str) -> str:
    repo = repo.resolve()
    if (repo / '.git').exists():
        cmd = ['git', '-C', str(repo)]
    else:
        location = repo.parent / '.donor-git-dir'
        if not location.is_file():
            raise ValueError(f'Missing Git metadata for donor {repo}')
        git_dir = Path(location.read_text(encoding='utf-8').strip()) / (repo.name + '.git')
        cmd = ['git', '--git-dir', str(git_dir), '--work-tree', str(repo)]
    return subprocess.check_output([*cmd, *args], text=True).strip()
