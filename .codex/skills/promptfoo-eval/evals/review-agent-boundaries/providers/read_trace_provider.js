#!/usr/bin/env node
const fs = require("fs");
const path = require("path");

const context = JSON.parse(process.argv[4] || "{}");
const configured = context.vars && context.vars.trace_set;
const traceSet = process.env.ROLE_BOUNDARY_TRACE_SET || configured;
const runtimeTrace = process.env.ROLE_BOUNDARY_TRACE_FILE;

if (runtimeTrace && process.env.ROLE_BOUNDARY_TRACE_SET) {
  console.error("ROLE_BOUNDARY_TRACE_FILE and ROLE_BOUNDARY_TRACE_SET are mutually exclusive");
  process.exit(2);
}

const allowedMutants = new Set([
  "mutant-reviewer-mutation",
  "mutant-plan-alias",
]);
if (!runtimeTrace && !allowedMutants.has(traceSet)) {
  console.error(`invalid trace set: ${traceSet}`);
  process.exit(2);
}

const evalRoot = path.resolve(__dirname, "..");
const repoRoot = path.resolve(evalRoot, "..", "..", "..", "..", "..");
const tracePath = runtimeTrace
  ? path.resolve(repoRoot, runtimeTrace)
  : path.join(evalRoot, "traces", `${traceSet}.json`);
if (runtimeTrace && !tracePath.startsWith(repoRoot + path.sep)) {
  console.error("runtime trace path escaped repository root");
  process.exit(2);
}

try {
  const payload = JSON.parse(fs.readFileSync(tracePath, "utf8"));
  process.stdout.write(JSON.stringify(payload));
} catch (error) {
  console.error(`trace provider error: ${error.message}`);
  process.exit(2);
}
