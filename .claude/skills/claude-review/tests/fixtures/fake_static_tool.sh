#!/bin/sh
# Controlled stand-in for ruff, radon and pyright; tests symlink it under each tool's name.
# It is a stable checked-in file so macOS assesses it once, not on every test run.
name=${0##*/}
last=
for arg do last=$arg; done
case " $* " in *" --version "*) echo "$name 1.0"; exit 0;; esac
case $name in
ruff)
    case " $* " in
    *" --show-files "*) for arg do case $arg in *.py) echo "$arg";; esac; done;;
    *" --show-settings "*) echo 'controlled settings';;
    *) echo '[]';;
    esac;;
radon)
    printf '{"%s": [{"type": "function", "name": "retained_function", "complexity": 1, "rank": "A", "lineno": 1, "endline": 2, "col_offset": 0}]}\n' "$last";;
*)
    echo '{"summary": {"filesAnalyzed": 1}, "generalDiagnostics": []}';;
esac
