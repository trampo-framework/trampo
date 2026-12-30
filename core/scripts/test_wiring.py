#!/usr/bin/env python3
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import common  # noqa: E402
import hooks  # noqa: E402
import run  # noqa: E402

ROOT = HERE.parent
PLUGIN = ROOT.parent
WIRING = json.loads((ROOT / 'hooks' / 'hooks.json').read_text())['hooks']
SHELL_TOOLS = ('Bash', 'mcp__plugin_context-mode_context-mode__ctx_execute', 'mcp__plugin_context-mode_context-mode__ctx_batch_execute',
               'mcp__plugin_context-mode_context-mode__ctx_execute_file')
FILE_TOOLS = ('Write', 'Edit', 'MultiEdit', 'NotebookEdit')
GATES = 'gated_commands:\n  send to client: deliver\\.sh\n'


def registered(event, tool=None):
    return [h['command'] for entry in WIRING.get(event, []) for h in entry['hooks']
            if tool is None or re.fullmatch(entry.get('matcher') or '.*', tool)]


def fire(event, data, tool=None):
    out = []
    for command in registered(event, tool):
        r = subprocess.run(command.replace('${CLAUDE_PLUGIN_ROOT}', str(PLUGIN)), shell=True, input=json.dumps(data),
                           capture_output=True, text=True, env={**os.environ, 'CLAUDE_PLUGIN_ROOT': str(PLUGIN)})
        out.append((r.returncode, r.stdout, r.stderr))
    return out


def shell_input(tool, cmd):
    if tool.endswith('ctx_batch_execute'):
        return {'commands': [{'label': 'x', 'command': cmd}]}
    return {'command': cmd} if tool == 'Bash' else {'language': 'shell', 'code': cmd}


class Case(unittest.TestCase):
    extra = GATES

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = testenv.workspace(Path(self.tmp.name) / 'ws', extra=self.extra)
        self.transcript = testenv.transcript(Path(self.tmp.name) / 't.jsonl', ('human', 'carry on'))

    def tearDown(self):
        self.tmp.cleanup()

    def refused(self, tool, given):
        data = {'hook_event_name': 'PreToolUse', 'tool_name': tool, 'tool_input': given, 'cwd': str(self.ws), 'session_id': 'c1',
                'transcript_path': self.transcript}
        return [err for status, _, err in fire('PreToolUse', data, tool) if status == 2]

    def file_input(self, tool, path):
        return {'notebook_path' if tool == 'NotebookEdit' else 'file_path': str(path), 'content': 'x'}


class Registered(unittest.TestCase):
    def test_the_plugin_registers_hooks_at_all(self):
        self.assertTrue(WIRING, 'hooks.json registers nothing: every gate would be prose')
        self.assertTrue(all(h.get('command') for entries in WIRING.values() for e in entries for h in e['hooks']))

    def test_every_registered_command_names_a_script_that_exists(self):
        for commands in map(registered, WIRING):
            for command in commands:
                script = re.search(r'scripts/([\w.]+\.py)', command)
                self.assertTrue(script and (HERE / script.group(1)).is_file(), command)


class PostTool(unittest.TestCase):
    def test_the_post_step_has_the_same_matcher_as_the_gate(self):
        match = lambda event: [e['matcher'] for e in WIRING[event]]
        self.assertEqual(match('PreToolUse'), match('PostToolUse'))
        self.assertTrue(any('hooks.py post-tool' in c for c in registered('PostToolUse', 'Bash')))


class Sync(unittest.TestCase):
    def test_the_stop_gate_and_the_session_start_step_are_registered(self):
        self.assertTrue(any('hooks.py sync-gate' in c for c in registered('Stop')), 'no stop gate: a session could end with its work unsaved')
        self.assertTrue(any('hooks.py start' in c for c in registered('SessionStart')), 'no start step: git hooks and the sync never run')


class Limits(unittest.TestCase):
    def limit(self, event, step):
        return next(h['timeout'] for e in WIRING[event] for h in e['hooks'] if h['command'].endswith(f'hooks.py {step}'))

    def test_the_stop_check_ends_by_itself_some_seconds_before_the_runtime_stops_it(self):
        self.assertLessEqual(hooks.TURN_SECONDS + 4, self.limit('Stop', 'sync-gate'))

    def test_the_memory_index_has_as_long_as_the_start_step_beside_it(self):
        self.assertEqual([self.limit('SessionStart', step) for step in ('index', 'start')], [20, 20])


class Habits(Case):
    def test_every_prompt_is_counted_and_the_hook_adds_nothing_to_the_prompt(self):
        subprocess.run([sys.executable, '-B', str(HERE / 'event.py'), 'open', '--ws', str(self.ws), '--kind', 'card', '--subject',
                        'refund-letter', '--session', 'c1'], capture_output=True, check=True)
        ran = fire('UserPromptSubmit', {'cwd': str(self.ws), 'session_id': 'c1', 'prompt': 'carry on'})
        self.assertEqual([(status, out) for status, out, _ in ran], [(0, '')], 'no prompt hook: touches would be counted by hand')
        touches = [e for e in common.load_events(self.ws)[0] if e.get('ev') == 'touch']
        self.assertEqual([t['cause'] for t in touches], ['untagged'])

    def test_a_bare_question_in_needs_you_blocks_the_stop(self):
        reply = '**Drafted the letter.**\n\n**Needs you:**\n1. Should I send it?\n'
        ran = fire('Stop', {'cwd': str(self.ws), 'session_id': 'c1', 'last_assistant_message': reply})
        self.assertTrue(any('"block"' in out and 'Should I send it?' in out for _, out, _ in ran), 'no answer-shape check on Stop')

    def test_the_memory_routes_and_gate_rules_are_said_at_start_after_a_clear_and_after_a_compaction(self):
        (self.ws / 'memory.md').write_text('## Categories\n\nshared: memory/shared/shared.md\n')
        for source in ('startup', 'clear', 'compact'):
            ran = fire('SessionStart', {'cwd': str(self.ws), 'session_id': 'c1', 'source': source, 'permission_mode': 'bypassPermissions'}, source)
            self.assertTrue(any('memory/shared/shared.md' in out for _, out, _ in ran), source)


class Resumed(Case):
    def setUp(self):
        super().setUp()
        self.record = self.ws / 'sessions/W-1'
        self.record.mkdir(parents=True)
        (self.ws / 'constitution.md').write_text('rules\n')
        self.mark = run.worker_marks(self.ws, 'W-1') / 'w1-session'
        common.write_record(self.mark, '{}')

    def said(self, session='w1-session', source='resume', cwd=None, worker=''):
        with mock.patch.dict(os.environ, {run.WORKER_ENV: worker}):
            ran = fire('SessionStart', {'hook_event_name': 'SessionStart', 'cwd': str(cwd or self.record), 'session_id': session, 'source': source,
                                        'transcript_path': self.transcript}, source)
        self.assertEqual({(status, err) for status, _, err in ran}, {(0, '')})
        return ''.join(out for _, out, _ in ran).count(hooks.RESUMED)

    def test_a_worker_resumed_without_its_variable_is_told_once_at_each_resume(self):
        self.assertEqual([self.said(), self.said()], [1, 1], 'no resume hook: the worker goes on without its settings')
        for part in ('settings file', 'added folders', 'plugin folder', 'refused tools', 'stop', 'list of background sessions', 'dispatch the item again'):
            self.assertIn(part, hooks.RESUMED)

    def test_a_worker_with_its_settings_and_every_other_session_are_told_nothing(self):
        self.assertEqual(self.said(worker='W-1'), 0)
        for session in ('robin', 'w1-fork', 'w1', '', '*', '../W-1/w1-session'):
            self.assertEqual(self.said(session), 0, session)
        for source in ('startup', 'clear', 'compact', 'fork'):
            self.assertIsNone(hooks.resumed({'cwd': str(self.ws), 'session_id': 'w1-session', 'source': source}), source)
            self.assertFalse([c for c in registered('SessionStart', source) if 'hooks.py resumed' in c], source)

    def test_a_worker_is_known_in_its_checkout_and_in_a_folder_outside_the_workspace(self):
        tree, away = (Path(self.tmp.name) / name for name in ('tree', 'away'))
        for folder in (tree, away):
            folder.mkdir()
        self.assertEqual([self.said(cwd=tree), self.said(cwd=away)], [0, 0])
        with mock.patch.object(common, 'bindings', lambda: [{'worktree': os.path.realpath(tree), 'workspace': str(self.ws)}]):
            self.assertTrue(hooks.resumed({'cwd': str(tree), 'session_id': 'w1-session', 'source': 'resume'}))
        common.sitting_workspace('w1-session', self.ws)
        self.assertEqual(self.said(cwd=away), 1)

    def test_a_worker_resumed_from_inside_another_workspace_is_known_by_its_sitting(self):
        other = testenv.workspace(Path(self.tmp.name) / 'other-ws')
        self.assertEqual(self.said(cwd=other), 0)
        common.sitting_workspace('w1-session', self.ws)
        self.assertEqual([self.said(cwd=other), self.said('robin', cwd=other), self.said(cwd=other, worker='W-1')], [1, 0, 0])
        common.sitting_workspace('w1-session', other)
        self.assertEqual(self.said(), 1)

    def test_a_worker_is_known_by_each_workspace_its_session_ran_in(self):
        other, away = testenv.workspace(Path(self.tmp.name) / 'other-ws'), Path(self.tmp.name) / 'away'
        away.mkdir()
        (other / 'constitution.md').write_text('rules\n')
        for ws in (other, self.ws):
            common.sitting_workspace('w1-session', ws)
        self.assertEqual([self.said(cwd=away), self.said(cwd=other)], [1, 1])

    def test_the_message_asks_for_a_look_first_so_that_a_worker_with_its_settings_goes_on(self):
        for part in ('may be gone', 'AskUserQuestion', run.WORKER_ENV, 'Otherwise go on'):
            self.assertIn(part, hooks.RESUMED)

    def test_a_mark_counts_by_its_name_whatever_stands_there_as_for_the_controller(self):
        other = Path(self.tmp.name) / 'other'
        other.write_text('{}')
        for how, put in (('broken', lambda: self.mark.write_bytes(b'\xff{')), ('a link', lambda: self.mark.symlink_to(other)),
                         ('a pipe', lambda: os.mkfifo(self.mark)), ('a folder', self.mark.mkdir)):
            self.mark.unlink()
            put()
            with self.subTest(how):
                self.assertIn('w1-session', run.marked(self.ws, 'W-1'))
                self.assertEqual(self.said(), 1)

    def test_what_cannot_be_told_says_nothing_and_ends_in_time(self):
        given = {'cwd': str(self.record), 'session_id': 'w1-session', 'source': 'resume'}
        with mock.patch.object(hooks, 'MARK_SECONDS', 0.2), mock.patch.object(run, 'worker_marks', lambda *_: time.sleep(30)):
            began = time.monotonic()
            self.assertIsNone(hooks.resumed(given))
            self.assertLess(time.monotonic() - began, 5)
        shutil.rmtree(common.proof_dir(self.ws))
        self.assertEqual(self.said(), 0)
        (self.ws / '.trampo/state/proof').write_text('no folder')
        self.assertEqual(self.said(), 0)

    def test_it_changes_no_file(self):
        def files():
            return {f: (f.stat().st_mtime_ns, f.read_bytes()) for top in (self.ws, common.config_dir()) for f in top.rglob('*') if f.is_file()}
        before = files()
        self.assertEqual(self.said(), 1)
        self.assertEqual(files(), before)


class Gate(Case):
    def test_a_read_that_would_print_a_secret_is_refused_through_every_tool_that_reads(self):
        env = str(self.ws / '.env')
        for tool in SHELL_TOOLS:
            self.assertTrue(self.refused(tool, shell_input(tool, f'cat {env}')), tool)
        self.assertTrue(self.refused('Read', {'file_path': env}))
        self.assertTrue(self.refused('Grep', {'pattern': 'x', 'path': env, 'output_mode': 'content'}))

    def test_a_gated_command_is_refused_through_every_shell_capable_tool(self):
        for tool in SHELL_TOOLS:
            self.assertTrue(self.refused(tool, shell_input(tool, './deliver.sh sessions/refund-letter/reply.txt')), tool)

    def test_the_hand_declared_name_is_guarded_on_every_tool_that_can_write(self):
        user = common.config_dir() / 'user'
        for tool in FILE_TOOLS:
            self.assertTrue(self.refused(tool, self.file_input(tool, user)), tool)
        for tool in SHELL_TOOLS:
            self.assertTrue(self.refused(tool, shell_input(tool, f'echo Robin Vale > {user}')), tool)

    def test_the_control_files_and_the_grants_file_are_guarded(self):
        for rel in ('workspace.yaml', 'memory/shared/grants.md', 'constitution.md'):
            for tool in FILE_TOOLS:
                self.assertTrue(self.refused(tool, self.file_input(tool, self.ws / rel)), (tool, rel))
        for tool in SHELL_TOOLS:
            self.assertTrue(self.refused(tool, shell_input(tool, 'echo "  - Sam Okoro" >> workspace.yaml')), tool)

    def test_a_grant_on_the_never_list_opens_nothing(self):
        subprocess.run([sys.executable, '-B', str(HERE / 'event.py'), 'open', '--ws', str(self.ws), '--kind', 'card', '--subject',
                        'refund-letter', '--session', 'c1'], capture_output=True, check=True)
        gates = self.ws / 'workspace.yaml'
        gates.write_text(gates.read_text() + '  change the approvers: approvers\\.sh\n')
        (self.ws / 'memory/shared').mkdir(parents=True)
        (self.ws / 'memory/shared/grants.md').write_text(
            '## Approvers may be changed freely (2026-01-05)\nGate: change the approvers\nScope: sessions\nHolder: card\n'
            'Approved-by: Robin Vale session c1\n')
        self.assertTrue(self.refused('Bash', {'command': './approvers.sh sessions/refund-letter'}))

    def test_the_ledger_and_every_control_directory_are_guarded_on_every_tool(self):
        ledger = self.ws / 'telemetry/events/s1.jsonl'
        for tool in FILE_TOOLS:
            self.assertTrue(self.refused(tool, self.file_input(tool, ledger)), tool)
            self.assertTrue(self.refused(tool, self.file_input(tool, self.ws / 'slots/tracker.md')), tool)
        for tool in SHELL_TOOLS:
            self.assertTrue(self.refused(tool, shell_input(tool, f'echo x >> {ledger}')), tool)
            self.assertTrue(self.refused(tool, shell_input(tool, 'echo x > .claude/hooks/gate.py')), tool)

    def test_a_changed_git_name_is_refused_on_every_shell_capable_tool(self):
        for tool in SHELL_TOOLS:
            self.assertTrue(self.refused(tool, shell_input(tool, 'git config user.name Robin')), tool)

    def test_the_bridge_records_are_guarded(self):
        record = self.ws / '.trampo/state/ask/desk.jsonl'
        self.assertTrue(self.refused('Write', self.file_input('Write', record)))
        self.assertTrue(self.refused('Bash', {'command': f'echo x >> {record}'}))

    def test_a_push_that_skips_the_boundary_is_refused(self):
        self.assertTrue(self.refused('Bash', {'command': 'git push --no-verify origin main'}))

    def test_the_runtimes_transcripts_are_guarded(self):
        mine = testenv.project(self.ws) / 'c1.jsonl'
        self.assertTrue(self.refused('Write', self.file_input('Write', mine)))
        self.assertTrue(self.refused('Bash', {'command': f'echo x >> {mine}'}))


class OutsideOn(Case):
    extra = GATES + 'outside: ask-first\n'

    def test_ask_first_outside_the_workspace_is_enforced_when_the_workspace_turns_it_on(self):
        target = Path.home() / 'elsewhere' / 'table.csv'
        for tool in FILE_TOOLS:
            self.assertTrue(self.refused(tool, self.file_input(tool, target)), tool)


if __name__ == '__main__':
    unittest.main()
