#!/usr/bin/env python3
"""A QA pass counts at the close-out only while the item's own change is still the one QA saw."""
import hashlib
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import common  # noqa: E402
import run  # noqa: E402
import test_run  # noqa: E402

LINES = [f'line {n}' for n in range(1, 41)]


def text(**changed):
    """Forty numbered lines, with `l7='...'` in place of line 7."""
    return ''.join(changed.get(f'l{n}', line) + '\n' for n, line in enumerate(LINES, 1))


class Repository(test_run.Case):
    """An item whose branch is a real one: main holds app.py, and QA passed at the item's first commit."""
    formats = ()

    def repo(self, code, tree):
        code.mkdir()
        testenv.sh(code, 'git', 'init', '-q', '-b', 'main', *self.formats)
        testenv.sh(code, 'git', 'config', 'user.name', 'Tin Agent')
        testenv.sh(code, 'git', 'config', 'user.email', 'test@example.invalid')
        self.put(code, 'app.py', text())
        self.put(code, 'other.py', text())
        self.commit(code, 'start')
        testenv.sh(code, 'git', 'worktree', 'add', '-q', '-b', tree.name, str(tree))
        return tree

    def setUp(self):
        super().setUp()
        self.cmd('plan', 'W-1')
        draft = Path(self.tmp.name) / 'r.md'
        draft.write_text('Add the export\n\nCloses W-1.\n')
        self.ref = self.slot('code-host', 'open-review', 'w-1-export', str(draft))[0]['review']
        self.slot('code-host', 'sim-check', self.ref, 'build', 'passed')
        self.write({'op': 'item', 'item': 'W-1', 'set': {'review': self.ref}})
        (self.ws / 'sessions/W-1').mkdir(parents=True)
        (self.ws / 'sessions/W-1/report.md').write_text('Committed 3f9c2ab. Acceptance 1: PROVEN, the CSV downloads.\n')
        common.append(self.ws, 'w1', {'kind': 'card', 'ev': 'start', 'subject': 'W-1'})
        common.append(self.ws, 'w1', {'kind': 'card', 'ev': 'end', 'outcome': 'done', 'goal_met': 'the CSV downloads'})
        self.seen = self.change('app.py', text(l20='the export'))
        self.qa(self.seen)

    def put(self, folder, name, body):
        f = folder / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(body if isinstance(body, bytes) else body.encode())

    def commit(self, folder, said='work'):
        testenv.sh(folder, 'git', 'add', '-A')
        testenv.sh(folder, 'git', 'commit', '-q', '--allow-empty', '-m', said)
        return testenv.sh(folder, 'git', 'rev-parse', 'HEAD')

    def change(self, name, body, on=None):
        self.put(on or self.tree, name, body)
        return self.commit(on or self.tree)

    def git(self, *args, on=None):
        return testenv.sh(on or self.tree, 'git', *args)

    def main_moves(self, name='other.py', body=text(l3='main was here'), merge=True):
        self.change(name, body, on=self.code)
        if merge:
            self.git('merge', '-q', '--no-edit', 'main')

    def qa(self, head, verdict='PASS'):
        with (self.ws / 'sessions/W-1/qa-report.md').open('a') as f:
            f.write(f'## Pass, base 0000000 head {head}\n\nVerdict: {verdict}\n\n' if head else f'## Pass\n\nVerdict: {verdict}\n\n')

    def confirm(self, status, head=None):
        real, head = run.slot_rows, head or self.git('rev-parse', 'HEAD')

        def rows(ws, slot, *args):
            found = real(ws, slot, *args)
            return [{**r, 'head': head} for r in found] if (slot, args[0]) == ('code-host', 'status') else found
        with mock.patch.object(run, 'slot_rows', rows):
            return self.cmd('confirm', 'W-1', status=status)

    def passes(self, head=None):
        said = self.confirm(0, head)
        self.assertIn('every row', said)
        self.assertNotIn('could not compare', said)

    def held(self, *files, seen=None):
        said = self.confirm(1)
        self.assertEqual(len([l for l in said.splitlines() if 'QA' in l]), 1, said)
        for word in ((seen or self.seen)[:12], self.git('rev-parse', 'HEAD')[:12], 'appends its pass at the new head', f"differs in {', '.join(files)}:"):
            self.assertIn(word, said)

    def not_compared(self, why, head=None):
        said = self.confirm(0, head)
        self.assertIn('could not compare', said)
        self.assertIn(why, said)
        self.assertIn('every row', said)


class SameChange(Repository):
    def test_the_same_commit_passes_by_its_full_and_by_a_short_id(self):
        self.passes()
        self.qa(self.seen[:7])
        self.passes()

    def test_main_merged_in_cleanly_asks_for_nothing(self):
        self.main_moves()
        self.passes()

    def test_main_merged_in_with_lines_near_the_items_asks_for_nothing(self):
        self.main_moves('app.py', text(l3='two\nlines', l18='main near the item', l22='main after the item'))
        self.passes()

    def test_a_short_id_is_compared_too(self):
        self.qa(self.seen[:8])
        self.main_moves()
        self.passes()

    def test_a_rebase_with_the_same_change_asks_for_nothing(self):
        self.main_moves('app.py', text(l3='two\nlines'), merge=False)
        self.git('rebase', '-q', 'main')
        self.passes()

    def test_main_that_renamed_the_items_file_asks_for_nothing(self):
        self.git('mv', 'app.py', 'src.py', on=self.code)
        self.commit(self.code)
        self.git('merge', '-q', '--no-edit', 'main')
        self.assertIn('the export', (self.tree / 'src.py').read_text())
        self.passes()

    def test_main_that_changed_a_file_the_item_renamed_asks_for_nothing(self):
        self.git('mv', 'other.py', 'moved.py')
        self.qa(self.commit(self.tree))
        self.main_moves()
        self.assertIn('main was here', (self.tree / 'moved.py').read_text())
        self.passes()

    def test_after_the_merge_the_change_is_read_against_main_as_it_was_before(self):
        self.main_moves()
        self.git('merge', '-q', '--no-ff', '--no-edit', self.tree.name, on=self.code)
        self.passes()

    def test_the_pass_of_an_item_whose_worktree_is_gone_is_compared_in_the_teams_repository(self):
        self.main_moves()
        head = self.git('rev-parse', 'HEAD')
        self.git('worktree', 'remove', str(self.tree), on=self.code)
        self.passes(head)

    def test_a_repository_listed_from_the_home_folder_is_found(self):
        cfg = self.ws / 'workspace.yaml'
        cfg.write_text(cfg.read_text().replace(str(self.code.resolve()), '~/code'))
        self.main_moves()
        with mock.patch.dict(os.environ, {'HOME': str(self.code.resolve().parent)}):
            self.passes()

    def test_a_local_main_left_behind_by_the_remote_one_is_not_read(self):
        origin = Path(self.tmp.name) / 'origin.git'
        self.git('clone', '-q', '--bare', str(self.code), str(origin), on=self.code)
        self.git('remote', 'add', 'origin', str(origin), on=self.code)
        self.change('other.py', text(l3='main was here'), on=self.code)
        self.git('push', '-q', 'origin', 'main', on=self.code)
        self.git('reset', '-q', '--hard', 'HEAD^', on=self.code)
        self.git('merge', '-q', '--no-edit', 'origin/main')
        self.passes()


    def test_two_renamed_files_main_changed_ask_for_nothing(self):
        for name in ('app.py', 'other.py'):
            self.git('mv', name, f'new_{name}')
            self.put(self.tree, f'new_{name}', text(l20=f'the item in {name}'))
        self.qa(self.commit(self.tree))
        self.put(self.code, 'app.py', text(l3='main was here'))
        self.main_moves()
        self.passes()

    def test_a_clone_left_behind_does_not_hold_what_a_fetched_one_passes(self):
        stale = Path(self.tmp.name) / 'stale'
        self.git('clone', '-q', str(self.code), str(stale), on=self.code)
        self.main_moves()
        self.git('fetch', '-q', 'origin', self.tree.name, on=stale)
        with mock.patch('learning.clones', return_value=[str(stale)]):
            self.held('other.py')
        for order in ([stale, self.code], [self.code, stale]):
            with mock.patch('learning.clones', return_value=[str(r) for r in order]):
                self.passes()

    def test_the_repository_dispatch_recorded_is_enough(self):
        run.bind(self.tree, self.ws, 'export', 'W-1')
        self.main_moves()
        head = self.git('rev-parse', 'HEAD')
        self.git('worktree', 'remove', str(self.tree), on=self.code)
        with mock.patch('learning.clones', return_value=[]):
            self.passes(head)

    def test_the_main_branch_is_the_one_origin_names(self):
        origin = Path(self.tmp.name) / 'origin.git'
        self.git('branch', 'trunk', on=self.code)
        self.git('clone', '-q', '--bare', str(self.code), str(origin), on=self.code)
        self.git('symbolic-ref', 'HEAD', 'refs/heads/trunk', on=origin)
        self.git('switch', '-q', 'trunk', on=self.code)
        self.change('other.py', text(l3='trunk was here'), on=self.code)
        self.git('remote', 'add', 'origin', str(origin), on=self.code)
        self.git('push', '-q', 'origin', 'trunk', on=self.code)
        self.git('remote', 'set-head', 'origin', '--auto', on=self.code)
        self.git('merge', '-q', '--no-edit', 'trunk')
        self.passes()

    def test_the_same_commit_needs_no_repository(self):
        head = self.git('rev-parse', 'HEAD')
        self.code.rename(self.code.with_name('away'))
        self.passes(head)


class Stacked(Repository):
    """The item's branch starts from another item's, takes main in, and then main takes the other item."""

    def setUp(self):
        super().setUp()
        self.git('branch', 'parent')
        self.change('item.py', 'the item\n')
        self.main_moves()
        self.seen = self.git('rev-parse', 'HEAD')
        self.qa(self.seen)
        self.git('merge', '-q', '--no-ff', '--no-edit', 'parent', on=self.code)
        self.assertEqual(len(self.git('merge-base', '--all', 'main', 'HEAD').split()), 2)

    def unseen(self, commit, *files):
        said = self.confirm(1)
        for word in (self.seen[:12], commit[:12], f"in {', '.join(files)}:", 'more than one merge base', 'appends its pass at the new head'):
            self.assertIn(word, said)

    def test_the_commit_qa_saw_passes(self):
        self.passes()

    def test_a_commit_after_qa_holds_and_is_named_with_its_files(self):
        self.unseen(self.change('item.py', 'the item, changed\n'), 'item.py')

    def test_a_commit_after_qa_holds_once_main_is_taken_in_again(self):
        late = self.change('item.py', 'the item, changed\n')
        self.git('merge', '-q', '--no-edit', 'main')
        self.unseen(late, 'item.py')

    def test_a_commit_dropped_after_qa_holds(self):
        late = self.change('item.py', 'the item, changed\n')
        self.seen = late
        self.qa(late)
        self.git('reset', '-q', '--hard', 'HEAD^')
        self.unseen(late, 'item.py')

    def test_main_alone_taken_in_again_says_that_a_person_compares(self):
        self.main_moves('new.py', 'main\n')
        self.not_compared('more than one merge base')
        self.assertIn('a person compares the two, since a merge can hold an edit of its own', self.confirm(0))

    def test_a_commit_that_changes_no_file_holds_nothing(self):
        self.commit(self.tree)
        self.not_compared('more than one merge base')


class OtherChange(Repository):
    def test_product_code_changed_after_qa(self):
        self.change('app.py', text(l20='the export', l30='more'))
        self.held('app.py')

    def test_only_a_test_changed_after_qa(self):
        self.change('tests/test_app.py', 'assert True\n')
        self.held('tests/test_app.py')

    def test_only_whitespace_changed_after_qa(self):
        for body in (text(l20='the  export'), text(l20='the export '), text(l20='the export\r'), text(l20='the export').rstrip('\n')):
            with self.subTest(body=body[-20:]):
                self.change('app.py', body)
                self.held('app.py')

    def test_a_line_moved_after_qa_is_seen_also_when_main_changed_the_file(self):
        same = {f'l{n}': 'same' for n in range(15, 30)}
        self.change('app.py', text(**same), on=self.code)
        self.git('reset', '-q', '--hard', 'main')
        seen = self.change('app.py', text(**{**same, 'l17': 'same\nguard()'}))
        self.qa(seen)
        self.main_moves('app.py', text(**{**same, 'l3': 'two\nlines'}))
        self.passes()
        self.change('app.py', text(**{**same, 'l3': 'two\nlines', 'l26': 'same\nguard()'}))
        self.held('app.py', seen=seen)

    def test_a_conflict_in_the_items_lines_settled_by_hand(self):
        self.main_moves('app.py', text(l20='main took it'), merge=False)
        r = subprocess.run(['git', 'merge', '-q', 'main'], cwd=self.tree, capture_output=True)
        self.assertEqual(r.returncode, 1)
        self.change('app.py', text(l20='main took the export'))
        self.held('app.py')

    def test_a_line_slipped_into_the_merge_of_main(self):
        self.change('other.py', text(l3='main was here'), on=self.code)
        self.git('merge', '-q', '--no-commit', '--no-ff', 'main')
        self.change('app.py', text(l20='the export', l30='more'))
        self.held('app.py')

    def test_a_line_settled_by_hand_inside_lines_main_replaced(self):
        self.git('reset', '-q', '--hard', 'main')
        seen = self.change('app.py', text(l20='line 20\nthe export'))
        self.qa(seen)
        self.main_moves('app.py', text(l20='a\nb', l21='c'), merge=False)
        r = subprocess.run(['git', 'merge', '-q', 'main'], cwd=self.tree, capture_output=True)
        self.assertEqual(r.returncode, 1)
        self.change('app.py', text(l20='a\nb\nthe export', l21='c'))
        self.held('app.py', seen=seen)

    def test_a_change_after_qa_is_seen_after_later_merges_too(self):
        self.change('app.py', text(l20='the export', l30='more'))
        self.git('merge', '-q', '--no-ff', '--no-edit', self.tree.name, on=self.code)
        self.git('switch', '-q', '-c', 'next', on=self.code)
        self.change('next.py', 'next\n', on=self.code)
        self.git('switch', '-q', 'main', on=self.code)
        self.git('merge', '-q', '--no-ff', '--no-edit', 'next', on=self.code)
        self.held('app.py')

    def test_a_revert_of_the_items_change(self):
        self.git('revert', '--no-edit', 'HEAD')
        self.held('app.py')

    def test_a_mode_a_rename_a_binary_file_a_link_and_a_submodule(self):
        self.put(self.tree, 'logo.bin', b'\x00\xff\x01')
        self.git('update-index', '--add', '--cacheinfo', f'160000,{"1" * 40},part')
        self.git('add', 'logo.bin')
        self.git('commit', '-q', '-m', 'more')
        seen = self.git('rev-parse', 'HEAD')
        self.qa(seen)
        self.main_moves()
        self.passes()
        start = self.git('rev-parse', 'HEAD')

        def mode():
            (self.tree / 'app.py').chmod(0o755)
            self.git('add', 'app.py')

        def binary():
            self.put(self.tree, 'logo.bin', b'\x00\xfe\x01')
            self.git('add', 'logo.bin')

        def link():
            (self.tree / 'logo.bin').unlink()
            (self.tree / 'logo.bin').symlink_to('app.py')
            self.git('add', 'logo.bin')
        for do, files in ((mode, ['app.py']), (binary, ['logo.bin']), (link, ['logo.bin']),
                          (lambda: self.git('mv', 'app.py', 'src.py'), ['app.py', 'src.py']),
                          (lambda: self.git('update-index', '--cacheinfo', f'160000,{"2" * 40},part'), ['part'])):
            with self.subTest(files=files):
                do()
                self.git('commit', '-q', '-m', 'after QA')
                self.held(*files, seen=seen)
                self.git('reset', '-q', '--hard', start)

    def test_a_change_after_qa_is_seen_once_it_is_merged(self):
        self.change('app.py', text(l20='the export', l30='more'))
        self.git('merge', '-q', '--no-ff', '--no-edit', self.tree.name, on=self.code)
        self.held('app.py')

    def test_a_pass_at_a_commit_of_main_saw_none_of_the_item(self):
        main = self.git('rev-parse', 'main')
        self.qa(main)
        self.held('app.py', seen=main)

    def test_a_long_list_of_files_is_cut(self):
        for n in range(30):
            self.put(self.tree, f'new/{n:02}.py', 'x\n')
        self.commit(self.tree)
        said = self.confirm(1)
        self.assertIn('new/09.py and 20 more', said)
        self.assertNotIn('new/10.py', said)


class Records(Repository):
    def test_a_pass_that_names_no_commit_holds_and_says_the_repair(self):
        self.qa(None)
        said = self.confirm(1)
        self.assertIn('the last QA pass in sessions/W-1/qa-report.md names no commit', said)
        self.assertIn('head <full commit hash>', said)

    def test_an_id_that_is_here_and_is_no_commit_holds_like_none(self):
        self.git('tag', '-a', '-m', 'a tag', 'v1')
        for said in ('HEAD^{tree}', 'v1', 'HEAD:app.py'):
            with self.subTest(said=said):
                named = self.git('rev-parse', said)
                self.qa(named)
                out = self.confirm(1)
                self.assertIn(f'{named[:12]} is no commit', out)
                self.assertIn('head <full commit hash>', out)

    def test_a_newer_fail_holds_as_a_fail_only(self):
        self.change('app.py', text(l20='the export', l30='more'))
        self.qa(self.git('rev-parse', 'HEAD'), 'FAIL')
        said = self.confirm(1)
        self.assertIn('is FAIL', said)
        self.assertNotIn('own change', said)

    def test_a_newer_pass_at_the_head_lifts_the_hold(self):
        self.change('app.py', text(l20='the export', l30='more'))
        self.held('app.py')
        self.qa(self.git('rev-parse', 'HEAD'))
        self.passes()

    def test_an_approved_skip_names_no_commit_and_passes(self):
        self.qa(None, 'SKIPPED: the export runs only on the test site')
        with mock.patch('event.skip_approved', return_value=True):
            self.passes()


class NotCompared(Repository):
    def test_a_commit_that_is_not_here(self):
        for seen in ('abcdef1', 'a' * 40):
            with self.subTest(seen=seen):
                self.qa(seen)
                self.not_compared(f'{seen[:12]} is in no repository of the team on this machine')
        self.qa(self.seen)
        self.not_compared(f'{"b" * 12} is in no repository of the team on this machine', head='b' * 40)

    def test_a_branch_named_like_a_commit_is_not_read_as_one(self):
        self.git('branch', 'abcdef1')
        self.qa('abcdef1')
        self.not_compared('abcdef1 is in no repository')

    def test_a_short_id_of_two_commits(self):
        self.main_moves()
        tree, parent, known = self.git('rev-parse', 'HEAD^{tree}'), self.git('rev-parse', 'main'), {}
        for n in range(200000):
            body = f'tree {tree}\nparent {parent}\nauthor A <a@example.invalid> 0 +0000\ncommitter A <a@example.invalid> 0 +0000\n\n{n}\n'
            short = hashlib.sha1(f'commit {len(body)}\0{body}'.encode()).hexdigest()[:7]
            if short in known:
                break
            known[short] = body
        for each in (body, known[short]):
            subprocess.run(['git', 'hash-object', '-w', '-t', 'commit', '--stdin'], cwd=self.tree, input=each.encode(), check=True, capture_output=True)
        self.qa(short)
        self.not_compared(f'{short} is short for more than one commit')

    def test_no_repository_to_look_in(self):
        self.main_moves()
        head = self.git('rev-parse', 'HEAD')
        self.code.rename(self.code.with_name('away'))
        self.not_compared('no repository of the team is on this machine', head)

    def test_a_repository_with_no_main_branch(self):
        self.main_moves()
        self.git('branch', '-m', 'main', 'develop', on=self.code)
        self.not_compared('names no main branch')

    def test_a_change_main_took_with_no_merge_commit(self):
        self.change('app.py', text(l20='the export', l30='more'))
        self.git('merge', '-q', '--ff-only', self.tree.name, on=self.code)
        self.not_compared('no merge commit')


class PersonsSettings(Repository):
    def setUp(self):
        super().setUp()
        top = Path(self.tmp.name)
        (top / 'blind').write_text('#!/bin/sh\necho same\n')
        (top / 'blind').chmod(0o755)
        (top / 'attributes').write_text('* diff=mine -text\n*.py binary diff=mine\n')
        config = {'diff.external': top / 'blind', 'core.attributesFile': top / 'attributes', 'diff.mine.textconv': top / 'blind',
                  'diff.mine.command': top / 'blind', 'diff.mine.binary': 'true', 'color.ui': 'always', 'diff.renames': 'copies', 'diff.context': '9',
                  'diff.interHunkContext': '50', 'diff.noprefix': 'true', 'diff.ignoreSubmodules': 'all', 'diff.algorithm': 'patience'}
        env = {'GIT_EXTERNAL_DIFF': str(top / 'blind'), 'GIT_DIFF_OPTS': '--unified=9', 'GIT_CONFIG_COUNT': str(len(config))}
        for n, (key, value) in enumerate(config.items()):
            env.update({f'GIT_CONFIG_KEY_{n}': key, f'GIT_CONFIG_VALUE_{n}': str(value)})
        self.settings = mock.patch.dict(os.environ, env)
        self.put(self.tree, '.gitattributes', '*.py diff=mine\n')

    def test_they_hide_no_change(self):
        self.main_moves('app.py', text(l3='two\nlines'))
        self.git('update-index', '--add', '--cacheinfo', f'160000,{"1" * 40},part')
        self.git('commit', '-q', '-m', 'a part')
        self.put(self.tree, 'app.py', text(l3='two\nlines', l20='the export ', l30='more'))
        self.git('commit', '-q', '-m', 'after QA', 'app.py')
        head = self.git('rev-parse', 'HEAD')
        with self.settings:
            said = self.confirm(1, head)
        self.assertIn('differs in app.py, part:', said)

    def test_they_make_no_change_of_a_clean_merge(self):
        self.main_moves('app.py', text(l3='two\nlines', l18='main near the item'))
        head = self.git('rev-parse', 'HEAD')
        with self.settings:
            self.passes(head)


class WideIds(Repository):
    formats = ('--object-format=sha256',)

    def test_a_clean_merge_passes_and_a_change_holds(self):
        self.assertEqual(len(self.seen), 64)
        self.main_moves()
        self.passes()
        self.change('app.py', text(l20='the export', l30='more'))
        self.held('app.py')


if __name__ == '__main__':
    unittest.main()
