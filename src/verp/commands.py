import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from rich.table import Table

from verp.agent import AGENT_KIND_PREFIX, AgentKind, format_age, short_id
from verp.db import (
    AgentStatus,
    ProjectInfo,
    SCHEMA_VERSION,
    add_project,
    add_repo_to_project,
    all_project_infos,
    delete_project,
    AgentInfo,
    find_agents,
    get_all_agents,
    get_project,
    is_project_dir,
    is_repo_in_project,
    project_name_at,
    projects_using_repo,
    remove_agent,
    remove_repo_from_project,
)
from verp.git import (
    REPO_DIR,
    ahead_behind,
    branch_delete,
    worktree_prune,
    branch_exists,
    branch_prefix,
    clone,
    current_branch,
    extra_git_dirs,
    fetch,
    fetched_since,
    is_git_repo,
    mark_fetched,
    primary_branch,
    diff_shortstat,
    push,
    rebase,
    remote_url,
    repo_lock,
    reset_to_origin,
    rev_parse,
    run,
    worktree_add,
    worktree_changes,
    worktree_count,
    worktree_remove,
)
from verp.project import setup_new
from verp.status import (
    console,
    print_repo_status,
    print_untracked_repo_status,
    short_repo_status,
    short_untracked_repo_status,
)


@dataclass
class Worktree:
    project_dir: Path
    repo: str
    path: Path


def err(msg: str) -> None:
    print(f"error: {msg}", file=sys.stderr)


def get_current_project() -> ProjectInfo | None:
    cwd = Path.cwd().resolve()
    for p in [cwd, *cwd.parents]:
        name = project_name_at(p)
        if name is not None:
            return get_project(name)
    return None


def get_current_worktree() -> Worktree | None:
    result = run(["git", "rev-parse", "--show-toplevel"], check=False)
    if result.returncode != 0:
        return None
    wt = Path(result.stdout.strip()).resolve()
    project_dir = wt.parent
    if is_project_dir(project_dir):
        return Worktree(project_dir=project_dir, repo=wt.name, path=wt)
    return None


def _rollback_worktrees(
    branch: str, created: list[tuple[Path, Path, bool]]
) -> None:
    """Undo worktree_add calls: remove worktrees (including partially created
    ones), prune stale metadata, and delete branches that did not exist before.
    """
    for rp, worktree_dir, had_branch in reversed(created):
        with repo_lock(rp):
            worktree_remove(rp, worktree_dir)
            if worktree_dir.exists():
                shutil.rmtree(worktree_dir, ignore_errors=True)
            worktree_prune(rp)
            if not had_branch and branch_exists(rp, branch):
                branch_delete(rp, branch)


def project_name_error(name: str) -> str | None:
    """Why `name` can't be used for a new project, if so.

    Names may be nested with '/' (eg. `platform/user-auth/tests`). Segments
    starting with '_' are reserved for verp.
    """
    for segment in name.split("/"):
        if not segment:
            return "empty path segment"
        if segment in (".", ".."):
            return f"'{segment}' is not allowed"
        if segment.startswith("_"):
            return f"'{segment}': segments starting with '_' are reserved"
    return None


def project_root(project_info: ProjectInfo) -> Path:
    """The directory a project's name is relative to.

    eg. `hello/world` at `/a/hello/world` is rooted at `/a`.
    """
    depth = len(project_info.name.split("/"))
    return Path(project_info.path).parents[depth - 1]


def project_folders(project_info: ProjectInfo) -> list[Path]:
    """Directories inside a project's nested name.

    eg. `a/b/c` rooted at `/r` has folders `/r/a` and `/r/a/b`. Flat projects
    have none.
    """
    folders = []
    folder = project_root(project_info)
    for segment in project_info.name.split("/")[:-1]:
        folder = folder / segment
        folders.append(folder)
    return folders


def resolve_new_project(typed: str, cwd: Path) -> tuple[str, Path] | str:
    """Resolve `verp new <typed>` run in `cwd` to (name, project_dir).

    Nested names stay consistent with existing projects:
    - Inside a folder of an existing nested project, the name is relative to
      that project's root, so `verp new friend` in `/a/hello` next to
      `hello/world` gives `hello/friend`. Otherwise it's relative to `cwd`.
    - The new project's folders must not be another project's root, since
      that directory would then hold projects named relative to two
      different roots. This is returned as an error message.
    """
    project_dir = (cwd / typed).resolve()
    infos = all_project_infos()
    folder_roots = {
        folder: project_root(info)
        for info in infos
        for folder in project_folders(info)
    }
    root = next(
        (folder_roots[p] for p in [cwd, *cwd.parents] if p in folder_roots),
        cwd,
    )

    roots: dict[Path, list[str]] = {}
    for info in infos:
        roots.setdefault(project_root(info), []).append(info.name)
    for folder in project_dir.parents:
        if folder == root or not folder.is_relative_to(root):
            break
        if folder in roots:
            rel = project_dir.relative_to(folder)
            return (
                f"{folder} already has projects named relative to it"
                f" ({', '.join(sorted(roots[folder]))}); run `verp new {rel}`"
                f" from {folder} instead"
            )

    return str(project_dir.relative_to(root)), project_dir


def cmd_new(typed: str, repos: list[str]) -> int:
    typed = typed.strip("/")
    problem = project_name_error(typed)
    if problem is not None:
        err(f"invalid project name '{typed}': {problem}")
        return 1

    resolved = resolve_new_project(typed, Path.cwd().resolve())
    if isinstance(resolved, str):
        err(resolved)
        return 1
    name, project_dir = resolved
    return new_project(name, project_dir, repos)


def new_project(name: str, project_dir: Path, repos: list[str]) -> int:
    """Create project `name` at `project_dir` with worktrees for `repos`.

    `name` must already be resolved (see `resolve_new_project`). Reserved
    `_` segments are allowed here, for projects verp creates itself.
    """
    branch = f"{branch_prefix()}{name}"
    result = run(["git", "check-ref-format", "--branch", branch], check=False)
    if result.returncode != 0:
        err(f"invalid project name '{name}': '{branch}' is not a valid branch")
        return 1

    if project_dir.exists():
        err(f"project '{name}' already exists at {project_dir}")
        return 1

    for parent in project_dir.parents:
        parent_name = project_name_at(parent)
        if parent_name is not None:
            err(f"cannot create a project inside project '{parent_name}'")
            return 1

    # Validate all repos exist before creating anything
    repo_paths: list[Path] = []
    for repo in repos:
        rp = REPO_DIR / repo
        if not rp.is_dir():
            err(f"repo '{repo}' not found in {REPO_DIR}")
            return 1
        if not is_git_repo(rp):
            err(f"'{repo}' is not a git repository")
            return 1
        repo_paths.append(rp)

    project_dir.mkdir(parents=True)
    print(f"created {project_dir}")

    created: list[tuple[Path, Path, bool]] = []
    for repo, rp in zip(repos, repo_paths):
        worktree_dir = project_dir / repo
        with repo_lock(rp):
            had_branch = branch_exists(rp, branch)
            result = worktree_add(rp, branch, worktree_dir)
        created.append((rp, worktree_dir, had_branch))
        if result.returncode != 0:
            err(
                f"failed to create worktree for '{repo}':\n{result.stderr.strip()}"
            )
            _rollback_worktrees(branch, created)
            shutil.rmtree(project_dir, ignore_errors=True)
            return 1
        print(f"  {repo}: worktree at {worktree_dir} (branch {branch})")

    project_info = ProjectInfo(
        name=name,
        path=str(project_dir),
        branch=branch,
        repos=repos,
        version=SCHEMA_VERSION,
    )
    add_project(name, project_info)
    setup_new(project_info)
    return 0


def cmd_add(repos: list[str]) -> int:
    project_info = get_current_project()
    if project_info is None:
        err("not inside a verp project")
        return 1

    name = project_info.name
    project_dir = Path(project_info.path)

    repo_paths: list[Path] = []
    for repo in repos:
        if is_repo_in_project(name, repo):
            err(f"'{repo}' is already associated with project '{name}'")
            return 1
        rp = REPO_DIR / repo
        if not rp.is_dir():
            err(f"repo '{repo}' not found in {REPO_DIR}")
            return 1
        if not is_git_repo(rp):
            err(f"'{repo}' is not a git repository")
            return 1
        repo_paths.append(rp)

    created: list[tuple[Path, Path, bool]] = []
    added: list[str] = []
    for repo, rp in zip(repos, repo_paths):
        worktree_dir = project_dir / repo
        with repo_lock(rp):
            had_branch = branch_exists(rp, project_info.branch)
            result = worktree_add(rp, project_info.branch, worktree_dir)
        created.append((rp, worktree_dir, had_branch))
        if result.returncode != 0:
            err(
                f"failed to create worktree for '{repo}':\n{result.stderr.strip()}"
            )
            _rollback_worktrees(project_info.branch, created)
            for done_repo in added:
                remove_repo_from_project(name, done_repo)
            return 1
        print(
            f"{repo}: worktree at {worktree_dir} (branch {project_info.branch})"
        )
        add_repo_to_project(name, repo)
        added.append(repo)

    return 0


def cmd_remove(repo: str) -> int:
    project_info = get_current_project()
    if project_info is None:
        err("not inside a verp project")
        return 1

    name = project_info.name
    project_dir = Path(project_info.path)
    branch = project_info.branch
    repo = repo.rstrip("/")

    if not is_repo_in_project(name, repo):
        err(f"'{repo}' is not associated with project '{name}'")
        return 1

    print_repo_status(repo, project_dir, branch)

    answer = input("\nremove? [y/N] ").strip().lower()
    if answer != "y":
        print("aborted")
        return 1

    wt = project_dir / repo
    rp = REPO_DIR / repo

    with repo_lock(rp):
        if wt.is_dir():
            result = worktree_remove(rp, wt)
            if result.returncode != 0:
                err(f"failed to remove worktree: {result.stderr.strip()}")
                return 1
        else:
            worktree_prune(rp)

        if branch_exists(rp, branch):
            result = branch_delete(rp, branch)
            if result.returncode != 0:
                err(
                    f"failed to delete branch {branch}: {result.stderr.strip()}"
                )
                return 1

    remove_repo_from_project(name, repo)
    print(f"removed '{repo}' from project '{name}'")
    return 0


def cmd_where() -> int:
    project_info = get_current_project()
    if project_info is None:
        print("not in a verp project")
        return 1
    cwd = Path.cwd()
    project_dir = Path(project_info.path)
    rel = (
        cwd.relative_to(project_dir) if cwd.is_relative_to(project_dir) else cwd
    )
    worktree = get_current_worktree()
    print(f"project:  {project_info.name}")
    print(f"path:     {project_dir}")
    print(f"branch:   {project_info.branch}")
    if worktree:
        print(f"repo:     {worktree.repo}")
    if rel != Path("."):
        print(f"relative: {rel}")
    return 0


def cmd_status() -> int:
    project_info = get_current_project()
    if project_info is None:
        err("not inside a verp project")
        return 1

    project_dir = Path(project_info.path)

    printed = 0
    for repo in project_info.repos:
        if printed:
            print()
        print_repo_status(repo, project_dir, project_info.branch)
        printed += 1

    for path in extra_git_dirs(project_dir, project_info.repos):
        if printed:
            print()
        print_untracked_repo_status(path, project_info.branch)
        printed += 1

    return 0


def cmd_delete() -> int:
    project_info = get_current_project()
    if project_info is None:
        err("not inside a verp project")
        return 1
    return delete_project_interactively(project_info)


def project_loss_warnings(project_info: ProjectInfo) -> list[str]:
    """What deleting the project would lose: uncommitted changes, unpushed
    commits and files that aren't part of a repo."""
    project_dir = Path(project_info.path)
    branch = project_info.branch
    repos = project_info.repos
    warnings = []

    for repo in repos:
        wt = project_dir / repo
        if not wt.is_dir():
            continue

        changed, untracked = worktree_changes(wt)
        if changed or untracked:
            parts = []
            if changed:
                parts.append(f"{changed} modified")
            if untracked:
                parts.append(f"{untracked} untracked")
            warnings.append(f"{repo}: uncommitted changes ({', '.join(parts)})")

        sync = ahead_behind(f"origin/{branch}", "HEAD", wt)
        if sync is None:
            warnings.append(f"{repo}: branch not pushed to origin")
        else:
            ahead, _ = sync
            if ahead:
                warnings.append(
                    f"{repo}: {ahead} unpushed commit{'s' if ahead != 1 else ''}"
                )

    known = set(repos)
    for entry in project_dir.iterdir():
        if entry.name not in known:
            kind = "directory" if entry.is_dir() else "file"
            warnings.append(f"non-repo {kind}: {entry.name}")
    return warnings


def remove_project(
    project_info: ProjectInfo, keep_going: Callable[[str], bool]
) -> bool:
    """Delete the project's worktrees, branches and directory. On a failed
    git step, `keep_going` gets the error and says whether to carry on.
    Returns False if it stopped."""
    project_dir = Path(project_info.path)
    branch = project_info.branch
    for repo in project_info.repos:
        wt = project_dir / repo
        rp = REPO_DIR / repo
        if wt.is_dir():
            with repo_lock(rp):
                result = worktree_remove(rp, wt)
            if result.returncode != 0 and not keep_going(
                f"failed to remove worktree for {repo}: {result.stderr.strip()}"
            ):
                return False
        with repo_lock(rp):
            deleted = (
                branch_delete(rp, branch) if branch_exists(rp, branch) else None
            )
        if (
            deleted is not None
            and deleted.returncode != 0
            and not keep_going(
                f"failed to delete branch {branch} in {repo}:"
                f" {deleted.stderr.strip()}"
            )
        ):
            return False

    subprocess.run(["rm", "-rf", str(project_dir)], check=True)
    delete_project(project_info.name)
    return True


def delete_project_interactively(project_info: ProjectInfo) -> int:
    """Show what would be lost, ask, and delete the project's worktrees,
    branches and directory."""
    name = project_info.name
    warnings = project_loss_warnings(project_info)
    if warnings:
        print(f"project '{name}' has changes:")
        for w in warnings:
            print(f"  {w}")
    else:
        print(f"project '{name}' has no changes")

    answer = input("\ndelete? [y/N] ").strip().lower()
    if answer != "y":
        print("aborted")
        return 1

    def keep_going(error: str) -> bool:
        err(error)
        return input("keep going? [y/N] ").strip().lower() == "y"

    if not remove_project(project_info, keep_going):
        return 1
    print(f"deleted '{name}'")
    return 0


def _ff_worktree(wt: Path, repo: str, primary: str) -> int:
    changed, untracked = worktree_changes(wt)
    if changed or untracked:
        console.print(
            f"  {repo}  [dark_orange]uncommitted changes[/dark_orange]"
        )
        return 0

    sync = ahead_behind(f"origin/{primary}", "HEAD", wt)
    if sync is None:
        console.print(f"  {repo}  [red]could not determine status[/red]")
        return 1

    ahead, behind = sync
    if behind == 0:
        console.print(f"  {repo}  [grey70]up to date[/grey70]")
        return 0
    if ahead > 0:
        console.print(
            f"  {repo}  [dark_orange]diverged ({ahead} ahead, {behind} behind)[/dark_orange]"
        )
        return 0

    result = run(
        ["git", "merge", "--ff-only", f"origin/{primary}"], cwd=wt, check=False
    )
    if result.returncode != 0:
        console.print(f"  {repo}  [red]failed[/red]")
        if result.stderr.strip():
            err(result.stderr.strip())
        return 1
    n = behind
    console.print(
        f"  {repo}  [green]fast-forwarded ({n} commit{'s' if n != 1 else ''})[/green]"
    )
    return 0


def cmd_ff() -> int:
    worktree = get_current_worktree()
    if worktree is not None:
        primary = primary_branch(REPO_DIR / worktree.repo)
        if not primary:
            err(f"could not determine primary branch for {worktree.repo}")
            return 1
        return _ff_worktree(worktree.path, worktree.repo, primary)

    project_info = get_current_project()
    if project_info is None:
        err("not inside a verp project worktree or project directory")
        return 1

    project_dir = Path(project_info.path)
    rc = 0
    for repo in project_info.repos:
        wt = project_dir / repo
        if not wt.is_dir():
            console.print(f"  {repo}  [red]worktree missing[/red]")
            rc = 1
            continue
        primary = primary_branch(REPO_DIR / repo)
        if not primary:
            console.print(
                f"  {repo}  [red]could not determine primary branch[/red]"
            )
            rc = 1
            continue
        rc |= _ff_worktree(wt, repo, primary)
    return rc


def cmd_rebase(interactive: bool) -> int:
    worktree = get_current_worktree()
    if worktree is None:
        err("not inside a verp project worktree")
        return 1
    primary = primary_branch(REPO_DIR / worktree.repo)
    if not primary:
        err(f"could not determine primary branch for {worktree.repo}")
        return 1
    return rebase(worktree.path, f"origin/{primary}", interactive)


def cmd_push(force: bool) -> int:
    worktree = get_current_worktree()
    if worktree is None:
        err("not inside a verp project worktree")
        return 1
    branch = current_branch(worktree.path)
    if branch is None:
        err("could not determine current branch")
        return 1
    return push(worktree.path, branch, force)


def cmd_list() -> int:
    projects = all_project_infos()
    if not projects:
        print("no projects found")
        return 0

    # Nested names (eg. `platform/user-auth/tests`) are shown as a tree:
    # folders once, then each project under them by its last segment.
    folders: list[str] = []
    for i, project_info in enumerate(projects):
        if i:
            print()
        *parents, leaf = project_info.name.split("/")
        common = 0
        while (
            common < min(len(folders), len(parents))
            and folders[common] == parents[common]
        ):
            common += 1
        for depth in range(common, len(parents)):
            console.print(
                f"{'  ' * (depth + 1)}[grey70]{parents[depth]}/[/grey70]"
            )
        folders = parents

        indent = "  " * (len(parents) + 1)
        project_dir = Path(project_info.path)
        console.print(f"{indent}[bold]{leaf}[/bold]")
        for repo in project_info.repos:
            status = short_repo_status(repo, project_dir, project_info.branch)
            console.print(f"{indent}  {repo} {status}")
        for path in extra_git_dirs(project_dir, project_info.repos):
            status = short_untracked_repo_status(path)
            console.print(f"{indent}  {path.name} {status}")

    return 0


def cmd_repo_list() -> int:
    if not REPO_DIR.exists():
        print("no repos")
        return 0

    repos = sorted(d for d in REPO_DIR.iterdir() if d.is_dir())
    if not repos:
        print("no repos")
        return 0

    for rp in repos:
        if not is_git_repo(rp):
            continue

        primary = primary_branch(rp) or "?"
        url = remote_url(rp) or "?"
        wt_count = worktree_count(rp)

        print(f"  {rp.name}")
        print(f"    branch:    {primary}")
        print(f"    remote:    {url}")
        if wt_count > 0:
            print(f"    worktrees: {wt_count}")

    return 0


def cmd_repo_clone(url: str) -> int:
    REPO_DIR.mkdir(parents=True, exist_ok=True)
    return clone(url)


def cmd_repo_remove(repo: str) -> int:
    repo = repo.rstrip("/")
    rp = REPO_DIR / repo

    projects = projects_using_repo(repo)
    if not projects:
        err(f"'{repo}' is not used by any project")
        return 1

    rc = 0
    for project_name in projects:
        project_info = get_project(project_name)
        if project_info is None:
            continue
        project_dir = Path(project_info.path)
        branch = project_info.branch

        print_repo_status(repo, project_dir, branch)
        answer = (
            input(f"\nremove from '{project_name}'? [y/N] ").strip().lower()
        )
        if answer != "y":
            print("skipped")
            continue

        wt = project_dir / repo
        with repo_lock(rp):
            if wt.is_dir():
                result = worktree_remove(rp, wt)
                if result.returncode != 0:
                    err(f"failed to remove worktree: {result.stderr.strip()}")
                    rc = 1
                    continue
            else:
                worktree_prune(rp)

            if branch_exists(rp, branch):
                result = branch_delete(rp, branch)
                if result.returncode != 0:
                    err(
                        f"failed to delete branch {branch}: {result.stderr.strip()}"
                    )
                    rc = 1
                    continue

        remove_repo_from_project(project_name, repo)
        print(f"removed '{repo}' from project '{project_name}'")

    return rc


def cmd_repo_unclone(repo: str) -> int:
    rp = REPO_DIR / repo
    if not rp.is_dir():
        err(f"repo '{repo}' not found in {REPO_DIR}")
        return 1
    using = projects_using_repo(repo)
    if using:
        err(f"repo '{repo}' is used by project(s): {', '.join(using)}")
        return 1
    with repo_lock(rp):
        shutil.rmtree(rp)
    print(f"removed {rp}")
    return 0


def _sync_repo(repo: str, rp: Path) -> int:
    started = time.time()
    with repo_lock(rp):
        return _sync_repo_locked(repo, rp, started)


def _sync_repo_locked(repo: str, rp: Path, started: float) -> int:
    # Another verp command may have fetched while this one waited for the
    # lock. Fetching a large repo again right away costs a full round of
    # negotiation with the remote for nothing. Skipping is safe because the
    # marker is only touched under the lock, so that fetch and the reset
    # after it have finished by the time this command holds the lock.
    if fetched_since(rp, started):
        print("  fetched by another verp command just now")
    else:
        result = fetch(rp)
        if result.returncode != 0:
            err(f"fetch failed for {repo}:\n{result.stderr.strip()}")
            return 1
        mark_fetched(rp)

    primary = primary_branch(rp)
    if primary is None:
        err(f"could not determine primary branch for {repo}")
        return 1

    changed, untracked = worktree_changes(rp)
    if changed or untracked:
        print(f"  discarding {changed} changed, {untracked} untracked files")

    old = rev_parse(rp, "HEAD")
    result = reset_to_origin(rp, primary)
    if result.returncode != 0:
        err(f"reset failed for {repo}:\n{result.stderr.strip()}")
        return 1
    new = rev_parse(rp, "HEAD")

    if old is None or new is None or old == new:
        print("  already up to date")
    else:
        stat = diff_shortstat(rp, old, new)
        print(f"  {old[:10]}..{new[:10]}" + (f"  {stat}" if stat else ""))
    return 0


def _pull_repos(repos: list[str]) -> int:
    rc = 0
    for repo in repos:
        rp = REPO_DIR / repo
        if not rp.is_dir() or not is_git_repo(rp):
            continue
        print(f"pulling {repo}...")
        rc |= _sync_repo(repo, rp)
    return rc


def _check_worktrees(project_infos: list[ProjectInfo]) -> int:
    """Report worktrees that are missing from their projects.

    Worktrees share their remote-tracking refs with the central repo, so
    pulling the central repo already brings every worktree up to date.
    """
    rc = 0
    for project_info in project_infos:
        for repo in project_info.repos:
            wt = Path(project_info.path) / repo
            if not wt.is_dir():
                err(f"worktree missing: {wt}")
                rc = 1
    return rc


def _pull_worktree(worktree: Worktree) -> int:
    return _pull_repos([worktree.repo])


def _pull_project(project_info: ProjectInfo) -> int:
    rc = _pull_repos(project_info.repos)
    rc |= _check_worktrees([project_info])
    return rc


def _pull_all() -> int:
    repos = (
        [
            d.name
            for d in sorted(REPO_DIR.iterdir())
            if d.is_dir() and is_git_repo(d)
        ]
        if REPO_DIR.exists()
        else []
    )
    return _pull_repos(repos) | _check_worktrees(all_project_infos())


def cmd_pull(all: bool = False, project: bool = False) -> int:
    if all:
        return _pull_all()

    if project:
        project_info = get_current_project()
        if project_info is None:
            err("--project requires a verp project directory")
            return 1
        return _pull_project(project_info)

    # Location-driven
    worktree = get_current_worktree()
    if worktree is not None:
        return _pull_worktree(worktree)

    project_info = get_current_project()
    if project_info is not None:
        return _pull_project(project_info)

    return _pull_all()


def _format_directory(directory: str) -> str:
    from verp.agent import directory_parts

    parts = directory_parts(directory)
    result = ""
    if parts.project_name:
        result += f"[medium_purple1]{parts.project_name}[/medium_purple1]"
    if parts.suffix:
        result += f"[grey70]{parts.suffix}[/grey70]"
    return result


def _build_agent_table() -> Table:
    agents = get_all_agents()
    table = Table(box=None, padding=(0, 2), show_header=False, highlight=False)
    table.add_column()
    table.add_column()
    table.add_column()
    table.add_column()
    if not agents:
        table.add_row("[grey70]no agents[/grey70]", "", "", "")
    for agent in agents:
        prefix = AGENT_KIND_PREFIX.get(agent.agent_type, str(agent.agent_type))
        sid = f"{prefix}-{short_id(agent.session_id)}"
        if agent.status == AgentStatus.WORKING:
            color = "green"
        elif agent.status == AgentStatus.COMPACTING:
            color = "green"
        elif agent.status == AgentStatus.WAITING_PROMPT:
            color = "yellow"
        elif agent.status == AgentStatus.PAUSED:
            color = "grey70"
        else:
            color = "dark_orange"
        status_str = (
            f"{agent.status} ({agent.tool})" if agent.tool else agent.status
        )
        table.add_row(
            f"[bold]{sid}[/bold]",
            _format_directory(agent.directory),
            f"[{color}]{status_str}[/{color}]",
            f"[grey70]{format_age(agent.updated_at)}[/grey70]",
        )
    return table


def cmd_agent_list() -> int:
    agents = get_all_agents()
    if not agents:
        print("no agents")
        return 0
    console.print(_build_agent_table())
    return 0


def cmd_agent_monitor() -> int:
    from verp.monitor import AgentMonitor

    AgentMonitor().run()
    return 0


def find_one_agent(fragment: str) -> AgentInfo | str:
    """The agent whose session ID starts with `fragment`, or why there
    isn't exactly one."""
    agents = find_agents(fragment)
    if not agents:
        return f"no agent matching '{fragment}'"
    if len(agents) > 1:
        return f"'{fragment}' matches {len(agents)} agents"
    return agents[0]


def cmd_agent_clear(fragment: str) -> int:
    agent = find_one_agent(fragment)
    if isinstance(agent, str):
        err(agent)
        return 1
    remove_agent(agent.session_id)
    print(f"cleared {short_id(agent.session_id)}")
    return 0


def cmd_agent_focus(fragment: str) -> int:
    from verp.db import _terminal_info
    from verp.runner import focus_agent

    agent = find_one_agent(fragment)
    if isinstance(agent, str):
        err(agent)
        return 1
    problem = focus_agent(agent, opener=_terminal_info())
    if problem is not None:
        err(problem)
        return 1
    return 0
