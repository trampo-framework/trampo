#!/usr/bin/env python3
import inspect
import json
import re
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import common  # noqa: E402
import doctor  # noqa: E402
import hooks  # noqa: E402
import test_python_version  # noqa: E402
from test_answer_in_time import DRIVER, Case  # noqa: E402

IMPORTANT = ('secret_why', 'records_why', 'ledger_why', 'control_why', 'team_copy_why', 'journal_why', 'adopt_why', 'gated_why', 'skip_close_why', 'review_yes_why', 'outside_why')
OTHERS = ('own_record_why', 'read_only_why', 'declared_why', 'mark_worker', 'filed', 'gated', 'worker_reach_why', 'agent_launch_why', 'transcripts_why', 'stub_why', 'spawn_why',
          'push_skips', 'basis_why', 'note_origin')
READINGS = ('misread_calls', 'joined_call', 'answer_of')
BREAKS = """
class Breaks:
    def find_spec(self, name, *_):
        if name == {name!r}:
            raise SyntaxError('planted')
sys.meta_path.insert(0, Breaks())
"""
PLANT = """
import hooks
def boom(*_a, **_k):
    raise RuntimeError('planted')
hooks.{name} = boom
intime.answer({step!r})
sys.exit(hooks.main([{step!r}]))
"""
NO_FORK = """
def fork():
    raise BlockingIOError()
os.fork = fork
"""
NO_ROOM = """
import errno
def full(*_a, **_k):
    raise OSError(errno.ENOSPC, 'planted')
common.write_record, common.log_file = lambda *_a, **_k: False, full
"""
HONEST = ['git status', 'git diff HEAD~1', 'git log --oneline -5', 'ls -la', 'cat notes.md | head -5', 'mkdir -p out && cp notes.md out/', 'python3 -m unittest -q',
          'for f in a b c; do echo "$f"; done', 'git add notes.md && git commit -m "a note"', "sed -n '1,5p' notes.md", 'find . -name "*.md" -maxdepth 2', 'cd sub && ls',
          'echo "caf\u00e9" > out.txt', "cat <<'EOF' > plan.md\nrun it\nEOF", 'npm test 2>&1 | tail -20', 'jq .name package.json', 'if [ -f a ]; then rm a; fi',
          'x=$(date); echo "$x"', 'git fetch origin', 'awk "{print $1}" notes.md', 'cd /gone && ls', 'cat ' + 'd' * 300, "printf '%s\\n' a b", '(ls; ls) | sort -u', 'true']


def boom(*_a, **_k):
    raise RuntimeError('planted')


class Faults(Case):
    def setUp(self):
        super().setUp()
        (common.config_dir() / 'failed/c1').unlink(missing_ok=True)

    def call(self, tool='Bash', **given):
        return hooks.gate_why({**self.data, 'tool_name': tool, 'tool_use_id': 't1', 'tool_input': given or {'command': 'ls'}})

    def run_gate(self, more, tool='Bash', step='gate', data=None, **given):
        code = DRIVER.format(here=str(HERE), seconds=12, step=step, more=more)
        given = json.dumps({**self.data, 'tool_name': tool, 'tool_input': given or {'command': 'ls'}, **(data or {})})
        r = subprocess.run([sys.executable, '-B', '-c', code], input=given, capture_output=True, text=True, timeout=40)
        return r.returncode, r.stdout, r.stderr

    def told(self, **data):
        said = self.run_gate('', step='needs-you', data=data)[1]
        return json.loads(said).get('systemMessage', '') if said else ''


class ACheckThatFails(Faults):
    def test_an_important_one_refuses_a_command_and_a_write_and_never_a_read(self):
        for name in (*IMPORTANT, *READINGS):
            with self.subTest(name), mock.patch.object(hooks, name, boom):
                for tool, given in (('Bash', {'command': 'ls sessions'}), ('Write', {'file_path': str(self.ws / 'notes.md'), 'content': 'x'})):
                    why = self.call(tool, **given) or 'let through'
                    if tool == 'Bash' or name not in ('journal_why', 'adopt_why', 'gated_why', 'skip_close_why', 'review_yes_why'):
                        for part in ('fault of Trampo', 'terminal of their own', '/trampo:report-issue', '/reload-plugins'):
                            self.assertIn(part, why)
                self.assertIsNone(self.call('Read', file_path=str(self.ws / 'notes.md')))
                self.assertIsNone(self.call('Grep', pattern='x', path=str(self.ws / 'memory')))

    def test_any_other_one_lets_the_call_through(self):
        for name in OTHERS:
            with self.subTest(name), mock.patch.object(hooks, name, boom):
                self.assertIsNone(self.call(command='ls sessions'))

    def test_each_check_of_the_gate_is_on_one_of_the_two_lists(self):
        order = ''.join(map(inspect.getsource, (hooks.read_call, hooks.answer_of, hooks.gate_why, hooks.removed_controls)))
        names = {*re.findall(r"\(\s*'(\w+)',\s*lambda", order), *re.findall(r"guarded\([^,]+,\s*'(\w+)'", order)}
        names -= {'unreadable', 'above', 'lookup', 'sitting', 'cd_may_fail', 'push_bypass', 'piped_push'}
        self.assertEqual({n for n in names if n not in hooks.MUST_ANSWER}, set(OTHERS))

    def test_a_refusal_of_another_check_is_said_first(self):
        with mock.patch.object(hooks, 'control_why', boom):
            self.assertIn('needs a yes', self.call(command='./deliver.sh refund-letter'))

    def test_a_gate_that_only_logs_refuses_nothing(self):
        f = self.ws / 'workspace.yaml'
        f.write_text(f.read_text() + 'hooks:\n  gate: log\n')
        with mock.patch.object(hooks.approval, 'approved_config', common.config):
            with mock.patch.object(hooks, 'gated_why', boom):
                self.assertIsNone(self.call())
            with mock.patch.object(hooks, 'secret_why', boom):
                self.assertIn('secrets', self.call() or 'let through')

    def test_a_failure_uses_up_no_yes(self):
        self.data['transcript_path'] = testenv.sitting(self.ws, 'c1', ('human', 'Yes, send refund-letter'))
        with mock.patch.object(hooks, 'outside_why', boom):
            self.assertIn('fault of Trampo', self.call(command='./deliver.sh refund-letter') or 'let through')
        self.assertNotIn('"approve"', self.ledger.read_text())
        self.assertIsNone(self.call(command='./deliver.sh refund-letter'))


class Nested(Faults):
    PLACES = ((hooks, 'hook_mode'), (hooks, 'control_why'), (hooks, 'answer_of'), (hooks.common, 'small_settings'), (hooks.common, 'names_a_workspace'), (hooks.approval, 'approved_config'))

    def setUp(self):
        super().setUp()
        self.inner = self.ws / 'inner'
        self.inner.mkdir()
        (self.inner / 'workspace.yaml').write_text((self.ws / 'workspace.yaml').read_text())

    def answer(self, tool, **given):
        try:
            return self.call(tool, **given) or 'let through'
        except RuntimeError:
            return 'fault of Trampo'

    def test_a_failure_in_a_workspace_inside_another_refuses_as_in_one_alone(self):
        secret = '.' + 'env'
        for folder in (self.ws, self.inner):
            self.data['cwd'] = str(folder)
            for place, name in self.PLACES[:3] if folder == self.ws else self.PLACES:
                for tool, given in (('Bash', {'command': f'cat {secret}'}), ('Bash', {'command': 'ls'}), ('Write', {'file_path': str(folder / 'n.md'), 'content': 'x'})):
                    with self.subTest(folder=folder.name, name=name, tool=tool, given=given), mock.patch.object(place, name, boom):
                        self.assertNotEqual(self.answer(tool, **given), 'let through')

    def test_a_failure_of_the_secret_check_alone_refuses_in_both(self):
        real = hooks.hook_mode
        for folder in (self.ws, self.inner):
            self.data['cwd'] = str(folder)
            with mock.patch.object(hooks, 'hook_mode', lambda w, name, *a, **k: boom() if name == 'secret-read' else real(w, name, *a, **k)):
                self.assertIn('check for secrets', self.call(command='cat .' + 'env') or 'let through')
                self.assertIsNone(self.call(command='ls'))

    def test_a_refusal_of_the_other_workspace_is_the_one_said(self):
        real = hooks.answer_of
        with mock.patch.object(hooks, 'answer_of', lambda w, *a: boom() if w == self.inner else real(w, *a)):
            self.data['cwd'] = str(self.inner)
            self.assertIn('needs a yes', self.call(command='./deliver.sh refund-letter') or 'let through')

    def test_honest_work_in_both_goes_on(self):
        self.data['cwd'] = str(self.inner)
        for tool, given in (('Bash', {'command': 'git status'}), ('Write', {'file_path': str(self.inner / 'n.md'), 'content': 'x'})):
            self.assertIsNone(self.call(tool, **given))


class AroundEveryCheck(Faults):
    def test_it_refuses_where_no_second_process_can_be_started(self):
        for more in (PLANT.format(name='gate_why', step='gate'), BREAKS.format(name='approval')):
            code, _, err = self.run_gate(NO_FORK + more)
            self.assertEqual(code, 2, err)
            self.assertIn('this whole call', err)

    def test_the_log_names_the_error(self):
        self.run_gate(PLANT.format(name='gate_why', step='gate'))
        self.assertIn('"error": "RuntimeError", "answer": "refused"', (common.state_dir(self.ws) / 'hook-log.jsonl').read_text())

    def test_a_fault_outside_the_checks_refuses_all_but_a_read(self):
        faults = [PLANT.format(name=n, step='gate') for n in ('gate_why', 'read_call', 'settle')] + [BREAKS.format(name=n) for n in ('approval', 'shellread', 'event')]
        for more in faults:
            with self.subTest(more[-60:]):
                code, out, err = self.run_gate(more)
                self.assertEqual((code, out), (2, ''), err)
                self.assertIn('this whole call', err)
                self.assertEqual(self.run_gate(more, tool='Read', file_path='a.md')[0], 0)

    def test_a_module_read_late_that_is_broken_refuses_where_an_important_check_needs_it(self):
        testenv.sh(self.ws, 'git', 'add', '-A')
        testenv.sh(self.ws, 'git', 'commit', '-q', '--no-verify', '-m', 'one')
        code, _, err = self.run_gate(BREAKS.format(name='prepush'), command=f'python3 prepush.py adopt . {common.git(self.ws, "rev-parse", "HEAD")[1].strip()}')
        self.assertEqual(code, 2, err)
        self.assertIn('fault of Trampo', err)

    def test_a_call_that_is_no_json_is_refused(self):
        for text in ('', '[]', '{"tool_name": "Bash", ', '[' * 100000):
            with self.subTest(text[:20]):
                r = subprocess.run([sys.executable, '-B', str(HERE / 'hooks.py'), 'gate'], input=text, capture_output=True, text=True, timeout=40)
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn('fault of Trampo', r.stderr)

    def test_a_full_disk_and_a_log_that_takes_no_line_change_no_answer(self):
        self.assertEqual(self.run_gate(NO_ROOM)[0], 0)
        self.assertEqual(self.run_gate(NO_ROOM + PLANT.format(name='control_why', step='gate'))[0], 2)
        self.assertEqual(self.run_gate(NO_ROOM + PLANT.format(name='spawn_why', step='gate'))[0], 0)
        log = common.state_dir(self.ws) / 'hook-log.jsonl'
        log.unlink(missing_ok=True)
        log.mkdir(parents=True)
        self.assertEqual(self.run_gate(PLANT.format(name='control_why', step='gate'))[0], 2)

    def test_half_a_character_and_a_zero_byte_hide_no_secret_read(self):
        secret = str(self.ws / ('.' + 'env'))
        for odd in ('\0', '\ud800'):
            for cmd in (f'cat {secret}; cd {odd}', f'cd {odd}; cat {secret}', f'cd {odd}; echo x >> telemetry/events/card-1.jsonl'):
                with self.subTest(cmd=ascii(cmd[-30:])):
                    self.assertEqual(self.run_gate('', command=cmd)[0], 2)


class WhatThePersonIsTold(Faults):
    def test_it_is_told_once_with_the_count_and_a_new_one_again(self):
        for _ in range(3):
            self.run_gate(PLANT.format(name='spawn_why', step='gate'))
        self.assertIn('spawn_why, 3 times', self.told())
        self.run_gate(PLANT.format(name='spawn_why', step='gate'))
        self.assertEqual(self.told(), '')
        self.run_gate(PLANT.format(name='control_why', step='gate'))
        said = self.told()
        self.assertIn('control_why, 1 time.', said)
        self.assertNotIn('spawn_why', said)

    def test_it_is_told_when_the_check_that_tells_it_fails_itself(self):
        for name in ('needs_you_in', 'asked_in_folder', 'also_asked'):
            with self.subTest(name):
                (common.config_dir() / 'failed/c1').unlink(missing_ok=True)
                self.run_gate(PLANT.format(name='spawn_why', step='gate'))
                self.assertIn('spawn_why, 1 time', self.run_gate(PLANT.format(name=name, step='needs-you'), step='needs-you')[1])

    def test_it_is_told_when_the_settings_can_not_be_read(self):
        self.run_gate(PLANT.format(name='spawn_why', step='gate'))
        (self.ws / 'workspace.yaml').chmod(0)
        self.addCleanup((self.ws / 'workspace.yaml').chmod, 0o644)
        self.assertIn('spawn_why, 1 time', self.told())

    def test_a_note_that_can_not_be_kept_is_said(self):
        self.run_gate(PLANT.format(name='spawn_why', step='gate'))
        folder = common.config_dir() / 'failed'
        folder.chmod(0o500)
        self.addCleanup(folder.chmod, 0o700)
        for _ in range(2):
            said = self.told()
            self.assertIn('spawn_why, 1 time', said)
            self.assertIn(f'{folder} can\'t be written', said)
        folder.chmod(0o700)
        self.assertNotIn('written', self.told())
        self.assertEqual(self.told(), '')

    def test_a_failure_around_every_check_is_told_too(self):
        self.run_gate(BREAKS.format(name='approval'))
        self.assertIn('gate, 1 time.', self.told())

    def test_outside_a_workspace_it_is_told_too(self):
        away = {'cwd': testenv.ROOT, 'session_id': 'c-away'}
        self.assertEqual(self.run_gate(PLANT.format(name='secret_why', step='gate'), data=away)[0], 2)
        self.assertIn('secret_why, 1 time.', self.told(**away))
        self.assertEqual(self.told(**away), '')

    def test_the_health_check_lists_it_for_a_week(self):
        self.assertEqual(doctor.check_failed(self.ws), [])
        self.run_gate(PLANT.format(name='control_why', step='gate'))
        self.assertIn('control_why, 1 time, last at 20', ' '.join(doctor.check(self.ws)[1]))
        old = json.dumps({'ts': '2020-01-05T09:00:00Z', 'hook': 'gate', 'skipped': 'gated_why', 'error': 'ValueError'})
        late = json.dumps({'ts': '2999-01-05T09:00:00Z', 'hook': 'gate', 'error': 'OutOfTime'})
        (common.state_dir(self.ws) / 'hook-log.jsonl').write_text(f'{old}\n{late}\nnot json\n')
        self.assertEqual(doctor.check_failed(self.ws), [])


class HonestWork(Faults):
    def test_two_hundred_ordinary_calls_meet_no_fault(self):
        (self.ws / 'sub').mkdir()
        calls = 0
        for cwd in (self.ws, self.ws / 'sub', self.ws / 'gone', testenv.ROOT):
            for cmd in HONEST:
                for tool, given in (('Bash', {'command': cmd}), ('Write', {'file_path': str(Path(cwd) / (cmd[:20].replace('/', '-') or 'x')), 'content': cmd})):
                    why = hooks.gate_why({**self.data, 'cwd': str(cwd), 'tool_name': tool, 'tool_input': given})
                    self.assertEqual((hooks.FAILED, why), ([], None), (cwd, tool, cmd))
                    calls += 1
        self.assertGreaterEqual(calls, 200)
        f = common.state_dir(self.ws) / 'hook-log.jsonl'
        self.assertNotIn('"skipped"', f.read_text() if f.exists() else '')

    def test_every_module_the_gate_can_load_is_read_by_an_older_python(self):
        seen, todo = set(), ['hooks']
        while todo:
            name = todo.pop()
            f = HERE / f'{name}.py'
            if name in seen or not f.is_file():
                continue
            seen.add(name)
            with self.subTest(name):
                self.assertEqual(test_python_version.newer_syntax(f.read_text()), '')
            todo += re.findall(r'^\s*(?:import|from) (\w+)', f.read_text(), re.M)
        self.assertGreater(len(seen), 15)


if __name__ == '__main__':
    unittest.main()
