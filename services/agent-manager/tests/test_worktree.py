from pathlib import Path

import pytest

from tanayos_agents import git as g
from conftest import git


def test_create_and_remove_worktree(git_repo):
    root = g.repo_root(git_repo)
    assert root == git_repo.resolve()
    wt = g.create_worktree(root, "abcd1234", "fix-bug")
    assert wt.branch == "tanayos/abcd1234-fix-bug"
    assert wt.path == (git_repo.parent / "myrepo-tanayos-wt" / "abcd1234").resolve()
    assert (wt.path / "README.md").read_text() == "hello\n"
    assert g.current_branch(wt.path) == wt.branch
    assert wt.base_sha == g.head_sha(git_repo)
    listed = [w["worktree"] for w in g.list_worktrees(root)]
    assert str(wt.path) in [str(Path(p).resolve()) for p in listed]
    assert g.is_tanayos_worktree(root, wt.path, wt.branch)
    assert not g.is_tanayos_worktree(root, git_repo, "master")

    # same path / branch can't be reused
    with pytest.raises(g.GitError):
        g.create_worktree(root, "abcd1234", "fix-bug")

    # diff: modified tracked + untracked file
    (wt.path / "README.md").write_text("hello\nworld\n")
    (wt.path / "new.txt").write_text("x")
    d = g.diff_against(wt.path, wt.base_sha)
    assert "+world" in d and "new.txt" in d
    assert g.worktree_dirty(wt.path)

    g.remove_worktree(root, wt.path, delete_branch=wt.branch)
    assert not wt.path.exists()
    assert not (git_repo.parent / "myrepo-tanayos-wt").exists()
    assert str(wt.path) not in git(git_repo, "worktree", "list", "--porcelain")
    assert wt.branch not in git(git_repo, "branch")


def test_non_git_dir(tmp_path):
    d = tmp_path / "plain"
    d.mkdir()
    assert g.repo_root(d) is None
