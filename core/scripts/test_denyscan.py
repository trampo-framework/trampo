import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCAN = Path(__file__).resolve().parent.parent.parent / 'scripts' / 'deny-scan.sh'
PAGE = SCAN.parent.parent / 'site' / 'index.html'
KEY, ACCOUNT = 'TKT' + '-' + '1234', '4' * 12


class DenyScan(unittest.TestCase):
    def scan(self, files, terms='', before=''):
        with tempfile.TemporaryDirectory() as tmp:
            env = {'PATH': os.environ['PATH'], 'HOME': tmp, 'GIT_CONFIG_GLOBAL': str(Path(tmp) / 'gitconfig'),
                   'GIT_CONFIG_NOSYSTEM': '1', 'DENY_TERMS': terms}
            repo = Path(tmp) / 'repo'
            repo.mkdir()
            subprocess.run(['git', 'init', '-q'], cwd=repo, env=env, check=True)
            for name, text in files.items():
                (repo / name).parent.mkdir(parents=True, exist_ok=True)
                (repo / name).write_text(text)
            subprocess.run(['git', 'add', '.'], cwd=repo, env=env, check=True)
            r = subprocess.run(['bash', '-c', f'{before}exec bash "$0"', str(SCAN)], cwd=repo, env=env, capture_output=True, text=True)
            return r.returncode, r.stdout + r.stderr

    def test_a_ticket_key_and_a_twelve_digit_number_are_each_found(self):
        for text in (f'see {KEY} for the story\n', f'{KEY}\n', f'({KEY})\n', f'account {ACCOUNT}.\n', f'{ACCOUNT}\n'):
            code, out = self.scan({'notes.md': text})
            self.assertEqual(code, 1, text)
            self.assertIn('notes.md:1', out)

    def test_a_clean_tree_and_look_alikes_pass(self):
        code, out = self.scan({'notes.md': f'utf-8 and x{KEY}9 and {ACCOUNT}7 and sha-256 and item-12\n'})
        self.assertEqual((code, out.strip()), (0, 'deny-scan: clean'))

    def test_a_listed_term_is_still_found(self):
        self.assertEqual(self.scan({'notes.md': 'the Harbour team\n'}, terms='harbour')[0], 1)

    def test_the_makers_line_is_allowed_on_the_home_page_and_nowhere_else(self):
        line = next(x for x in PAGE.read_text(encoding='utf-8').splitlines() if x.startswith('made by '))
        name = line.split('>')[1].split('<')[0]
        surname, page = name.split()[-1], 'site/index.html'
        self.assertEqual(self.scan({page: f'<p>\n{line}\n</p>\n'}, terms=surname), (0, 'deny-scan: clean\n'))
        for files in ({page: f'{line} the Harbour team\n'}, {page: f'{line}\nHarbour\n'}, {page: f'{line}\n{surname}\n'}, {page: f' {line}\n'},
                      {page: line.replace('github.com/', 'github.com/harbour-') + '\n'}, {'README.md': f'{line}\n'}, {'docs/site/index.html': f'{line}\n'},
                      {page: f'{line}\n', 'notes.md': f'{name}\n'}, {page: f'{line}\n{line}\n'}):
            with self.subTest(files):
                code, out = self.scan(files, terms=f'{surname}\nharbour')
                self.assertEqual(code, 1)
                self.assertIn('listed terms found above', out)

    def test_a_scan_that_cannot_read_is_no_clean_scan(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / 'git'
            fake.write_text(f'#!/bin/sh\n[ "$1" = rev-parse ] && echo {tmp} && exit 0\nexit 128\n')
            fake.chmod(0o755)
            for terms in ('harbour', ''):
                with self.subTest(terms):
                    r = subprocess.run(['bash', str(SCAN)], env={'PATH': f"{tmp}:{os.environ['PATH']}", 'DENY_TERMS': terms}, capture_output=True, text=True)
                    self.assertEqual(r.returncode, 1)
                    self.assertNotIn('clean', r.stdout)

    def test_many_finds_are_refused_when_no_file_can_be_written(self):
        self.assertEqual(self.scan({'notes.md': 'the Harbour team\n' * 5000}, terms='harbour', before='ulimit -f 100; ')[0], 1)

    def test_the_last_term_of_a_file_without_a_newline_counts(self):
        self.assertEqual(self.scan({'deny-terms.txt': 'harbour', 'notes.md': 'the Harbour team\n'}, terms='other')[0], 1)


if __name__ == '__main__':
    unittest.main()
