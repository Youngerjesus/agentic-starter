# Python analysis

## Reproducible environment

The tested tool set is Python 3.12.5, Ruff 0.16.10, Radon 6.0.1, Pyright 1.1.414, Pyan3 2.9.0 and Grimp 3.17. Record the actual interpreter/tool versions; other versions require fresh validation. Create a dedicated environment outside the tracked project (the shell variable below is caller-selected):

```sh
export GARDEN_ENV="$(mktemp -d)/tools"
python3.12 -m venv "$GARDEN_ENV"
"$GARDEN_ENV/bin/python" -m pip install ruff==0.16.10 radon==6.0.1 pyright==1.1.414 pyan3==2.9.0 grimp==3.17
```

When existing project tests need already-installed dependencies, a caller may deliberately create the external environment with `--system-site-packages`; report this dependency source rather than treating it as an isolated install.

Use that environment's Python and prepend its bin directory to PATH so the helper discovers its tools. Installing/probing tools costs time within the agreed limit. Installation is not permission to change project dependencies or configuration.

```sh
"$GARDEN_ENV/bin/python" SKILL_DIR/scripts/analyze.py   --project-root PROJECT --scope src --scope tests --output REPORT.json --timeout 45
```

`SKILL_DIR`, `PROJECT` and `REPORT.json` are caller-selected paths, not repository-specific constants. Repeat `--scope` for each selected file/directory (including `.claude` explicitly when desired). Output defaults to compact format (<= 20,000 bytes) with exact counts/distributions and capped sample disclosures; use `--format detail` (or `--detail`) for full raw diagnostic output, and `--detail-output DETAIL.json` to persist full details outside the reviewed candidate while emitting compact output to `--output` or stdout. An existing report can be summarized or selectively queried without re-running tools using `--report REPORT.json` with `--file`, `--function`, and/or `--rule` (along with `--limit` and `--offset`). Choose fresh report paths: the helper refuses any existing output file or symlink and creates new files exclusively, with no overwrite option. A failed output write exits 2 and emits incomplete JSON on stdout while preserving existing contents. Omitting `--output` writes JSON to stdout. `--timeout` limits the whole analyzer invocation, including tool probes, not each tool individually. Exit 0 means execution completed even with warnings; exit 2 means incomplete. Neither exit status grants code-review PASS.

Process cleanup is supported on macOS and Linux using the inherited tool process group and bounded POSIX descendant cleanup. Windows has no validated equivalent cleanup mechanism in this helper; report that platform limitation and do not claim its timeout/process-lifecycle guarantees there.

## Basic tools and coverage

Run Ruff, Radon and Pyright over all selected Python files; report discovered targets, tool inputs, exclusions and tool-specific coverage separately. Hidden scopes and independent scripts must not silently vanish. Shell-embedded Python and dynamic imports need direct inspection/project runner checks; explain their coverage gap.

Ruff runs without cache and preserves existing project rules/configuration. The separately reported recommended structural diagnostics use max-branches 12, max-statements 50, max-args 5. These are diagnostics, not newly imposed mandatory project gates. Report rule counts, locations and settings. C901 and Radon's CC have different definitions; do not combine their values.

Radon CC: 1–10 recommended range, 11–20 investigate, 21 or more prioritize investigation. Report per-function results, distribution, maximum and counts with function denominator. Separate tests from operational code: assertions/fixtures can inflate CC without proving a design defect. A low score can still hide a serious state/lifecycle defect.

Pyright respects project configuration, including excludes and typing environment. For hidden explicit targets without an existing project config, the helper uses an external temporary include overlay with empty excludes to defeat Pyright's hidden-path default; it never rewrites project config. With project configuration, preserve exclusions and report their coverage consequences.

Its `filesAnalyzed` can include imported files and is not a selected-file coverage denominator. Report selected inputs, emitted exclusions/configuration, reported analyzed count and any uncertainty separately. A diagnostic severity is evidence to inspect, not proof of a required behavior violation. Missing tools, errors, parse failures, configuration failure or unexpected zero input make the relevant portion unverified/incomplete.

## Optional structural analysis

```sh
"$GARDEN_ENV/bin/python" SKILL_DIR/scripts/analyze.py   --project-root PROJECT --scope src --deep pyan3 --timeout 45
"$GARDEN_ENV/bin/python" SKILL_DIR/scripts/analyze.py   --project-root PROJECT --scope src --deep grimp   --package package_name --import-root PROJECT/src --timeout 45
```

Pyan3 reports static uses among functions/methods for selected Python files; inspect representative edges against source. Dynamic dispatch, reflection and monkeypatching can be missing or ambiguous. Grimp requires an importable package and caller-specified import root; independent scripts have no equivalent package graph. Report direct/transitive dependencies, actual paths, cycles and boundary/coverage limits. Do not equate edges with runtime calls or impose a universal fan-in/out threshold. Stable high fan-in helpers can be appropriate; splitting them may increase tracking burden.

Choose deep analysis when it will resolve a concrete ownership/dependency question within the agreed limit. If omitted, report why. Compare before/after under identical tools/configuration/scopes, or explain every changed condition. Inspect reexports, dynamic getattr and test patch consumers before deleting allegedly unused names.
