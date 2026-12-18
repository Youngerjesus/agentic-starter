# Microsoft DebugMCP runtime investigation

Use the standalone `debugmcp` MCP server when a bounded hypothesis needs live state: first divergence, unexpected values, call ordering, or a paused stack. Source reading and focused reproduction remain the default when they are decisive. Availability is not a reason to launch arbitrary code.

DebugMCP's tool metadata asks for `debug-live`. This reference supplies the equivalent breakpoint/step/inspect guidance for our existing `systematic-debugging` workflow. Read it before using those tools. Do not install the upstream VS Code workflow over this skill or let its tool-generated advice bypass the causal gate, mutation authority, or stopping rules. The standalone CLI has no VS Code test discovery; `testName` is not a test-launch mechanism.

## Session ownership and execution scope

The Session Root owns the debugger on trivial/standard routes. On hierarchical routes the Parent Debugger designates exactly one live session owner, normally itself or the direct-cause explorer. All other agents inspect source and already captured evidence; they must not start, stop, step, evaluate, or change breakpoints in that session. Transfer ownership only after the previous owner stops and reports `no-session`. One owner per MCP server, including separate debugging tasks sharing that server; if it is occupied, coordinate through the Root or use a separate explicitly isolated server.

Read-only roles may observe an authorized local fixture/test through MCP; this does not grant repository edits. Launching, continuing, restarting, attaching, conditional breakpoints, logpoints, and evaluating expressions can execute target code even under a read-only file sandbox. Use only the approved local reproduction with known effects. Do not run production, trading/order execution, credentialed integrations, or attach to an unrelated process under investigation authority. Do not evaluate assignments, calls with side effects, setters, or mutating expressions. Even property access may execute getters: prefer plain local values. If safe execution cannot be established, return the concrete gap to the Root instead of expanding execution scope.

## Before launch

1. Confirm the server is available and `get_debug_status` reports `no-session`; do not stop someone else's session.
2. Resolve the target repository, source file, selected adapter, launch command/test runner, and actual target interpreter. Pass absolute `fileFullPath` and the **target repository** as `workingDirectory`, never this skill's directory or the shared configuration repository.
3. Inspect effective adapters from that working directory (`debugmcp adapter list`). If `debugmcp` is not on shell PATH, resolve the absolute executable from user `mcp_servers.debugmcp.command` and invoke it; for a Node-plus-script registration preserve the configured script argument before the adapter subcommand. Do not assume desktop/shell PATHs match. User registrations are defaults; `.debugmcp.json` in that directory overrides the same adapter name. Pass `configurationName` explicitly when ambiguous.
4. Python adapter hosting and target execution are separate: the user tool venv hosts `debugpy.adapter`; `launch.python` must select the intended project interpreter. If a repository uses a venv/Conda/other runtime different from the user default, require a project registration with that target interpreter before launch. Never silently execute the application under the tool venv. Check dependencies and runner arguments for the selected target environment. Creating project configuration is a configuration mutation and requires current user authority; otherwise propose it to the Root.
5. For Python tests set `launch.program` to a compatible test-runner script/entrypoint and `launch.args` to the selected tests; do not rely on `testName`. DebugMCP 0.1.3 always supplies a program, so setting `launch.module` additionally produces debugpy's mutually-exclusive program/module error. A verified unittest example sets `launch.program` to a project runner script containing `import unittest` and `unittest.main(module=None)` and `launch.args` to `["discover", "-s", "${workspaceFolder}", "-p", "fixture_test.py"]`. Running stdlib `unittest/__main__.py` directly fails its relative imports; use a compatible script entrypoint. A pytest script entrypoint may be configured similarly but is not covered by the bundled smoke. Compiled targets need their built executable/symbols; other languages need a separately installed stdio DAP adapter.

## Observe one falsifiable hypothesis

State the hypothesis and expected observation first. Set a breakpoint before the first suspected divergence, then `start_debugging`. Confirm `get_debug_status` is paused at the expected file/line; a successful launch or `running` result is not proof of breakpoint arrival. Use bounded waits.

Use `list_variable_names` for discovery, then `get_variables_values` for specific relevant names. Step over/into/out only as needed to identify the first divergence and trace its upstream origin. Use `evaluate_expression` only for known read-only comparisons or arithmetic when values alone cannot test the hypothesis. Redact secrets before capturing or sharing values.

Record the launch environment, hypothesis, file/line, relevant observed values, experiment and result in the existing debug evidence/report. A paused location is direct runtime evidence, not proof of why the failure became possible. The Parent still revalidates material claims and applies direct/deeper cause, masked failure, alternate paths, and architecture-brake gates.

Always stop your session on success, error, cancellation, handoff, or inconclusive investigation, then verify `get_debug_status` reports `no-session`. Do not leave a paused process or breakpoints for the next task. If tools are unavailable, adapter validation fails, a breakpoint is missed, or runtime behavior cannot be safely reproduced, report the limitation and continue with source/tests where useful; do not claim live evidence.

## User setup and sharing

Official CLI: [Microsoft DebugMCP](https://github.com/microsoft/DebugMCP/blob/main/npm/cli/README.md). Install pinned `debugmcp@0.1.3` with Node >=20; install `debugpy==1.8.20` in an isolated user tool environment for Python adapter hosting. Register an absolute executable in user `~/.codex/config.toml` as `mcp_servers.debugmcp` with `args = ["serve", "--stdio"]`. An executable wrapper using absolute Node/package paths avoids desktop PATH assumptions. Preserve existing user settings. Restart Codex/start a new session to discover the server.

A reproducible isolated installation (macOS/Linux) is:

```sh
npm install --prefix "$HOME/.codex/tools/debugmcp" debugmcp@0.1.3
python3 -m venv "$HOME/.codex/tools/debugmcp/python"
"$HOME/.codex/tools/debugmcp/python/bin/python" -m pip install debugpy==1.8.20
```

The CLI entry is `$HOME/.codex/tools/debugmcp/node_modules/debugmcp/dist/debugmcp.js`. Register an absolute Node executable as MCP `command` with this absolute script path followed by `serve`, `--stdio` in `args`, or use a wrapper that executes those same absolute paths. Do not set MCP `cwd` to this shared repo. These installation steps run once per machine, not on every debugging task.

In examples below `debugmcp` means the installed CLI executable. Use the absolute configured wrapper, or absolute Node plus CLI script, when it is not on PATH. From the intended project directory, register the adapter with an explicit target interpreter (paths below are placeholders; substitute local absolute paths):

```sh
debugmcp adapter add python --user --command /absolute/tool-venv/bin/python --launch '{"python":"/absolute/default-target/bin/python","justMyCode":true}' --args -m debugpy.adapter
debugmcp adapter validate python
```

For a project-specific target, use the same command **without `--user`**, substituting the project's interpreter in `launch.python`. This writes `.debugmcp.json` in that project, preserving other registrations. Registering user defaults alone does not discover project venvs automatically. Adapter configuration contains local paths and should not be committed as portable template configuration.

The user MCP registration works across repositories on this machine. The workflow and custom debugging agents are inherited by repositories already sharing/copying this repo's `.codex/skills/systematic-debugging` and `.codex/agents/debug-*.toml` plus their existing `.codex/config.toml` registrations. Repositories without that shared configuration still have the MCP tools but do not automatically gain these agents or this skill. On another machine, install/register the server and adapter there; shared repository configuration does not transfer installed binaries or absolute home paths. Do not export all repo agents globally to solve this separation.

Opt-in verification runs only generated fixtures in two independent temporary workspaces and checks breakpoints, named variable reads, project interpreter/cwd, stepping, and stop:

```sh
python3 .codex/skills/systematic-debugging/scripts/verify_debugmcp.py --command /absolute/debugmcp --adapter-python /absolute/tool-venv/bin/python
```

It creates project overrides with two fresh target venvs, needing no debugpy installed in those targets. This is Python CLI evidence only, not proof of another language, production behavior, or model instruction compliance.
