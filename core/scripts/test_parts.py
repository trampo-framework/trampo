#!/usr/bin/env python3
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import common  # noqa: E402
import slot  # noqa: E402

ROOT = HERE.parent.parent
PARTS = {'planning': ['estimate-story-points', 'write-acceptance-criteria', 'write-epic', 'write-task-description'],
         'practices': ['code-principles', 'grill-me', 'reproduce-first', 'watch-change']}
WORKSPACE = ('core/', 'modules/', 'slot.py', 'slots/', 'sessions/', 'memory/', 'modes/', 'workspace.yaml', '.trampo/',
             'runbooks/', 'incidents/', 'telemetry/', 'CLAUDE_PLUGIN_ROOT}/..')
NOT_SHIPPED = ('bdd-scenario-checker', 'review-loop')
WATCH = ROOT / 'modules/practices/skills/watch-change'
MAC_ONLY = (r'\bdate\s+-[A-Za-z]*[vj]', r'\bstat\s+-f\b', r"\bsed\s+-i\s*''", r'\bdf\s+-g\b', r'\blaunchctl\b',
            r'\bosascript\b', r'\bpbcopy\b')
MODES = sorted(d for d in (ROOT / 'modules').glob('mode-*') if d.is_dir())
SKILL_PART = {skill: part for part, skills in PARTS.items() for skill in skills}
STEP = re.compile(r'/trampo:([\w-]+)')
SLOT_CALL = re.compile(r'slot\.py\s+\S+\s+([\w-]+)\s+([\w-]+)')
CORE_SCRIPT = re.compile(r'core/scripts/(\w+\.py)')
ALL_PARTS = [ROOT / 'core'] + sorted(d for d in (ROOT / 'modules').iterdir() if d.is_dir())


def steps(text):
    return {(SKILL_PART[s], s) for s in STEP.findall(text) if s in SKILL_PART}


def seeded_modes():
    owner = {}
    for mode in MODES:
        for rel in common.listed(common.parse_yaml((mode / 'module.md').read_text().split('---')[1]), 'seeds'):
            if str(rel).startswith('seeds/modes/'):
                owner[str(rel)[len('seeds/'):]] = mode.name
    return owner


def modes_used(mode, text):
    owners = seeded_modes()
    found = {owners[m] for m in re.findall(r'modes/[\w-]+\.md', text) if m in owners}
    found |= {m.name for m in MODES if f'`{m.name}`' in text}
    return found - {mode.name}


def files(part):
    return [f for f in sorted((ROOT / 'modules' / part).rglob('*')) if f.is_file()]


def mode_texts(mode):
    return {f.relative_to(ROOT).as_posix(): f.read_text() for f in sorted(mode.rglob('*.md')) if f.is_file()}


def other_skills(part):
    tops = [ROOT / 'core'] + [d for d in (ROOT / 'modules').iterdir() if d.is_dir() and d.name != part]
    return sorted({s.parent.name for top in tops for s in top.glob('skills/*/SKILL.md')} | set(NOT_SHIPPED))



# ponytail: calls read by pattern, so a slot or verb in a variable is missed; upgrade path: one helper, read with ast
def code_calls(text):
    found = set(re.findall(r"slot_rows\([^,()]+, *'([\w-]+)', *'([\w-]+)'", text))
    found |= {('tracker', verb) for verb in re.findall(r"\bwritten\([^,()]+, *[^,()]+, *'([\w-]+)'", text)}
    found |= {('findings', verb) for verb in re.findall(r"\bfindings_answer\([^,()]+, *[^,()]+, *'([\w-]+)'", text)}
    found |= {('tracker', verb) for verb in re.findall(r"\bitem_rows\([^,()]+, *'([\w-]+)'", text)}
    found |= set(re.findall(r"\banswered\([^,()]+, *'([\w-]+)', *'([\w-]+)'", text))
    return found | set(re.findall(r"'slots' / '([\w-]+)'(?:\n.*){0,8}?\[str\(prog\), '([\w-]+)'", text))


def texts(top):
    return {f: f.read_text() for f in sorted(top.rglob('*')) if f.is_file() and f.suffix in ('.md', '.sh', '.py')
            and not f.name.startswith('test_')}


def slot_calls(part, parts=ALL_PARTS):
    owned = {s for p in parts if p.name != 'core' for text in texts(p).values() for s in CORE_SCRIPT.findall(text)}
    files = texts(part)
    if part.name == 'core':
        files = {f: x for f, x in files.items() if f.name not in owned and f.relative_to(part).as_posix() != 'protocols/slots.md'}
    else:
        files.update({f: f.read_text() for f in (ROOT / 'core/scripts' / s for s in sorted(set(CORE_SCRIPT.findall(' '.join(files.values())))))})
    return {call: f.name for f, text in files.items() for call in (code_calls(text) if f.suffix == '.py' else SLOT_CALL.findall(text))}


class Listed(unittest.TestCase):
    def test_the_plugin_reaches_each_parts_skills(self):
        meta = json.loads((ROOT / '.claude-plugin/plugin.json').read_text())
        for part in PARTS:
            self.assertIn(f'./modules/{part}/skills', meta['skills'], part)

    def test_each_manifest_carries_the_core_version_and_needs_nothing(self):
        for part in PARTS:
            module = (ROOT / 'modules' / part / 'module.md').read_text()
            self.assertNotIn('depends:', module, part)
            self.assertIn(f'name: {part}\n', module)
            self.assertIn(f'version: {testenv.VERSION}\n', module)
            self.assertNotIn('kind:', module)
            self.assertTrue((ROOT / 'modules' / part / 'README.md').is_file(), part)

    def test_each_part_ships_exactly_its_skills_each_named_for_its_folder(self):
        for part, skills in PARTS.items():
            top = ROOT / 'modules' / part / 'skills'
            self.assertEqual(sorted(d.name for d in top.iterdir() if d.is_dir()), skills)
            for name in skills:
                head = (top / name / 'SKILL.md').read_text().split('---')[1]
                self.assertIn(f'\nname: {name}\n', head)
                self.assertRegex(head, r'\ndescription: \S')


class Boundary(unittest.TestCase):
    def test_nothing_names_the_core_a_workspace_path_or_another_parts_skill(self):
        for part in PARTS:
            names = other_skills(part)
            own = '${CLAUDE_PLUGIN_ROOT}/modules/' + part + '/'
            self.assertTrue(files(part), f'modules/{part} ships nothing')
            for f in files(part):
                rel = f.relative_to(ROOT).as_posix()
                # the plugin root is the repository, so a part reaches its own files through modules/<part>/
                text = f.read_text().replace(own, '${CLAUDE_PLUGIN_ROOT}/')
                for token in WORKSPACE:
                    self.assertNotRegex(text, r'(?<![\w.-])' + re.escape(token), f'{rel} names {token}')
                for name in names:
                    self.assertNotRegex(text, r'[`/:]' + re.escape(name) + r'\b' if '-' not in name else re.escape(name),
                                        f'{rel} names the {name} skill')

    def test_every_file_a_skill_points_to_is_shipped(self):
        for part in PARTS:
            self.assertTrue(files(part), f'modules/{part} ships nothing')
            for f in files(part):
                text = f.read_text()
                for rel in re.findall(r'\$\{CLAUDE_PLUGIN_ROOT\}/([\w./-]+\w)', text):
                    self.assertTrue(rel.startswith(f'modules/{part}/') and (ROOT / rel).is_file(), f'{f.relative_to(ROOT)} points to {rel}')
                for rel in re.findall(r'`(reference/[\w.-]+\.md)`', text) if f.name == 'SKILL.md' else []:
                    self.assertTrue((f.parent / rel).is_file(), f'{f.relative_to(ROOT)} points to {rel}')


class Wired(unittest.TestCase):
    def test_every_skill_a_part_ships_is_a_step_a_mode_calls_directly_or_through_another(self):
        called = set()
        for mode in MODES:
            for rel, text in mode_texts(mode).items():
                if rel.split('/')[2] not in ('skills', 'seeds'):
                    continue
                self.assertIsNone(re.search(r'(planning|practices) part is installed', text), f'{rel} makes a step optional')
                called |= steps(text)
        shipped = {(part, skill) for part, skills in PARTS.items() for skill in skills}
        self.assertEqual(sorted(called - shipped), [], 'called, but not shipped')
        todo = sorted(called)
        while todo:
            part, skill = todo.pop()
            text = (ROOT / 'modules' / part / 'skills' / skill / 'SKILL.md').read_text()
            for other in PARTS[part]:
                if (part, other) not in called and f'`{other}`' in text:
                    called.add((part, other))
                    todo.append((part, other))
        self.assertEqual(sorted(shipped - called), [], 'shipped, but no mode calls it')

    def test_every_mode_that_calls_a_part_declares_it(self):
        for mode in MODES:
            needs = common.listed(common.parse_yaml((mode / 'module.md').read_text().split('---')[1]), 'depends')
            called = {part for text in mode_texts(mode).values() for part, _ in steps(text)}
            called |= {other for text in mode_texts(mode).values() for other in modes_used(mode, text)}
            self.assertEqual(sorted(called - set(needs)), [], f'{mode.name} calls a part it does not declare')

    def test_the_parts_diagram_draws_each_part_dependency_and_no_other(self):
        text = (ROOT / 'docs/wiki/The-parts.md').read_text()
        nodes = dict(re.findall(r'^\s+(\w+)\["([\w-]+)"\]$', text, re.M))
        drawn = {(nodes[a], nodes[b]) for a, b in re.findall(r'^\s+(\w+) --> (\w+)$', text, re.M) if a in nodes and b in nodes}
        declared = {(d.name, str(n)) for d in (ROOT / 'modules').iterdir() if (d / 'module.md').is_file()
                    for n in common.listed(common.parse_yaml((d / 'module.md').read_text().split('---')[1]), 'depends')}
        self.assertEqual(sorted(drawn ^ declared), [])

    def test_a_worker_of_the_run_or_the_agents_finds_the_modes_it_is_briefed_from_turned_on(self):
        # the card agent's worker prompt runs the card skill, which checks its own part first
        for listed, used in (('mode-run', 'mode-card'), ('mode-agents', 'mode-card'), ('mode-agents', 'mode-review')):
            with tempfile.TemporaryDirectory() as ws:
                Path(ws, 'workspace.yaml').write_text(f'parts:\n  - {listed}\n')
                done = subprocess.run([sys.executable, str(HERE / 'parts.py'), '--ws', ws, 'check', used],
                                      capture_output=True, text=True)
                self.assertEqual(done.returncode, 0, f'{listed} alone leaves {used} off: {done.stdout}')



class SlotsDeclared(unittest.TestCase):
    def test_every_part_and_the_core_declare_each_slot_verb_they_call_in_their_manifest(self):
        for part in ALL_PARTS:
            declared = slot.declared((part / 'module.md').read_text())
            undeclared = sorted(f'{s} {v} ({f})' for (s, v), f in slot_calls(part).items() if (s, v) not in declared)
            self.assertEqual(undeclared, [], f'{part.name} calls slot verbs its module.md does not declare')
            self.assertEqual(sorted({s for s, _ in declared} - set(slot.SLOTS)), [], f'{part.name} declares a slot the core does not have')
        self.assertTrue(slot_calls(ROOT / 'modules/mode-agents'), 'the scan reads no call of the agents mode code')

    def test_the_agents_part_reads_findings_and_works_without_them(self):
        for verb in ('sources', 'list', 'at', 'settle'):
            self.assertIn(('findings', verb), slot_calls(ROOT / 'modules/mode-agents'))
            self.assertIs(slot.declared((ROOT / 'modules/mode-agents/module.md').read_text())[('findings', verb)], False)

    def test_the_docs_say_a_workspace_uses_only_the_slots_its_parts_declare(self):
        said = {'README.md': 'A workspace uses only the slots its parts declare',
                'docs/parts.md': "Each part's `module.md` declares the slot verbs it calls",
                'docs/writing-a-module.md': 'Its manifest declares every slot verb it calls',
                'docs/wiki/Slots-and-adapters.md': 'Setup writes a stub for each slot in use',
                'docs/wiki/The-parts.md': 'setup writes a stub only into the slots the chosen parts and the core use',
                'docs/wiki/Adopting-it.md': 'the slots the chosen parts use: setup copies a stub into each',
                'docs/wiki/Lite-setup.md': 'a stub under `slots/` for each slot the card mode and the core use'}
        for rel, line in said.items():
            text = ' '.join((ROOT / rel).read_text().split())
            with self.subTest(rel):
                self.assertIn(line, text)
                self.assertNotRegex(text, r'(?i)\bfive (?:core )?slots\b|copies a stub (?:for|into) each slot\b')

    def test_a_part_calling_a_verb_it_does_not_declare_is_caught(self):
        with tempfile.TemporaryDirectory() as tmp:
            part = Path(tmp) / 'mode-x'
            (part / 'seeds/modes').mkdir(parents=True)
            (part / 'module.md').write_text('---\nname: mode-x\nslots:\n  tracker: read\noptional_slots:\n  ask: notify\n---\n')
            (part / 'seeds/modes/x.md').write_text('Read it with `slot.py . tracker read <id>`, then `slot.py . tracker\n  claim <id>`.\n')
            self.assertEqual(sorted(slot_calls(part, [part])), [('tracker', 'claim'), ('tracker', 'read')])
            self.assertEqual(slot.declared((part / 'module.md').read_text()), {('tracker', 'read'): True, ('ask', 'notify'): False})
            self.assertNotIn(('tracker', 'claim'), slot.declared((part / 'module.md').read_text()))
        scripts = ("rows = slot_rows(run.ws, 'tracker', 'read', item)\nwhy = written(ws, cfg, 'claim', item)[1]\n"
                   "    prog = Path(ws) / 'slots' / 'code-host'\n    if x:\n        r = run([str(prog), 'deploys', item])\n")
        self.assertEqual(sorted(code_calls(scripts)), [('code-host', 'deploys'), ('tracker', 'claim'), ('tracker', 'read')])


class WatchChange(unittest.TestCase):
    def test_its_scripts_and_examples_use_no_flag_only_one_system_has(self):
        scripts = sorted(WATCH.glob('*.sh'))
        self.assertTrue(scripts, 'watch-change ships no scripts')
        found = [f'{f.name}: {p}' for f in sorted(WATCH.rglob('*')) if f.is_file() for p in MAC_ONLY if re.search(p, f.read_text())]
        self.assertEqual(found, [])

    def test_its_own_tests_pass_here_with_the_home_folder_in_a_temp_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = subprocess.run(['bash', str(WATCH / 'watch.test.sh')], env={'PATH': os.environ['PATH'], 'HOME': tmp, 'TMPDIR': tmp},
                               capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn('failed=0', r.stdout)


if __name__ == '__main__':
    unittest.main()
