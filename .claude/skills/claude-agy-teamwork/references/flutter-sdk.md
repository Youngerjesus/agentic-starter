# Opt-in host Flutter SDK capability

Moved from `SKILL.md` (2026-11-14 guideline compaction). Read only when `SKILL.md` points here.


### Opt-in host Flutter SDK capability

Use `--flutter-sdk` at `init` or an idle task's `run`, `resume`, or `repair` when
the accepted task needs Flutter or Dart builds. The Harness resolves `flutter` and
Git from absolute host PATH entries independent of the candidate, follows the
installed Flutter executable to the real SDK root, and binds that root, its actual
Git HEAD and Git-described version to task state. Dirty tracked SDK files,
including altered launchers, block access. Subsequent rounds keep the binding; a
missing, replaced, or updated host SDK blocks dispatch for explicit resolution.
The SDK must contain a real `.git` directory, `bin/flutter`, `bin/dart`, and
`bin/cache`; a copied SDK without Git metadata or a candidate-controlled
executable is rejected.

Before provider launch the Harness creates a task-owned copy of the verified SDK
under the task directory, outside the candidate and controls. On this Darwin host,
the copy uses APFS clonefile semantics and retains real Git metadata; source and
launcher contents remain independent of the shared installation. Subsequent rounds
validate and reuse that exact copy, while an incomplete staging directory blocks
until operational recovery. The task-owned native project permits read access to
the copied SDK tree, write access to the copy's `bin/cache`, the exact canonical
workspace, and the task-owned pub cache. When sandboxing is ON, the terminal receives the copy's
`bin` directory for SDK execution, its cache for writes, and the exact canonical
workspace for app source and build outputs. Direct native Seatbelt
checks confirmed that this combination executes a task-owned binary and writes
the task-owned cache while denying writes to other files in `bin` and controls.
Before dispatch, the Harness reads Flutter lockfiles in the canonical workspace
and clones only their exact public `pub.dev` package directories and matching
checksum metadata from the host's public pub cache into the task-owned `PUB_CACHE`.
It rejects redirected package paths and digest mismatches, and requires PyYAML
to parse lockfiles. This permits offline dependency resolution without exposing
the host pub-cache configuration or credentials. For web and iOS tasks, the
provider environment sets `ANDROID_HOME` and `ANDROID_SDK_ROOT` empty so Flutter
does not inspect an unrelated private Android installation at startup.
No shared SDK cache write, SDK installation, upgrade, or source edit is authorized;
with sandboxing OFF these restrictions depend on the task contract and review,
not terminal OS enforcement. The task-owned SDK clone, public pub-cache seeding,
launchers, and output paths are provisioned in either mode.

The Harness prepends task-owned `flutter` and `dart` launchers to provider PATH.
They remove the task's `GIT_DIR`/`GIT_WORK_TREE`/`GIT_CEILING_DIRECTORIES` overrides
only for those SDK commands, so Flutter sees the copied SDK's real Git metadata; ordinary
commands retain the task-private workspace Git boundary. `PUB_CACHE` points to the
task-owned `<task_dir>/controls/flutter-pub-cache`; the WORK prompt states that absolute
path and requires native children to export exactly it, never a relative path (a relative
`PUB_CACHE` creates an out-of-scope tree inside the workspace). App `.dart_tool` and build outputs remain inside
the canonical workspace and task scope. Pass the exact exception and allowed paths
to native Boost children. The task's local PostgreSQL project, when configured,
retains its private-path deny rules and named database limits alongside these
narrow SDK grants. Other outside-workspace source, configuration, credential, and
home-directory access remains prohibited.
