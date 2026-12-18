#!/usr/bin/env bash
set -euo pipefail

fail() {
  printf 'init_worktree.sh: %s\n' "$*" >&2
  exit 1
}

if [ "$#" -ne 1 ]; then
  fail "usage: scripts/init_worktree.sh <sequence-worktree-path>"
fi

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
source_root="$(cd "$script_dir/.." && pwd -P)"
target_arg="$1"

[ -d "$target_arg" ] || fail "sequence worktree path does not exist: $target_arg"

target_root_raw="$(git -C "$target_arg" rev-parse --show-toplevel 2>/dev/null)" \
  || fail "sequence worktree path is not inside a git worktree: $target_arg"
target_root="$(cd "$target_root_raw" && pwd -P)"
target_path="$(cd "$target_arg" && pwd -P)"

[ "$target_path" = "$target_root" ] \
  || fail "sequence worktree path must be the git worktree root: $target_arg"

source_common="$(git -C "$source_root" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)" \
  || fail "source root is not a git repository: $source_root"
target_common="$(git -C "$target_root" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)" \
  || fail "target root is not a git repository: $target_root"

[ "$source_common" = "$target_common" ] \
  || fail "sequence worktree must belong to the same git repository as $source_root"

primary_worktree=""
while IFS= read -r line; do
  case "$line" in
    worktree\ *)
      primary_worktree="${line#worktree }"
      break
      ;;
  esac
done < <(git -C "$target_root" worktree list --porcelain)

[ -n "$primary_worktree" ] || fail "cannot identify primary git worktree"
primary_worktree="$(cd "$primary_worktree" && pwd -P)"

[ "$target_root" != "$primary_worktree" ] \
  || fail "target is the primary/main worktree; goal-requirements implementation requires an isolated sequence worktree"

branch="$(git -C "$target_root" symbolic-ref --quiet --short HEAD 2>/dev/null || true)"
[ -n "$branch" ] || fail "sequence worktree must be on a named non-main branch"
[ "$branch" != "main" ] || fail "sequence worktree branch is main; use a non-main sequence branch"

while IFS= read -r head_record; do
  mode="${head_record%% *}"
  tracked_path="${head_record#*$'\t'}"
  if [ "$tracked_path" = "data" ] && [ "$mode" = "120000" ]; then
    fail "sequence worktree HEAD must not track data as a symbolic link"
  fi
done < <(git -C "$target_root" ls-tree HEAD -- data)

while IFS= read -r index_record; do
  mode="${index_record%% *}"
  tracked_path="${index_record#*$'\t'}"
  if [ "$tracked_path" = "data" ] && [ "$mode" = "120000" ]; then
    fail "sequence worktree must not track data as a symbolic link"
  fi
done < <(git -C "$target_root" ls-files --stage -- data)

[ ! -L "$target_root/data" ] \
  || fail "sequence worktree data path must be a real directory, not a symbolic link"

[ -x "$target_root/scripts/verify" ] \
  || fail "target worktree is missing executable scripts/verify"

if [ -d "$primary_worktree/data/historical" ] && [ ! -e "$target_root/data/historical" ] && [ ! -L "$target_root/data/historical" ]; then
  mkdir -p "$target_root/data"
  ln -s "$primary_worktree/data/historical" "$target_root/data/historical"
  printf 'linked historical data: %s -> %s\n' "$target_root/data/historical" "$primary_worktree/data/historical"
fi

printf 'worktree setup ok: %s (%s)\n' "$target_root" "$branch"
