# Skill: Git workflow for TanayOS agents

## Purpose
Rules every TanayOS-launched coding agent follows for git, in any project. A project skill
(e.g. `pantheon`) may add stricter rules; the stricter rule wins.

## Your workspace
- TanayOS gives each agent its own git worktree + branch (worktrees live NEXT TO the repo,
  e.g. `../<repo>-wt-*` or `../<repo>-worktrees/<slug>`), or the main checkout when
  `use_worktree` is off. Work ONLY in the directory you were started in and on the branch
  you were given. Never `cd` into, edit, commit in, or check out branches in another
  worktree or the main checkout — other agents/the user may be working there.
- Don't switch branches inside your worktree unless the task says to. Don't create,
  remove or prune worktrees (`git worktree add/prune`) unless asked.
- Start by confirming where you are:
  `git rev-parse --show-toplevel`, `git rev-parse --abbrev-ref HEAD`, `git status --short`.
- Existing uncommitted changes you didn't make belong to someone else: don't stash,
  reset, checkout over, or commit them. Ask.

## System git is 2.15 (/usr/local/bin/git) — avoid newer syntax
- No `git switch` / `git restore` (2.23) → use `git checkout <branch>`,
  `git checkout -b <new>`, `git checkout -- <file>` (only on your own changes).
- No `git branch --show-current` (2.22) → `git rev-parse --abbrev-ref HEAD`.
- No `git worktree remove/move` (2.17), no `git init -b` (2.28), no `--initial-branch`.
- No `git stash push --pathspec-from-file`, no `git restore --staged` → `git reset HEAD <file>`.
- `git -C <dir>`, `git worktree add/list/prune`, `git stash push -m`, `git pull --rebase`,
  `git log --oneline -n N` all work. `/usr/bin/git` (Apple, 2.39) exists but don't depend
  on it unless the user says so.

## Hard rules
- NEVER force-push (`--force`, `-f`, `--force-with-lease`, `+refspec`) to any branch.
- NEVER push to `main`, `master`, `prod`, `production` (or the project's production
  branch, e.g. Pantheon `main`) without explicit user confirmation in this session.
- Ask before ANY `git push` unless the task explicitly says to push that branch.
- Never `--no-verify`, never change `core.hooksPath` or edit hooks/CI config unless asked.
- Never rewrite published history: no `rebase`/`commit --amend`/`reset --hard` on commits
  that are already on a remote. Local, unpushed commits on your own branch are fine.
- No destructive cleanup: `git clean -fdx`, `git reset --hard`, `git checkout -- .`,
  `git branch -D`, `git stash drop/clear` only with confirmation.
- Never commit secrets: `.env*`, `key.env`, `*.pem`, credentials, tokens, `.vercel/`.
  Check `git status` and `git diff --cached --stat` before every commit; stage files by
  name (`git add path/...`), not `git add -A` blindly.
- Don't commit build output, `node_modules/`, venvs, large data/models; respect `.gitignore`.
- Never change git config (user.name/email, remotes) unless asked.

## Commits
- Small, single-purpose commits. Don't mix refactors/formatting with behaviour changes.
- Subject: imperative or plain-English sentence describing the effect, ≤ ~72 chars, no
  trailing period, no type prefixes unless the repo uses them. Match the repo's
  `git log --oneline -15` style. Examples from these repos:
  "Show layout-shaped skeletons while portal pages load",
  "Fix overview charts growing too tall or drawing at the wrong size".
- Body (optional): why, notable trade-offs, `Closes #N` when the repo uses GitHub issues.
- End with any attribution trailer the session/system requires.
- Branch names: `fix/<issue#>-<slug>`, `feature/<issue#>-<slug>` (or the project's own
  convention).

## Syncing
- To update your branch: `git fetch origin` then `git rebase origin/<base>` only if your
  commits are unpushed; otherwise `git merge origin/<base>`. Resolve conflicts carefully;
  if unsure, stop and report.
- Merging into shared branches (`staging`, `main`, `develop`) is the user's call — propose
  it, don't do it.

## When finished
Report: branch, worktree path, commits made (`git log --oneline origin/<base>..HEAD`),
files changed (`git diff --stat`), checks run and results, and whether anything is
unpushed. Leave the worktree clean (everything committed) or explain what's left.
