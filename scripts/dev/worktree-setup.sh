#!/usr/bin/env bash
# Prepare a fresh git worktree quickly by symlinking heavy local dependencies
# from the main checkout: node_modules (root and src/*/), Python .venv
# (root and src/*/). Secrets (.env*, *.pem, .vercel, credentials) are never
# touched. Idempotent: re-running is a no-op; a real directory is never
# replaced.
#
# Usage: scripts/dev/worktree-setup.sh [target-worktree]   (default: current worktree)
#
# Not covered here (by design):
#   - build outputs (for example src/<package>/.next): sharing them between
#     worktrees that build in parallel corrupts them; the build recreates them.
#   - data/historical: handled by scripts/init_worktree.sh.
set -euo pipefail

say() { printf 'worktree-setup: %s\n' "$*"; }
fail() { printf 'worktree-setup: %s\n' "$*" >&2; exit 1; }

target_arg="${1:-.}"
[ -d "$target_arg" ] || fail "target does not exist: $target_arg"
target="$(git -C "$target_arg" rev-parse --show-toplevel 2>/dev/null)" \
  || fail "target is not inside a git worktree: $target_arg"
target="$(cd "$target" && pwd -P)"

main=""
while IFS= read -r line; do
  case "$line" in
    worktree\ *) main="${line#worktree }"; break ;;
  esac
done < <(git -C "$target" worktree list --porcelain)
[ -n "$main" ] || fail "cannot identify the main checkout"
main="$(cd "$main" && pwd -P)"

[ "$target" != "$main" ] || fail "target is the main checkout ($main); run this in a separate worktree"

say "main:   $main"
say "target: $target"

linked=0 ok=0 skipped=0

link_dir() {
  local rel="$1" src="$main/$1" dst="$target/$1" current
  [ -d "$src" ] && [ ! -L "$src" ] || return 0
  if [ -L "$dst" ]; then
    current="$(readlink "$dst")"
    if [ "$current" = "$src" ] && [ -d "$dst" ]; then
      ok=$((ok + 1)); return 0
    fi
    ln -sfn "$src" "$dst"
    say "fixed symlink: $rel -> $src (was $current)"
    linked=$((linked + 1)); return 0
  fi
  if [ -e "$dst" ]; then
    say "skip $rel: a real directory already exists in the target"
    skipped=$((skipped + 1)); return 0
  fi
  if [ ! -d "$(dirname "$dst")" ]; then
    say "skip $rel: parent directory does not exist in the target"
    skipped=$((skipped + 1)); return 0
  fi
  ln -s "$src" "$dst"
  say "linked: $rel -> $src"
  linked=$((linked + 1))
}

link_dir node_modules
link_dir .venv
for pkg in "$main"/src/*/; do
  [ -d "$pkg" ] || continue
  name="$(basename "$pkg")"
  link_dir "src/$name/node_modules"
  link_dir "src/$name/.venv"
done

# .gitignore patterns like `node_modules/` match directories only, so a symlink
# would show up as untracked. Ignore the symlink names in the shared info/exclude.
exclude="$(git -C "$target" rev-parse --path-format=absolute --git-path info/exclude)"
mkdir -p "$(dirname "$exclude")"
touch "$exclude"
for pattern in '/node_modules' '/.venv' '/src/*/node_modules' '/src/*/.venv'; do
  if ! grep -qxF -- "$pattern" "$exclude"; then
    printf '%s\n' "$pattern" >> "$exclude"
    say "added to $exclude: $pattern"
  fi
done

say "done: linked/fixed=$linked already-ok=$ok skipped=$skipped"
if [ -d "$main/data/historical" ] && [ ! -e "$target/data/historical" ]; then
  say "hint: data/historical is linked by scripts/init_worktree.sh <worktree>"
fi
