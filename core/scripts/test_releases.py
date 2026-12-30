#!/usr/bin/env python3
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import upgrade  # noqa: E402

ROOT = HERE.parent.parent
MANIFEST = '.claude-plugin/plugin.json'
MANIFEST_KEYS = {'name', 'version', 'description', 'author', 'homepage', 'repository', 'license', 'skills', 'hooks'}
LOADED_FOLDERS = {'agents', 'commands', 'hooks', 'monitors', 'output-styles', 'themes', 'workflows'}
LOADED_FILES = {'.mcp.json', '.lsp.json', 'settings.json', 'core/hooks/hooks.json'}
FIRST_WITH_ENTRY = (0, 20, 0)
GOOD = {'version': '0.23.0', 'before': '0.22.2', 'security': False, 'person': True, 'reload': True}


def git(repo, *args):
    return subprocess.run(['git', '-C', str(repo), *args], capture_output=True, text=True)


def has(repo, tag):
    return git(repo, 'rev-parse', '-q', '--verify', f'refs/tags/{tag}^{{commit}}').returncode == 0


def read(repo, *args):
    r = git(repo, *args)
    if r.returncode:
        raise AssertionError(r.stderr)
    return r.stdout


def manifest(text):
    return {key: value for key, value in json.loads(text).items() if key != 'version'}


def loaded(path):
    return Path(path).name == 'SKILL.md' or path in LOADED_FILES or path.split('/')[0] in LOADED_FOLDERS


def reload_shown(repo, before, version, current):
    old, new = f'v{before}', f'v{version}'
    if not has(repo, old) or not (has(repo, new) or version == current):
        return None
    ends = [old, new] if has(repo, new) else [old]
    changed = read(repo, 'diff', '--name-only', '--no-renames', *ends, '--').splitlines()
    changed += [] if has(repo, new) else read(repo, 'ls-files', '--others', '--exclude-standard').splitlines()
    now = read(repo, 'show', f'{new}:{MANIFEST}') if has(repo, new) else (Path(repo) / MANIFEST).read_text()
    return any(map(loaded, changed)) or manifest(read(repo, 'show', f'{old}:{MANIFEST}')) != manifest(now)


class Entries(unittest.TestCase):
    def setUp(self):
        self.rows = json.loads(upgrade.RELEASES.read_text())
        self.steps = dict(upgrade.releases())
        self.current = json.loads((ROOT / MANIFEST).read_text())['version']

    def test_every_release_since_0_20_0_has_an_entry(self):
        there = {upgrade.numbers(row['version']) for row in self.rows}
        lacking = [upgrade.dotted(v) for v in self.steps if v >= FIRST_WITH_ENTRY and v not in there]
        self.assertEqual(lacking, [], 'core/releases.json has no entry for these: CONTRIBUTING.md, "At a release", says how to write one')

    def test_every_entry_is_whole_and_the_newest_comes_first(self):
        versions = [upgrade.numbers(row['version']) for row in self.rows]
        self.assertEqual(versions, sorted(set(versions), reverse=True))
        self.assertEqual(set(versions) - set(self.steps), set())
        self.assertEqual(len(upgrade.answers(upgrade.RELEASES.read_text())), len(self.rows))
        for row in self.rows:
            self.assertEqual(set(row), set(GOOD), row)
            self.assertEqual([type(row['person']), type(row['reload'])], [bool, bool], row)
            self.assertIn(type(row['security']), (bool, type(None)), row)

    def test_every_entry_names_the_release_before_it(self):
        order = list(self.steps)
        for row in self.rows:
            self.assertEqual(row['before'], upgrade.dotted(order[order.index(upgrade.numbers(row['version'])) - 1]), row['version'])

    def test_a_release_with_a_step_gives_somebody_work(self):
        for row in self.rows:
            if self.steps[upgrade.numbers(row['version'])]:
                self.assertTrue(row['person'], f"core/upgrades/{row['version']}.json")

    def test_a_release_with_a_security_part_in_the_changelog_says_so(self):
        parts = re.split(r'(?m)^## \[([^\]]+)\].*$', (ROOT / 'CHANGELOG.md').read_text())
        notes = dict(zip(parts[1::2], parts[2::2]))
        for row in self.rows:
            if '\n### Security' in notes[row['version']]:
                self.assertIs(row['security'], True, row['version'])

    def test_reload_says_what_the_changed_files_show(self):
        order, wrong, unchecked = list(self.steps), [], []
        for row in self.rows:
            before = upgrade.dotted(order[order.index(upgrade.numbers(row['version'])) - 1])
            shown = reload_shown(ROOT, before, row['version'], self.current)
            if shown is None:
                unchecked.append(row['version'])
            elif shown != row['reload']:
                wrong.append(f"{row['version']}: the files changed since {before} say \"reload\": {json.dumps(shown)}")
        self.assertEqual(wrong, [])
        if unchecked:
            self.skipTest(f"NOT CHECKED, no tags in this checkout: reload of {', '.join(unchecked)}")

    def test_the_check_of_a_pull_request_has_the_tags(self):
        jobs = re.split(r'(?m)^  (?=\w+:$)', (ROOT / '.github/workflows/ci.yml').read_text())
        self.assertEqual(['fetch-depth: 0' in job for job in jobs if job.startswith('tests:')], [True])

    def test_the_manifest_names_no_part_the_reload_check_does_not_know(self):
        plugin = json.loads((ROOT / MANIFEST).read_text())
        self.assertEqual(set(plugin) - MANIFEST_KEYS, set())
        self.assertIn(plugin['hooks'].removeprefix('./'), LOADED_FILES)


class Gap(unittest.TestCase):
    def test_a_version_with_no_answer_hides_no_yes_and_lets_no_answer_be_no(self):
        for was, core, said in (('0.22.0', '0.23.0', True), ('0.21.1', '0.22.1', True), ('0.22.2', '0.23.0', False), ('0.22.0', '0.22.1', None)):
            self.assertIs(upgrade.between(upgrade.own_answers(), 'security', upgrade.numbers(was), upgrade.numbers(core)), said, (was, core))
        self.assertIs(upgrade.between(upgrade.own_answers(), 'reload', (0, 22, 0), (0, 22, 1)), False)


class ChangedFiles(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        read(self.repo, 'init', '-q', '-b', 'main')
        read(self.repo, 'config', 'user.name', 'Robin Vale')
        read(self.repo, 'config', 'user.email', 'test@example.invalid')
        self.put('modules/mode-x/skills/x/SKILL.md', 'one')
        self.release('1.0.0')

    def put(self, rel, text):
        f = self.repo / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)

    def release(self, version, tag=True, **more):
        self.put(MANIFEST, json.dumps({'name': 'x', 'version': version, **more}))
        read(self.repo, 'add', '-A')
        read(self.repo, 'commit', '-qm', version)
        if tag:
            read(self.repo, 'tag', f'v{version}')

    def shown(self, before='1.0.0', version='1.1.0', current='9.9.9'):
        return reload_shown(self.repo, before, version, current)

    def test_scripts_docs_and_the_version_line_need_none(self):
        for rel in ('core/scripts/hooks.py', 'docs/agents/x.md', 'modules/mode-x/skills/x/reference/more.md'):
            self.put(rel, 'new')
        self.release('1.1.0')
        self.assertIs(self.shown(), False)

    def test_each_file_a_session_holds_needs_one(self):
        before = '1.0.0'
        for n, rel in enumerate(('modules/mode-x/skills/x/SKILL.md', 'core/skills/new/SKILL.md', 'core/hooks/hooks.json', 'agents/a.md', '.mcp.json'), 1):
            self.put(rel, 'new')
            self.release(f'1.{n}.0')
            self.assertIs(self.shown(before, f'1.{n}.0'), True, rel)
            before = f'1.{n}.0'

    def test_a_skill_that_moved_out_and_a_manifest_that_changed_need_one(self):
        (self.repo / 'modules/mode-x/skills/x/SKILL.md').rename(self.repo / 'old.md')
        self.release('1.1.0')
        self.release('1.2.0', skills=['./more'])
        self.assertIs(self.shown(), True)
        self.assertIs(self.shown('1.1.0', '1.2.0'), True)

    def test_a_release_that_has_no_tag_yet_is_read_from_the_files(self):
        self.release('1.1.0', tag=False)
        self.assertIs(self.shown(current='1.1.0'), False)
        self.put('modules/mode-x/skills/x/SKILL.md', 'two')
        self.assertIs(self.shown(current='1.1.0'), True)

    def test_a_skill_not_added_to_git_yet_counts_and_an_ignored_one_does_not(self):
        self.put('.gitignore', 'build/')
        self.release('1.1.0', tag=False)
        self.put('build/SKILL.md', 'new')
        self.assertIs(self.shown(current='1.1.0'), False)
        self.put('core/skills/new/SKILL.md', 'new')
        self.assertIs(self.shown(current='1.1.0'), True)

    def test_without_the_tags_nothing_is_said(self):
        self.release('1.1.0', tag=False)
        self.assertIsNone(self.shown())
        self.assertIsNone(self.shown(before='0.9.0', current='1.1.0'))


class Reader(unittest.TestCase):
    def test_what_is_no_list_of_versions_says_nothing(self):
        for text in ('', '{', '[' * 100000, 'null', '{"version": "0.23.0"}', '[null, 3, "0.23.0"]'):
            self.assertEqual(upgrade.answers(text), {}, text[:30])
        for wrong in ('v0.23.0', None, ['0.23.0']):
            self.assertEqual(upgrade.answers(json.dumps([{**GOOD, 'version': '0.22.0'}, {**GOOD, 'version': wrong}])), {}, wrong)

    def test_an_answer_that_is_not_yes_or_no_is_not_known_and_the_others_stand(self):
        good = {'security': False, 'person': True, 'reload': True, 'before': (0, 22, 2)}
        self.assertEqual(upgrade.answers(json.dumps([{**GOOD, 'later': 1}])), {(0, 23, 0): good})
        for wrong in ({'security': None}, {'person': 0}, {'reload': 'false'}, {'before': 'v0.22.2'}, {'before': None}):
            self.assertEqual(upgrade.answers(json.dumps([{**GOOD, **wrong}])), {(0, 23, 0): {**good, **dict.fromkeys(wrong)}}, wrong)
        self.assertEqual(upgrade.answers('[{"version": "0.23.0"}]'), {(0, 23, 0): dict.fromkeys(good)})

    def test_a_text_nested_too_deep_says_nothing(self):
        with mock.patch.object(upgrade.json, 'loads', side_effect=RecursionError):
            self.assertEqual(upgrade.answers('[]'), {})

    def test_a_version_or_a_key_that_is_there_twice_says_nothing(self):
        self.assertEqual(upgrade.answers(json.dumps([GOOD, {**GOOD, 'reload': False}])), {})
        self.assertEqual(upgrade.answers('[{"version": "0.23.0", "security": true, "security": false, "person": false, "reload": false}]'), {})


class Between(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.top = Path(tmp.name)
        for v in ('1.0.0', '1.1.0', '1.2.0', '1.3.0'):
            (self.top / f'{v}.json').write_text('[]')
        for name, value in (('RELEASES', self.top / 'answers'), ('UPGRADES', self.top)):
            patch = mock.patch.object(upgrade, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def said(self, was, core, reloads):
        before = {'1.1.0': '1.0.0', '1.2.0': '1.1.0', '1.3.0': '1.2.0', '1.4.0': '1.3.0', '1.5.0': '1.4.0'}
        told = upgrade.answers(json.dumps([{**GOOD, 'version': v, 'before': before.get(v), 'reload': r} for v, r in reloads.items()]))
        return upgrade.between(told, 'reload', upgrade.numbers(was), upgrade.numbers(core))

    def test_one_yes_is_a_yes_and_only_all_no_is_a_no(self):
        self.assertIs(self.said('1.0.0', '1.2.0', {'1.1.0': False, '1.2.0': False}), False)
        self.assertIs(self.said('1.0.0', '1.2.0', {'1.1.0': True, '1.2.0': False}), True)
        self.assertIs(self.said('1.0.0', '1.2.0', {'1.1.0': None, '1.2.0': True}), True)
        self.assertIsNone(self.said('1.0.0', '1.2.0', {'1.1.0': None, '1.2.0': False}))
        self.assertIsNone(self.said('1.0.0', '1.2.0', {'1.2.0': False}))

    def test_a_newer_version_with_no_row_is_missed_though_no_file_names_it(self):
        rows = {'1.1.0': False, '1.2.0': False, '1.3.0': False, '1.5.0': False}
        self.assertIsNone(self.said('1.2.0', '1.5.0', rows))
        self.assertIsNone(self.said('1.4.0', '1.5.0', {**rows, '1.5.0': None}))
        self.assertIs(self.said('1.4.0', '1.5.0', rows), False)

    def test_only_the_versions_between_count_in_both_directions(self):
        others = {'1.0.0': True, '1.1.0': False, '1.2.0': False, '1.3.0': True}
        self.assertIs(self.said('1.0.0', '1.2.0', others), False)
        self.assertIs(self.said('1.2.0', '1.0.0', others), False)
        self.assertIs(self.said('1.2.0', '1.0.0', {**others, '1.1.0': True}), True)

    def test_an_older_copy_takes_the_newer_versions_from_the_file(self):
        newer = {'1.3.0': False, '1.4.0': False, '1.5.0': False}
        self.assertIs(self.said('1.2.0', '1.5.0', newer), False)
        self.assertIs(self.said('1.2.0', '1.5.0', {**newer, '1.4.0': True}), True)
        self.assertIsNone(self.said('1.2.0', '1.5.0', {**newer, '1.4.0': None}))
        self.assertIsNone(self.said('1.2.0', '1.5.0', {'1.4.0': False, '1.5.0': False}))

    def test_an_unknown_end_and_the_same_version_cannot_tell(self):
        every = dict.fromkeys(('1.0.0', '1.1.0', '1.2.0', '1.3.0'), False)
        for was, core in (('0.8.0', '1.2.0'), ('1.4.0', '1.2.0'), ('1.2.0', '1.4.0'), ('1.2.0', '1.2.0'), ('none', '1.2.0'), ('1.2.0', 'none')):
            self.assertIsNone(self.said(was, core, every), (was, core))

    def test_a_file_that_is_lost_or_not_in_utf_8_says_nothing(self):
        self.assertEqual(upgrade.own_answers(), {})
        (self.top / 'answers').write_bytes(b'\xff')
        self.assertEqual(upgrade.own_answers(), {})


if __name__ == '__main__':
    unittest.main()
