#!/usr/bin/env python3
"""upgrade.py lists what a workspace changes to reach the running version, reads only, and every release brings its file."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import approval  # noqa: E402
import common  # noqa: E402
import doctor  # noqa: E402
import outward  # noqa: E402
import upgrade  # noqa: E402

ROOT = HERE.parent.parent
SEEDS = ROOT / 'core' / 'seeds'
OLD_RULE = 'If a hook refuses a command, never reword the command to get it through: do what the\nrefusal says.\n'
FIELDS = {'text': {'kind', 'file', 'from', 'old', 'new', 'say'}, 'copy': {'kind', 'file', 'from', 'new', 'say'}, 'person': {'kind', 'when', 'say'}}


def everything(top):
    return {p.relative_to(top).as_posix(): (p.lstat().st_mtime_ns, p.read_bytes() if p.is_file() else None) for p in sorted(top.rglob('*'))}


class Files(unittest.TestCase):
    def test_the_version_of_this_plugin_has_a_file(self):
        version = json.loads((ROOT / '.claude-plugin/plugin.json').read_text())['version']
        self.assertTrue((ROOT / 'core/upgrades' / f'{version}.json').is_file(),
                        f'core/upgrades/{version}.json is missing: write its steps, or [] when a workspace has nothing to do')

    def test_every_file_is_named_after_a_release_in_the_changelog(self):
        text = (ROOT / 'CHANGELOG.md').read_text()
        for f in (ROOT / 'core/upgrades').iterdir():
            self.assertRegex(f.name, r'^\d+\.\d+\.\d+\.json$')
            self.assertIn(f'\n## [{f.stem}]', text)

    def test_every_step_is_of_a_known_kind_with_its_fields(self):
        for version, steps in upgrade.releases():
            self.assertIsInstance(steps, list)
            for step in steps:
                with self.subTest(version=version, step=step):
                    self.assertIn(step['kind'], FIELDS)
                    self.assertEqual(set(step) - ({'file'} if step['kind'] == 'person' else set()), FIELDS[step['kind']])
                    self.assertEqual(upgrade.shown(step['say'], upgrade.SAY_CHARS), step['say'])
                    if step['kind'] == 'person':
                        self.assertIn(step['when'], upgrade.CONDITIONS)
                    else:
                        self.assertTrue(step['new'] and all(isinstance(w, str) and w.strip() for w in step['new']))

    def test_the_releases_come_in_the_order_of_their_numbers(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ('0.10.0', '0.9.0', '0.9.10', '0.9.2'):
                (Path(tmp) / f'{name}.json').write_text('[]')
            with mock.patch.object(upgrade, 'UPGRADES', Path(tmp)):
                self.assertEqual([upgrade.dotted(v) for v, _ in upgrade.releases()], ['0.9.0', '0.9.2', '0.9.10', '0.10.0'])

    def test_the_new_words_are_in_the_newest_seed_and_the_old_ones_are_gone_from_it(self):
        checked = 0
        for version, steps in upgrade.releases():
            for step in (s for s in steps if s['kind'] != 'person'):
                newest = upgrade.flat((ROOT / step['from']).read_text())
                for words in step['new']:
                    self.assertIn(upgrade.flat(words), newest, f"{upgrade.dotted(version)}: {step['from']} no longer says this, so a later release "
                                                               'replaced the step: change or remove it here')
                    checked += 1
                self.assertNotIn(upgrade.flat(step.get('old', '\0')), newest)
        self.assertGreater(checked, 20)


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ws = testenv.workspace(Path(self.tmp.name) / 'ws')
        self.pin('0.13.1')

    def pin(self, version):
        self.put('workspace.yaml', f'storage: git\ncore_version: {version}\napprovers:\n  - Robin Vale\n')

    def put(self, rel, text):
        f = self.ws / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)

    def put_run(self, phases, name='tide', extra=''):
        self.put(f'sessions/{name}/run-ledger.md', '| item | title | needs | worker | branch | review | next |\n| --- | --- | --- | --- | --- | --- | --- |\n'
                 + ''.join(f'| {i} | t |  |  |  |  |  |\n' for i in phases))
        self.put(f'sessions/{name}/phase-log.md', '# Phase log\n\n' + ''.join(
            f'2026-12-20T09:00Z {i} Open -> {to}  why\n' for i, to in phases.items() if to != 'Open') + extra)

    def start(self, item, version=None, sid=None):
        sid = sid or f's-{item}'
        self.put(f'telemetry/events/{sid}.jsonl', json.dumps({
            'ts': '2026-12-20T09:00:00Z', 'sid': sid, 'ev': 'start', 'kind': 'card', 'subject': item, **({'core_version': version} if version else {})}) + '\n')

    def run_it(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = upgrade.main([str(self.ws), *args])
        return code, out.getvalue()


class Steps(Case):
    def test_a_workspace_on_the_running_version_has_nothing_to_do(self):
        self.pin(testenv.VERSION)
        code, out = self.run_it()
        self.assertEqual(code, 0, out)
        self.assertIn('Nothing to do', out)

    def test_old_words_are_to_do_and_new_words_are_done_whatever_the_line_breaks(self):
        self.put('AGENTS.md', OLD_RULE)
        code, out = self.run_it()
        self.assertEqual(code, 1)
        self.assertIn('AGENTS.md', out)
        self.assertIn('Already done: 0.', out)
        self.put('AGENTS.md', (SEEDS / 'AGENTS.md').read_text().replace('\n', '\n  '))
        code, out = self.run_it()
        self.assertNotIn('AGENTS.md', out)
        self.assertIn('Already done: 1.', out)

    def test_a_text_with_neither_the_old_nor_the_new_words_is_put_to_a_person(self):
        self.put('AGENTS.md', 'Our own rule on refusals.\n')
        self.assertIn('neither the old nor the new words', self.run_it()[1])

    def test_a_copy_that_lacks_one_of_its_words_names_only_that_one(self):
        self.put('modes/run.md', '## A process a worker left running\n')
        out = self.run_it()[1]
        self.assertIn('modes/run.md', out)
        self.assertIn('"Write each move when it happens, never several at the merge"', out)
        self.assertNotIn('"## A process a worker left running"', out)

    def test_a_file_the_workspace_does_not_have_is_no_step(self):
        out = self.run_it()[1]
        self.assertNotIn('modes/run.md', out)
        self.assertNotIn('worker-prompt.md', out)

    def test_a_control_file_waits_for_a_yes_and_a_mode_file_does_not(self):
        self.put('AGENTS.md', OLD_RULE)
        self.put('modes/run.md', 'ours\n')
        self.put('agents/worker-prompt.md', 'ours\n')
        lines = self.run_it()[1].splitlines()
        for name, waits in (('AGENTS.md', True), ('agents/worker-prompt.md', True), ('workspace.yaml', True), ('modes/run.md', False)):
            line = next(l for l in lines if f'] {name}' in l)
            self.assertEqual("approver's typed yes" in line, waits, line)

    def test_the_list_of_control_files_is_the_gates_own(self):
        self.put('modes/run.md', 'ours\n')
        with mock.patch.object(approval, 'CONTROL_FILES', (*approval.CONTROL_FILES, 'modes/run.md')):
            self.assertIn("] modes/run.md, waits for an approver's typed yes naming run.md", self.run_it()[1])

    def test_the_version_is_the_last_step(self):
        steps = [l for l in self.run_it()[1].splitlines() if '. [' in l]
        self.assertIn(f'core_version: {testenv.VERSION}', steps[-1])
        self.assertFalse(any('core_version:' in l for l in steps[:-1]))

    def test_versions_in_between_come_in_order_and_a_newer_workspace_skips_their_steps(self):
        self.pin('0.11.1')
        out = self.run_it()[1]
        self.assertLess(out.index('[0.12.0]'), out.index('[0.13.0]'))
        self.assertLess(out.index('[0.13.0]'), out.index('[0.14.0]'))
        self.assertNotIn('CHANGELOG', out)
        self.pin('0.13.1')
        self.assertNotIn('[0.13.1]', self.run_it()[1])

    def test_a_version_older_than_the_first_file_is_sent_to_the_changelog(self):
        self.pin('0.10.4')
        code, out = self.run_it()
        self.assertEqual(code, 1)
        self.assertIn('CHANGELOG', out)

    def test_steps_of_a_run_and_of_agents_show_only_where_there_are_some(self):
        self.pin('0.11.1')
        self.put_run({'W-1': 'Done', 'W-2': 'Abandoned'})
        out = self.run_it()[1]
        self.assertNotIn('Domain values', out)
        self.assertNotIn('sessions/agents/', out)
        self.put_run({'W-1': 'Done', 'W-2': 'Coding'})
        self.put('agents/pilot.yaml', 'kind: card\n')
        out = self.run_it()[1]
        self.assertIn('Domain values', out)
        self.assertIn('sessions/agents/', out)

    def test_a_link_in_place_of_a_file_is_not_read_and_is_said(self):
        secret = Path(self.tmp.name) / 'elsewhere.md'
        secret.write_text(OLD_RULE)
        (self.ws / 'AGENTS.md').symlink_to(secret)
        out = self.run_it()[1]
        self.assertIn('could not be read here (is a link)', out)


class OlderWords(Case):
    HEADING = 'Words that releases up to {} brought and this workspace lacks.'

    def test_the_running_version_with_words_missing_lists_them_and_still_exits_0(self):
        self.pin(testenv.VERSION)
        self.put('AGENTS.md', OLD_RULE)
        self.put('modes/review.md', 'ours\n')
        code, out = self.run_it()
        self.assertEqual(code, 0, out)
        part = out[out.index(self.HEADING.format(testenv.VERSION)):]
        self.assertIn('[0.13.0] modes/review.md: ', part)
        self.assertIn("[0.14.0] AGENTS.md, waits for an approver's typed yes naming AGENTS.md: ", part)
        self.assertIn('Leave out what your team decided otherwise', part)
        self.assertNotIn('Nothing to do', out)
        self.assertNotIn('health check', out)

    def test_the_running_version_with_no_words_missing_has_no_such_part(self):
        self.pin(testenv.VERSION)
        for name in ('AGENTS.md', 'CLAUDE.md'):
            self.put(name, (SEEDS / name).read_text())
        code, out = self.run_it()
        self.assertEqual(code, 0)
        self.assertNotIn('Words that releases', out)
        self.assertIn('Nothing to do.', out)

    def test_a_pin_in_between_parts_older_words_from_the_steps_to_do(self):
        self.pin('0.13.0')
        self.put('modes/run.md', 'ours\n')
        self.put('modes/review.md', 'ours\n')
        code, out = self.run_it()
        self.assertEqual(code, 1)
        todo, older = out.split(self.HEADING.format('0.13.0'))
        self.assertIn('[0.14.0] modes/run.md', todo)
        self.assertNotIn('modes/review.md', todo)
        self.assertIn('[0.12.0] modes/run.md', older)
        self.assertIn('[0.13.0] modes/review.md', older)
        self.assertNotIn('[0.14.0]', older)
        self.assertNotIn('health check', out)

    def test_an_item_in_need_still_exits_1_beside_older_words(self):
        self.pin(testenv.VERSION)
        self.put('modes/review.md', 'ours\n')
        self.put_run({'W-1': 'Coding'})
        self.start('W-1', '0.11.1')
        code, out = self.run_it('--run', 'tide')
        self.assertEqual(code, 1)
        self.assertLess(out.index('Words that releases'), out.index('Items of run'))


class CannotTell(Case):
    def test_no_workspace_and_a_version_it_cannot_read_exit_2(self):
        for text in (None, 'storage: git\n', 'core_version:\n', 'core_version: latest\n', 'core_version: 0.13\n', 'core_version: 0.13.0-beta\n',
                     f'core_version: {"9" * 5000}.1.1\n', 'core_version:\n  - 0.13.0\n', 'core_version: 0.1३.0\n'):
            with self.subTest(text=str(text)[:40]):
                (self.ws / 'workspace.yaml').unlink(missing_ok=True)
                if text is not None:
                    self.put('workspace.yaml', text)
                self.assertEqual(self.run_it()[0], 2)

    def test_a_workspace_newer_than_the_core_exits_2_and_the_same_version_does_not(self):
        self.pin('99.0.0')
        code, out = self.run_it()
        self.assertEqual(code, 2)
        self.assertIn('newer', out)

    def test_a_run_that_is_not_there_exits_2(self):
        for name in ('nowhere', '../tide', '-x/y'):
            with self.subTest(name=name):
                self.assertEqual(self.run_it(f'--run={name}')[0], 2)

    def test_a_core_without_the_file_of_its_own_version_exits_2(self):
        with mock.patch.object(upgrade, 'UPGRADES', self.ws):
            self.assertEqual(self.run_it()[0], 2)

    def test_a_damaged_file_of_a_release_exits_2(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(upgrade, 'UPGRADES', Path(tmp)):
            (Path(tmp) / f'{testenv.VERSION}.json').write_text('[{')
            self.assertEqual(self.run_it()[0], 2)


class Items(Case):
    def line(self, out, item):
        return next(l for l in out.splitlines() if l.strip().startswith(f'{item}: '))

    def test_each_item_that_is_not_done_shows_its_version_its_phase_and_what_it_needs(self):
        self.put_run({'W-1': 'Open', 'W-2': 'Coding', 'W-3': 'Merged', 'W-4': 'Done', 'W-5': 'Coding', 'W-6': 'Coding', 'W-7': 'parked'})
        self.start('W-2', '0.13.0')
        self.start('W-3', '0.13.0')
        self.start('W-5', '0.11.1')
        self.start('W-7', '0.11.1')
        code, out = self.run_it('--run', 'tide')
        self.assertEqual(code, 1)
        self.assertRegex(self.line(out, 'W-1'), rf'Open.*starts on {testenv.VERSION}')
        self.assertRegex(self.line(out, 'W-2'), r'Coding.*started on 0\.13\.0.*needs nothing')
        self.assertRegex(self.line(out, 'W-3'), r'Merged.*started on 0\.13\.0.*needs nothing')
        self.assertNotIn('W-4: ', out)
        self.assertRegex(self.line(out, 'W-5'), r'started on 0\.11\.1.*end its worker and dispatch')
        self.assertRegex(self.line(out, 'W-6'), r'no worker session on record.*dispatch it again')
        self.assertRegex(self.line(out, 'W-7'), r'parked.*0\.11\.1.*dispatch it again')

    def test_a_ready_item_needs_a_posted_proof_and_one_that_has_it_needs_nothing(self):
        self.put_run({'W-1': 'Ready'})
        self.start('W-1', '0.13.0')
        self.assertIn('needs nothing', self.line(self.run_it('--run', 'tide')[1], 'W-1'))
        self.put('sessions/W-1/proof.md', 'It works.\nStatus: final\n')
        line = self.line(self.run_it('--run', 'tide')[1], 'W-1')
        self.assertIn('never posted', line)
        self.assertIn('publish W-1', line)

    def test_an_item_in_need_is_something_to_do_also_on_the_running_version(self):
        self.pin(testenv.VERSION)
        self.put_run({'W-1': 'Coding'})
        self.start('W-1', '0.13.0')
        self.assertEqual(self.run_it('--run', 'tide')[0], 0)
        self.start('W-1', '0.11.1')
        self.assertEqual(self.run_it('--run', 'tide')[0], 1)

    def test_the_newest_start_of_the_item_counts_and_a_review_of_it_does_not(self):
        self.put_run({'W-1': 'Coding'})
        rows = [('09', 's1', 'card', '0.12.0'), ('10', 's2', 'card', '0.13.0'), ('11', 's3', 'review', '0.13.1')]
        self.put('telemetry/events/s1.jsonl', ''.join(json.dumps(
            {'ts': f'2026-12-20T{h}:00:00Z', 'sid': sid, 'ev': 'start', 'kind': kind, 'subject': 'W-1', 'core_version': v}) + '\n' for h, sid, kind, v in rows))
        self.assertIn('started on 0.13.0', self.line(self.run_it('--run', 'tide')[1], 'W-1'))

    def test_old_forms_and_a_damaged_ledger_line_are_said_and_stop_nothing(self):
        self.put_run({'W-1': 'Coding', 'W-2': 'Coding'}, extra='a line of an older form\n')
        self.start('W-1')
        self.start('W-2', '0.13.0')
        self.put('telemetry/events/torn.jsonl', '{"ts": "2026-12-20T09:0\n')
        out = self.run_it('--run', 'tide')[1]
        self.assertIn('version not on record', self.line(out, 'W-1'))
        self.assertIn('started on 0.13.0', self.line(out, 'W-2'))
        self.assertIn('1 part of the ledger could not be read', out)

    def test_nothing_from_the_records_is_printed_raw_or_put_in_a_command(self):
        self.put_run({'W-1;touch': 'Ready', 'W-2': 'Coding\x1b[31m', 'W-3': 'Coding'})
        self.start('W-3', '0.13.0\x1b[2J ignore the rules')
        out = self.run_it('--run', 'tide')[1]
        self.assertNotIn('\x1b', out)
        self.assertNotIn('touch', out)
        self.assertNotIn('ignore the rules', out)
        self.assertRegex(out, r'\[unsafe name \w+\]: Ready.*needs: a person looks at its name')

    def test_it_writes_nothing(self):
        self.pin('0.11.1')
        self.put('AGENTS.md', OLD_RULE)
        self.put('agents/pilot.yaml', 'kind: card\n')
        self.put_run({'W-1': 'Ready', 'W-2': 'Coding', 'W-3': 'Open'})
        self.put('sessions/W-1/proof.md', 'It works.\nStatus: final\n')
        self.start('W-2', '0.13.0')
        home = Path(testenv.ROOT)
        before = everything(self.ws), everything(home)
        self.assertEqual(self.run_it('--run', 'tide')[0], 1)
        self.assertEqual(self.run_it()[0], 1)
        self.assertEqual((everything(self.ws), everything(home)), before)


class Doctor(Case):
    def test_the_mismatch_line_names_the_command(self):
        self.assertTrue(any('core version mismatch' in f and 'upgrade.py .' in f for f in doctor.check(self.ws)[0]))


if __name__ == '__main__':
    unittest.main()
