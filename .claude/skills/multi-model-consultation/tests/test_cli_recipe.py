"""Execute the documented recipe against local fake CLIs, never live providers."""
import json, os, re, tempfile, unittest
from pathlib import Path
from unittest.mock import patch

source=(Path(__file__).resolve().parents[1]/'references/cli-consultation.md').read_text()
namespace={}
exec(compile(re.search(r'```python\n(.*?)\n```',source,re.S)[1],'<documented recipe>','exec'),namespace)
consult=namespace['consult']

class RecipeTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.base=Path(self.temp.name)
        self.bin=self.base/'bin';self.bin.mkdir()
        script='#!/usr/bin/env python3\nimport json,sys\nprint(json.dumps({"argv":sys.argv[1:],"stdin":sys.stdin.read()}))\n'
        for name in ['claude','codex','agy']:
            p=self.bin/name;p.write_text(script);p.chmod(0o700)
        self.env=patch.dict(os.environ,{'PATH':str(self.bin)+os.pathsep+os.environ['PATH']});self.env.start()
    def tearDown(self):
        self.env.stop();self.temp.cleanup()
    def run_provider(self,provider,brief='bounded facts'):
        out=consult(provider,'explicit-test-model',brief,self.base,self.base/'evidence')
        return json.loads((out/'stdout.txt').read_text())
    def test_claude_stdin_and_tools_disabled(self):
        r=self.run_provider('claude');self.assertEqual(r['stdin'],'bounded facts')
        self.assertEqual(r['argv'][r['argv'].index('--tools')+1],'')
    def test_codex_stdin_and_read_only(self):
        r=self.run_provider('codex');self.assertEqual(r['stdin'],'bounded facts')
        self.assertEqual(r['argv'][r['argv'].index('--sandbox')+1],'read-only')
    def test_agy_short_brief_is_single_literal_argument(self):
        brief='facts $(touch HACKED); `touch HACKED`\nwith quote "'
        r=self.run_provider('agy',brief)
        self.assertIn('--print='+brief,r['argv']);self.assertEqual(r['stdin'],'')
        self.assertFalse((self.base/'HACKED').exists())
    def test_nonzero_is_explicit_error(self):
        (self.bin/'codex').write_text('#!/usr/bin/env python3\nraise SystemExit(7)\n')
        with self.assertRaisesRegex(RuntimeError,'exit 7'): self.run_provider('codex')
    def test_missing_cli_is_not_substituted(self):
        (self.bin/'codex').unlink()
        with patch.dict(os.environ,{'PATH':str(self.bin)}):
            with self.assertRaises(FileNotFoundError): self.run_provider('codex')
    def test_invalid_brief_rejected_before_call(self):
        for brief in ['', 'x'*12001]:
            with self.assertRaises(ValueError): self.run_provider('codex',brief)
    def test_configured_timeout_and_claude_budget(self):
        out=consult('claude','explicit-test-model','facts',self.base,self.base/'evidence',timeout_seconds=30,claude_budget_usd=0.25)
        r=json.loads((out/'stdout.txt').read_text())
        self.assertEqual(r['argv'][r['argv'].index('--max-budget-usd')+1],'0.25')
    def test_configured_agy_print_timeout(self):
        out=consult('agy','explicit-test-model','facts',self.base,self.base/'evidence',timeout_seconds=30)
        r=json.loads((out/'stdout.txt').read_text())
        self.assertIn('--print-timeout=30s',r['argv'])
    def test_agy_gemini_calls_get_thirty_minutes(self):
        for model in ('gemini-4-neon-high', 'gemini-4-neon-xhigh'):
            with self.subTest(model=model):
                out=consult('agy',model,'facts',self.base,self.base/model)
                r=json.loads((out/'stdout.txt').read_text())
                self.assertIn('--print-timeout=1800s',r['argv'])
    def test_invalid_limits_fail_before_call(self):
        for kwargs in [{'timeout_seconds':0},{'timeout_seconds':float('inf')},{'claude_budget_usd':-1},{'claude_budget_usd':float('nan')}]:
            with self.assertRaises(ValueError): consult('claude','test','facts',self.base,self.base/'evidence',**kwargs)
    def test_timeout_kills_group_and_reraises(self):
        import subprocess
        process=unittest.mock.Mock()
        process.pid=987654
        process.communicate.side_effect=subprocess.TimeoutExpired('fake-cli',120)
        with patch.object(namespace['subprocess'],'Popen',return_value=process), patch.object(namespace['os'],'killpg') as kill:
            with self.assertRaises(subprocess.TimeoutExpired): self.run_provider('codex')
            kill.assert_called_once_with(987654,namespace['signal'].SIGKILL)
            process.wait.assert_called_once()

if __name__=='__main__': unittest.main(verbosity=2)
