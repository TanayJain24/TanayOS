from pathlib import Path

import pytest

from tanayos_agents import git as g
from conftest import git


def test_create_and_remove_worktree(git_repo):
    root = g.repo_root(git_repo)
    assert root == git_repo.resolve()
    wt = g.create_worktree(root, "fix-bug")
    assert wt.branch == "fix-bug"
    assert wt.path == (git_repo.parent / "myrepo-wt" / "fix-bug").resolve()
    assert (wt.path / "README.md").read_text() == "hello\n"
    assert g.current_branch(wt.path) == wt.branch
    assert wt.base_sha == g.head_sha(git_repo)
    listed = [w["worktree"] for w in g.list_worktrees(root)]
    assert str(wt.path) in [str(Path(p).resolve()) for p in listed]
    assert g.is_linked_worktree(root, wt.path, wt.branch)
    assert not g.is_linked_worktree(root, wt.path, "other-branch")
    assert not g.is_linked_worktree(root, git_repo, None)  # the main checkout is never removable
    assert not g.is_linked_worktree(root, git_repo.parent / "elsewhere", None)

    # collisions get -2, -3 (existing branch or folder)
    wt2 = g.create_worktree(root, "fix-bug")
    assert wt2.branch == "fix-bug-2" and wt2.path.name == "fix-bug-2"
    git(git_repo, "branch", "fix-bug-3")
    assert g.free_name(root, "fix-bug") == "fix-bug-4"
    g.remove_worktree(root, wt2.path, delete_branch=wt2.branch)

    # diff: modified tracked + untracked file
    (wt.path / "README.md").write_text("hello\nworld\n")
    (wt.path / "new.txt").write_text("x")
    d = g.diff_against(wt.path, wt.base_sha)
    assert "+world" in d and "new.txt" in d
    assert g.worktree_dirty(wt.path)

    g.remove_worktree(root, wt.path, delete_branch=wt.branch)
    assert not wt.path.exists()
    assert not (git_repo.parent / "myrepo-wt").exists()
    assert str(wt.path) not in git(git_repo, "worktree", "list", "--porcelain")
    assert wt.branch not in git(git_repo, "branch").split()


def test_non_git_dir(tmp_path):
    d = tmp_path / "plain"
    d.mkdir()
    assert g.repo_root(d) is None
