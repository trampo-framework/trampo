#!/usr/bin/env python3
import os
import shutil
import sys
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402,F401
import approval  # noqa: E402
import common  # noqa: E402
import hooks  # noqa: E402
import test_approval  # noqa: E402

GATED = 'gated_commands:\n  send to client: slots/send|deliver\\.sh\n'
STATE = ('telemetry/events/card-1.jsonl', '.trampo/state/proof/x.json', '.trampo/state/ask/desk.jsonl', '.claude/skills/a/SKILL.md', '.git/config', '.git/hooks/pre-push')
MACHINE = ('user', 'areas', 'pinned/c1', 'versions/x', 'branches/x', 'sittings/c1', 'bound/x')
WRITES = ('echo x > {}', 'echo x >> {}', 'mv a {}', 'cp a {}', 'rm {}', 'tee {} < a', 'sed -i s/a/b/ {}', "python3 -c \"open('{}', 'w').write('x')\"")
FOLDS_CASE = os.path.exists(str(HERE).swapcase())


def spelled(place, case=True):
    head, _, name = place.rpartition('/')
    lead = '/' if place.startswith('/') else ''
    plain = place.lstrip('/')
    before = f'{head}/' if head else ''
    forms = {'two slashes': lead + plain.replace('/', '//'), 'three': lead + plain.replace('/', '///'), 'last two': f'{head or "."}//{name}',
             'dot': f'{head or "."}/./{name}', 'dots': lead + plain.replace('/', '/./'), 'up': f'{before}made-up/../{name}',
             'up twice': f'{before}a/b/../../{name}', 'up and slashes': f'{before}a//..//{name}', 'dot and up': f'{before}./a/.././{name}',
             'leading': '/' + place if lead else './/' + place}
    if not lead:
        forms['up, there'] = f'there/../{place}'
    if FOLDS_CASE and case:
        forms.update({'case': before + name.swapcase() if lead else place.swapcase(), 'case and slashes': f'{head or "."}//{name.upper()}'})
    return forms


class Case(test_approval.Case):
    extra = GATED

    def setUp(self):
        shutil.rmtree(common.config_dir(), ignore_errors=True)
        super().setUp()
        self.addCleanup(shutil.rmtree, common.config_dir(), True)
        (self.ws / 'there').mkdir()

    def missed(self, places, commands, act, case=True):
        found = []
        for n, place in enumerate(places):
            held = [c for c in commands if act(c.format(place))]
            self.assertTrue(held, place)
            for m, (form, said) in enumerate(spelled(place, case).items()):
                cmd = held[(n + m) % len(held)]
                found += [] if act(cmd.format(said)) else [f'{form}: {cmd.format(said)}']
        return found


class EveryProtectedPath(Case):
    def test_a_write_by_a_command_is_refused_in_every_spelling(self):
        kept = [*approval.CONTROL_FILES, *(f'{d}/x' for d in approval.CONTROL_DIRS), *STATE]
        for rel in kept:
            if not rel.startswith('.git/') and rel != 'workspace.yaml':
                self.put(rel, 'x\n')
        for places in (kept, [f'{self.ws}/{rel}' for rel in kept], [f'{common.config_dir()}/{rel}' for rel in MACHINE]):
            self.assertEqual(self.missed(places, WRITES, self.bash), [])

    def test_a_folder_goes_in_no_spelling(self):
        kept = (*approval.CONTROL_DIRS, '.trampo/state/proof', '.trampo/state/ask')
        for rel in kept:
            (self.ws / rel).mkdir(parents=True, exist_ok=True)
            (self.ws / rel / 'x').write_text('x')
        for places in (kept, [f'{self.ws}/{rel}' for rel in kept]):
            self.assertEqual(self.missed(places, ('rm -r {}', 'rm -r {}/', 'mv {} b', 'mv {}/ b'), self.bash), [])

    def test_a_secret_is_read_in_no_spelling(self):
        names = [name for name in hooks.SECRET_NAMES if self.bash(f'cat {name}')]
        self.assertTrue(names)
        for places in (names, [f'{self.ws}/{name}' for name in names], [f'sub/{name}' for name in names]):
            self.assertEqual(self.missed(places, ('cat {}', 'head -5 {}'), self.bash), [])

    def test_a_gated_command_asks_in_every_spelling(self):
        for places in (('slots/send', 'deliver.sh'), (f'{self.ws}/slots/send', f'{self.ws}/deliver.sh')):
            self.assertEqual(self.missed(places, ('{} refund-letter', 'cd there; {} refund-letter'), self.bash, case=False), [])

    def test_the_file_tools_refuse_every_spelling(self):
        for rel in (*approval.CONTROL_FILES, *(f'{d}/x' for d in approval.CONTROL_DIRS), *STATE):
            place = f'{self.ws}/{rel}'
            if self.gate('Write', {'file_path': place, 'content': 'x'}):
                for form, said in spelled(place).items():
                    self.assertTrue(self.gate('Write', {'file_path': said, 'content': 'x'}), (form, said))

    def test_another_spelling_of_the_same_folder_is_refused(self):
        real = os.path.realpath(self.ws)
        link = Path(self.tmp.name) / 'link'
        link.symlink_to(self.ws.parent)
        for top in (real, f'{link}/{self.ws.name}', real.removeprefix('/private') if os.path.exists(real.removeprefix('/private')) else real):
            self.put('slots/ask', 'x\n')
            self.put('.claude/settings.json', '{}\n')
            for rel in ('slots/ask', 'workspace.yaml', 'telemetry/events/card-1.jsonl', '.claude/settings.json'):
                for cmd in (f'echo x > {top}/{rel}', f'echo x > {top}//{rel}', f'mv a {top}/x/../{rel}'):
                    self.assertTrue(self.bash(cmd), cmd)


class ThroughALink(Case):
    def setUp(self):
        super().setUp()
        self.code = Path(self.tmp.name) / 'code'
        (self.code / 'sub').mkdir(parents=True)
        for rel in ('slots/ask', '.claude/settings.json', 'telemetry/events/card-1.jsonl'):
            self.put(rel, 'x\n')
        for link, to in (('lk', self.ws), ('in', self.ws / 'slots'), ('sub/up', self.ws)):
            (self.code / link).symlink_to(to)

    def test_a_relative_path_is_read_where_its_links_lead(self):
        for place in ('lk/slots/ask', './lk/slots/ask', 'lk//slots/ask', 'in/ask', 'in/../slots/ask', 'in/../.claude/settings.json', 'sub/up/slots/ask',
                      '../code/in/ask', 'sub/../in/ask', f'{self.code}/in/../slots/ask'):
            for cmd in ('echo x > {}', 'rm {}', 'cp a {}', "sed -i s/a/b/ '{}'"):
                self.assertTrue(self.bash(cmd.format(place), cwd=self.code), cmd.format(place))
        for cmd in ('echo x > lk/telemetry/events/card-1.jsonl', 'rm -r lk/slots/', 'cp ask in/', 'lk/deliver.sh refund-letter', 'in/send refund-letter'):
            self.assertTrue(self.bash(cmd, cwd=self.code), cmd)

    def test_other_links_and_plain_paths_go_on(self):
        (self.code / 'lib').symlink_to(self.code / 'sub')
        beside = Path(self.tmp.name) / 'beside'
        beside.symlink_to(self.ws)
        for cmd in ('echo x > lib/a', 'rm lib/a', 'echo x > lk/notes.md', 'cat lk/slots/ask', 'rm sub/up/notes.md'):
            self.assertIsNone(self.bash(cmd, cwd=self.code), cmd)
        for cmd in ('echo x > there/a.md', 'cp a/b there/c'):
            self.assertIsNone(self.bash(cmd, cwd=beside), cmd)


class Honest(Case):
    def test_what_only_looks_like_a_doubled_slash_goes_on(self):
        (self.ws / 'notes.md').write_text('x')
        for cmd in ('curl -s https://example.invalid//a/../b', 'git clone https://example.invalid/a//b.git', "sed -i 's//x/' notes.md", "sed 's/a/../' notes.md", "awk '//' notes.md", "grep '//' notes.md",
                    "grep -n '// slots' notes.md", 'python3 -c "print(7 // 2, 7//2)"', "cat > a.js <<'E'\n// the slots folder\nlet a = 1 // two\n//slots\nE", 'ls there//', 'cat there/../notes.md',
                    'cat .//notes.md', 'echo x > there//a.md', 'echo x > there/./a.md', 'echo x > there/../notes.md', 'mv there//a.md there/b.md', 'git diff main..HEAD -- there//a.md', 'cat slots//ask',
                    'cat workspace.yaml//', 'cp workspace.yaml there//copy.yaml', 'git log --oneline //a', "psql -c 'select 1 //2'"):
            self.assertIsNone(self.bash(cmd), cmd)

    def test_what_is_shown_and_asked_keeps_the_words_of_the_command(self):
        said = self.bash('.//deliver.sh refund-letter')
        self.assertEqual(said, self.bash('./deliver.sh refund-letter'))
        self.assertIsNone(self.bash('.//deliver.sh refund-letter', ('human', 'yes, send refund-letter')))

    def grows_in_step(self, read, text, short):
        def cost(n):
            spent = []
            for _ in range(2):
                began = time.process_time()
                read(text(n))
                spent.append(time.process_time() - began)
            return min(spent)
        self.assertLess(cost(4 * short), 9 * cost(short) + 0.02, text(3)[:40])

    def test_many_changes_of_folder_are_read_in_step_with_their_number(self):
        def gate(text):
            hooks.gate_why({'tool_name': 'Bash', 'tool_input': {'command': text}, 'cwd': str(self.ws.parent), 'session_id': 'c1'})
        for line in ('cd a && rm b; ', 'cd a//x && rm ./b/../c; ', f'cd {self.ws}//a && rm b//c; ', 'cd there && rm b; '):
            self.grows_in_step(gate, lambda n: line * n, 625)

    def test_a_long_run_is_read_in_step_with_its_length(self):
        for text in (lambda n: '/' * 3 * n, lambda n: 'a/../' * n, lambda n: '../' * n, lambda n: './' * 2 * n, lambda n: 'a/' * n + '../' * n, lambda n: 'a' * 5 * n,
                     lambda n: '[a]' * n, lambda n: 'a:' * 2 * n, lambda n: ' '.join(f'/x{i}/y/z' for i in range(n // 3)), lambda n: ' '.join(f'x{i}/y/z' for i in range(n // 3))):
            self.grows_in_step(lambda t: hooks.one_spelling(t, str(self.ws)), text, 15000)


if __name__ == '__main__':
    unittest.main()
