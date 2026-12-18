#!/usr/bin/env python3
"""Opt-in live smoke: only generated fixtures, never repository application code."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import queue
import re
import subprocess
import sys
import tempfile
import threading
import venv


class MCP:
    def __init__(self, command: str):
        self.process = subprocess.Popen(
            [command, "serve", "--stdio"], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
        )
        self.messages: queue.Queue = queue.Queue()
        self.sequence = 0
        threading.Thread(target=self._read, daemon=True).start()
        self.request("initialize", {
            "protocolVersion": "2024-11-05", "capabilities": {},
            "clientInfo": {"name": "systematic-debugging-smoke", "version": "1"},
        })
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _read(self):
        for line in self.process.stdout:
            try:
                self.messages.put(json.loads(line))
            except ValueError:
                continue

    def send(self, value):
        self.process.stdin.write(json.dumps(value) + "\n")
        self.process.stdin.flush()

    def request(self, method, params):
        self.sequence += 1
        self.send({"jsonrpc": "2.0", "id": self.sequence, "method": method, "params": params})
        while True:
            result = self.messages.get(timeout=90)
            if result.get("id") == self.sequence:
                if "error" in result:
                    raise RuntimeError(result["error"])
                return result["result"]

    def tool(self, name, **arguments):
        result = self.request("tools/call", {"name": name, "arguments": arguments})
        if result.get("isError"):
            raise RuntimeError(result)
        raw = next(c["text"] for c in result["content"] if c["type"] == "text")
        try:
            value = json.loads(raw)
        except ValueError:
            value = raw
        print(json.dumps({"tool": name, "result": value}), flush=True)
        return value

    def evaluate(self, expression):
        output = self.tool("evaluate_expression", expression=expression)
        return output.rsplit("\nResult: ", 1)[1]

    def close(self):
        try:
            self.tool("stop_debugging")
        finally:
            self.process.terminate()
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=10)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--command", required=True, help="Absolute DebugMCP executable")
    parser.add_argument("--adapter-python", required=True, help="Interpreter with debugpy")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="debugmcp-smoke-") as directory:
        base = Path(directory).resolve()
        mcp = MCP(args.command)
        try:
            for index in (1, 2):
                workspace = base / f"repo-{index}"
                workspace.mkdir()
                venv.EnvBuilder(with_pip=False).create(workspace / ".venv")
                target_python = workspace / ".venv" / "bin" / "python"
                fixture = workspace / "fixture.py"
                fixture.write_text(
                    "import sys\nimport os\n"
                    "runtime_prefix = sys.prefix\nworkspace_seen = os.getcwd()\n"
                    f"value = {index * 10}\n"
                    "total = value + 2\n"
                    "print(total)\n"
                )
                config = {"version": 1, "adapters": {"python": {
                    "command": args.adapter_python, "args": ["-m", "debugpy.adapter"],
                    "type": "python", "extensions": [".py"], "transport": "stdio",
                    "launch": {"python": str(target_python), "justMyCode": True},
                }}}
                (workspace / ".debugmcp.json").write_text(json.dumps(config))
                mcp.tool("clear_all_breakpoints")
                mcp.tool("add_breakpoint", fileFullPath=str(fixture), line=6)
                mcp.tool("start_debugging", fileFullPath=str(fixture),
                         workingDirectory=str(workspace), configurationName="python")
                status = mcp.tool("get_debug_status", waitForPauseSeconds=15)
                assert status["status"] == "paused", status
                assert status["state"]["currentLine"] == 6, status
                assert status["state"]["fileFullPath"] == str(fixture), status
                names = mcp.tool("list_variable_names", scope="local")
                values = mcp.tool("get_variables_values", variableNames=["value", "runtime_prefix", "workspace_seen"])
                named_values = dict(re.findall(r"^  (\w+): (.+) \(\w+\)$", values, re.MULTILINE))
                assert named_values["value"] == str(index * 10), values
                assert named_values["runtime_prefix"] == repr(str(workspace / ".venv")), values
                assert named_values["workspace_seen"] == repr(str(workspace)), values
                # Exact read-only expressions establish environment and cwd independently.
                assert mcp.evaluate(f"runtime_prefix == {str(workspace / '.venv')!r}") == "True (bool)"
                assert mcp.evaluate(f"workspace_seen == {str(workspace)!r}") == "True (bool)"
                assert mcp.evaluate("value") == f"{index * 10} (int)"
                mcp.tool("step_over")
                assert mcp.evaluate("total") == f"{index * 10 + 2} (int)"
                mcp.tool("stop_debugging")
                assert mcp.tool("get_debug_status")["status"] == "no-session"
                print(f"PASS repo-{index}: breakpoint, named variables, selected interpreter/cwd, step, stop", flush=True)
            # Verify the documented test-runner recipe, not unsupported launch.module.
            test_file = workspace / "fixture_test.py"
            test_file.write_text(
                "import unittest\n"
                "class Example(unittest.TestCase):\n"
                "    def test_total(self):\n"
                "        value = 30\n"
                "        total = value + 2\n"
                "        self.assertEqual(total, 32)\n"
            )
            runner = workspace / "run_tests.py"
            runner.write_text("import unittest\nunittest.main(module=None)\n")
            config["adapters"]["python"]["launch"].update({
                "program": str(runner),
                "args": ["discover", "-s", "${workspaceFolder}", "-p", "fixture_test.py"],
            })
            (workspace / ".debugmcp.json").write_text(json.dumps(config))
            mcp.tool("clear_all_breakpoints")
            mcp.tool("add_breakpoint", fileFullPath=str(test_file), line=5)
            mcp.tool("start_debugging", fileFullPath=str(test_file),
                     workingDirectory=str(workspace), configurationName="python")
            status = mcp.tool("get_debug_status", waitForPauseSeconds=15)
            assert status["status"] == "paused" and status["state"]["currentLine"] == 5, status
            assert status["state"]["fileFullPath"] == str(test_file), status
            assert mcp.evaluate("value") == "30 (int)"
            mcp.tool("step_over")
            assert mcp.evaluate("total") == "32 (int)"
            mcp.tool("stop_debugging")
            assert mcp.tool("get_debug_status")["status"] == "no-session"
            print("PASS unittest runner: explicit program/args, test breakpoint, value, step, stop", flush=True)
        finally:
            mcp.close()


if __name__ == "__main__":
    main()
