"""The Agy provider hard limit defaults to four hours plus a 60-second margin."""
import inspect

from claude_agy_teamwork import cli
from claude_agy_teamwork.engine import SimpleHarnessEngine
from claude_agy_teamwork.provider_runtime import build_agy_argv


def test_engine_and_cli_default_agy_timeout_is_four_hours_plus_margin():
    assert inspect.signature(SimpleHarnessEngine).parameters['agy_timeout_seconds'].default == 14460
    args = cli.build_parser().parse_args(['status', '--task-id', 'x'])
    assert args.agy_timeout_seconds == 14460
    assert args.claude_timeout_seconds == 1800


def test_default_timeout_reaches_print_timeout(tmp_path):
    engine = SimpleHarnessEngine(tmp_path)
    argv = build_agy_argv('agy', 'work', timeout_seconds=engine.agy_timeout_seconds)
    assert any('14460' in arg for arg in argv if 'timeout' in arg)
