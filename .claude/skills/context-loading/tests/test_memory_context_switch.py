"""The switch `[retrieval] context_loader` in the agent-memory config.toml (requirement 056, plan C25 item 5) is
off unless it is `true`: then `memory-context` exits 0 at once with {"ok": false, "memory": "off"} and runs no
am (no DB, no model). On, a working am's package is passed through. Fake `am` scripts only."""

from __future__ import annotations

from shlex import quote

from memory_context_support import run


def test_switch_off_exits_without_reading_input_or_running_am(tmp_path):
    """No config, no [retrieval] table, false, or anything but `true`: exit without requesting input or running am."""
    marker = tmp_path / "am-ran"
    body = f"touch {quote(str(marker))}; exit 9"
    for config in (None, "[db]\nport = 5432\n", "[retrieval]\ncontext_loader = false\n",
                   "[retrieval]\ncontext_loader = \"true\"\n", "[other]\ncontext_loader = true\n",
                   "[retrieval]\n# context_loader = true\n", "[retrieval] # on\n[other]\ncontext_loader = true\n"):
        code, out = run(tmp_path, "--llm", "claude", am_body=body, config=config, stdin=None)
        assert code == 0 and out["ok"] is False and out["memory"] == "off" and out["reason"] == "switched_off", config
        assert not marker.exists()


def test_switch_on_accepts_spacing_and_comments_and_passes_the_package_through(tmp_path):
    """Spacing and trailing comments as TOML (config.py) allows them, the header's included."""
    body = 'cat "$3" > /dev/null; echo \'{"ok": true, "no_memory": false, "package": {"items": [{"id": "m1"}]}}\''
    for config in ("[retrieval]\ncontext_loader=true\n", "  [ retrieval ]  \n  context_loader = true  # on\n",
                   "[retrieval] # memory step\ncontext_loader = true\n"):
        code, out = run(tmp_path, "--llm", "claude", am_body=body, config=config)
        assert code == 0 and out["ok"] is True and out["package"]["items"] == [{"id": "m1"}], config
