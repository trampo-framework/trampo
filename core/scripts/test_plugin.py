#!/usr/bin/env python3
import ast
import collections
import json
import re
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402

ROOT = HERE.parent.parent
ROOT_REF = re.compile(r'\$\{?CLAUDE_PLUGIN_ROOT\}?(?:\\?")?(/[\w./-]*)?')
OLD_NAME = re.compile(r'trampo-(?:core|mode-[a-z]+|runbooks|planning|practices)\b')
SKIPPED = {'.git', '.claude', 'node_modules', '__pycache__'}
HISTORY = {'CHANGELOG.md'}


def shipped(*suffixes):
    for top in (ROOT / 'core', ROOT / 'modules'):
        for f in sorted(top.rglob('*')):
            if f.is_file() and f.suffix in suffixes and not SKIPPED & set(f.relative_to(ROOT).parts):
                yield f


class OneNameOnce(unittest.TestCase):
    def test_no_function_or_class_takes_the_name_of_an_earlier_one_in_its_place(self):
        found = []
        for f in shipped('.py'):
            tree = ast.parse(f.read_text())
            for place in [tree, *(n for n in ast.walk(tree) if isinstance(n, ast.ClassDef))]:
                plain = (n for n in place.body if isinstance(n, (ast.FunctionDef, ast.ClassDef)) and not getattr(n, 'decorator_list', None))
                names = collections.Counter(n.name for n in plain)
                found += [f'{f.relative_to(ROOT)}: {name}' for name, times in names.items() if times > 1]
        self.assertEqual(found, [], 'the later one replaces the earlier one for every caller')


class OnePlugin(unittest.TestCase):
    def test_the_marketplace_lists_one_plugin_rooted_at_the_repository(self):
        listed = json.loads((ROOT / '.claude-plugin/marketplace.json').read_text())['plugins']
        self.assertEqual([(p['name'], p['source']) for p in listed], [('trampo', './')])

    def test_the_root_manifest_reaches_every_skill_folder_and_the_core_hooks_once(self):
        meta = json.loads((ROOT / '.claude-plugin/plugin.json').read_text())
        self.assertEqual(meta['name'], 'trampo')
        want = ['./core/skills'] + sorted(f'./{d.relative_to(ROOT).as_posix()}' for d in (ROOT / 'modules').glob('*/skills') if d.is_dir())
        self.assertEqual(meta['skills'], want)
        self.assertEqual(meta['hooks'], './core/hooks/hooks.json')
        self.assertFalse((ROOT / 'hooks/hooks.json').exists(), 'a second hooks file at the default place would wire every hook twice')

    def test_no_part_carries_a_plugin_manifest_of_its_own(self):
        self.assertEqual(sorted(p.relative_to(ROOT).as_posix() for p in ROOT.glob('*/.claude-plugin')) +
                         sorted(p.relative_to(ROOT).as_posix() for p in ROOT.glob('modules/*/.claude-plugin')), [])

    def test_every_path_a_skill_template_seed_or_hook_names_under_the_plugin_root_exists(self):
        files = list(shipped('.md', '.json', '.sh', '.py'))
        self.assertTrue(files)
        seen = 0
        for f in files:
            text = f.read_text(encoding='utf-8', errors='ignore')
            for m in ROOT_REF.finditer(text):
                rel = (m.group(1) or '/').rstrip('.')
                where = f'{f.relative_to(ROOT)}: {m.group(0)}'
                self.assertFalse(rel.startswith('/..'), f'{where} leaves the plugin root')
                if f.name.startswith('test_'):
                    continue
                self.assertNotEqual(rel, '/', f'{where} names the plugin root itself, not a file in it')
                self.assertTrue((ROOT / rel.lstrip('/')).exists(), f'{where} does not exist under the plugin root')
                seen += 1
        self.assertGreater(seen, 40)

    def test_no_file_names_a_plugin_that_no_longer_exists(self):
        for f in sorted(ROOT.rglob('*')):
            if not f.is_file() or SKIPPED & set(f.relative_to(ROOT).parts) or f.name in HISTORY or f.suffix in ('.png', '.pyc', '.mp4'):
                continue
            text = f.read_text(encoding='utf-8', errors='ignore')
            self.assertIsNone(OLD_NAME.search(text), f'{f.relative_to(ROOT)} names {OLD_NAME.search(text) and OLD_NAME.search(text).group(0)}')


    def test_every_trampo_command_a_file_names_is_a_skill_the_plugin_ships(self):
        ships = {d.parent.name for d in ROOT.glob('core/skills/*/SKILL.md')} | {d.parent.name for d in ROOT.glob('modules/*/skills/*/SKILL.md')}
        named = 0
        for f in sorted(ROOT.rglob('*.md')):
            if SKIPPED & set(f.relative_to(ROOT).parts) or f.name in HISTORY:
                continue
            for skill in re.findall(r'/trampo:([a-z0-9-]+)', f.read_text(encoding='utf-8', errors='ignore')):
                self.assertIn(skill, ships, f'{f.relative_to(ROOT)} names /trampo:{skill}')
                named += 1
        self.assertGreater(named, 20)


    def test_a_launch_example_passes_the_plugin_root_and_the_migration_says_so(self):
        docs = [ROOT / 'docs/agents.md', ROOT / 'docs/wiki/Controllers-and-agents.md']
        for f in docs:
            text = ' '.join(f.read_text().split())
            for m in re.finditer(r'--plugin-dir\s+(\S+(?: \S+){0,4})', text):
                self.assertNotIn('core', m.group(1), f'{f.relative_to(ROOT)}: {m.group(0)}')
            self.assertIsNone(re.search(r"core plugin(?:'s folder|, named in the printed command by its folder)", text), f.relative_to(ROOT))
        sections = (ROOT / 'CHANGELOG.md').read_text().split('\n## [')
        entry = next(s for s in sections if 'Trampo installs as one plugin' in s)
        self.assertRegex(' '.join(entry.split()), r'`launch` program[^.]*--plugin-dir[^.]*repository root')


if __name__ == '__main__':
    unittest.main()
