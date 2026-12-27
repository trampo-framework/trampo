#!/usr/bin/env python3
import hashlib
import os
import struct
import subprocess
import sys
import time
import unittest
import zlib
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import common  # noqa: E402
import merge_grant  # noqa: E402
import own_change  # noqa: E402
import run  # noqa: E402
import test_merge_grant  # noqa: E402
import test_own_change  # noqa: E402

text = test_own_change.text


def git(tree, *args):
    return testenv.sh(tree, 'git', *args)


def shared(tree):
    return Path(git(tree, 'rev-parse', '--path-format=absolute', '--git-common-dir'))


def loose(tree, name):
    return shared(tree) / 'objects' / name[:2] / name[2:]


def content(tree, name):
    kind = git(tree, 'cat-file', '-t', name)
    return kind, subprocess.run(['git', 'cat-file', kind, name], cwd=tree, capture_output=True, check=True).stdout


def write(f, body):
    f.parent.mkdir(parents=True, exist_ok=True)
    f.unlink(missing_ok=True)
    f.write_bytes(body)


def as_loose(kind, body):
    return zlib.compress(f'{kind} {len(body)}\0'.encode() + body)


def swap_loose(tree, name, other):
    write(loose(tree, name), as_loose(*content(tree, other)))


def swap_pack(tree, name, other):
    kind, body = content(tree, other)
    size, head = len(body) >> 4, [{'commit': 1, 'tree': 2, 'blob': 3}[kind] << 4 | len(body) & 15]
    while size:
        head[-1] |= 128
        head.append(size & 127)
        size >>= 7
    entry = bytes(head) + zlib.compress(body)
    pack = b'PACK' + struct.pack('>II', 2, 1) + entry
    pack += hashlib.sha1(pack).digest()
    index = b'\xfftOc' + struct.pack('>I', 2) + b''.join(struct.pack('>I', int(n >= int(name[:2], 16))) for n in range(256))
    index += bytes.fromhex(name) + struct.pack('>II', zlib.crc32(entry), 12) + pack[-20:]
    base = shared(tree) / 'objects/pack' / f'pack-{hashlib.sha1(name.encode()).hexdigest()}'
    write(base.with_suffix('.pack'), pack)
    write(base.with_suffix('.idx'), index + hashlib.sha1(index).digest())
    loose(tree, name).unlink()


def swap_many_packs(tree, name, other):
    swap_pack(tree, name, other)
    git(tree, 'multi-pack-index', 'write')


def swap_alternate(tree, name, other):
    away = shared(tree).parent.parent / 'away'
    write(away / name[:2] / name[2:], as_loose(*content(tree, other)))
    write(shared(tree) / 'objects/info/alternates', f'{away}\n'.encode())
    loose(tree, name).unlink()


def swap_replace(tree, name, other):
    git(tree, 'replace', '-f', name, other)


SWAPS = {'a loose object': swap_loose, 'a pack and its index': swap_pack, 'an alternate': swap_alternate, 'a replace ref': swap_replace,
         'a multi-pack index': swap_many_packs}


def once_copied(commit, swap):
    real = own_change.Copy.folders

    def folders(copy, *commits):
        real(copy, *commits)
        if commit in commits:
            swap()
    return mock.patch.object(own_change.Copy, 'folders', folders)


def like(tree, commit, *lines):
    head, said = content(tree, commit)[1].decode().split('\n\n', 1)
    kept = [line for line in head.split('\n') if line.split(' ')[0] not in {new.split(' ')[0] for new in lines}]
    trees = [line for line in (*lines, *kept) if line.startswith('tree ')]
    parents = [line for line in (*lines, *kept) if line.startswith('parent ')]
    rest = [line for line in kept if line.split(' ')[0] not in ('tree', 'parent')]
    whole = '\n'.join([*trees, *parents, *rest]) + '\n\n' + said
    return subprocess.run(['git', 'hash-object', '-w', '-t', 'commit', '--stdin'], cwd=tree, input=whole.encode(), check=True,
                          capture_output=True).stdout.decode().strip()


def swap_graph(tree, commit, other):
    f = loose(tree, commit)
    kept = f.read_bytes()
    git(tree, 'branch', '-f', 'kept', commit)
    swap_loose(tree, commit, other)
    git(tree, 'commit-graph', 'write', '--reachable')
    write(f, kept)


class ReadsClone:
    def __init__(self, clone):
        self.clone = str(clone)

    def __str__(self):
        return self.clone

    def folders(self, *commits):
        pass

    def need(self, names):
        pass


class QaComparison(test_own_change.Repository):
    def since(self, head, main=None):
        return own_change.since(self.ws, 'W-1', self.seen, head, *([main] if main else []))

    def not_equal(self, head, main=None):
        try:
            self.assertTrue(self.since(head, main).files)
        except own_change.Unread:
            pass

    def test_a_swapped_tree_commit_or_file_shows_no_equal_change(self):
        for n, (how, swap) in enumerate(SWAPS.items()):
            for what in ('^{tree}', '^{commit}', ':app.py'):
                with self.subTest(how=how, what=what):
                    self.git('reset', '-q', '--hard', self.seen)
                    head = self.change('app.py', text(l20='the export', l30=f'{n} {what}'))
                    other = self.git('rev-parse', self.seen + what)
                    if what == '^{commit}':
                        other = like(self.tree, head, 'tree ' + self.git('rev-parse', self.seen + '^{tree}'))
                    swap(self.tree, self.git('rev-parse', head + what), other)
                    self.not_equal(head)

    def test_a_clone_that_changes_once_it_is_copied_shows_no_equal_change(self):
        head = self.change('app.py', text(l20='the export', l30='more'))
        tree, other = self.git('rev-parse', head + '^{tree}', self.seen + '^{tree}').split()
        kept = loose(self.tree, tree).read_bytes()
        with once_copied(head, lambda: swap_loose(self.tree, tree, other)):
            self.assertEqual(self.since(head).files, ['app.py'])
        write(loose(self.tree, tree), kept)
        blob, before = self.git('rev-parse', f'{head}:app.py', f'{self.seen}:app.py').split()
        real = own_change.same_file

        def same_file(*args):
            swap_loose(self.tree, blob, before)
            return real(*args)
        with mock.patch.object(own_change, 'same_file', same_file):
            self.assertEqual(self.since(head).files, ['app.py'])

    def test_a_commit_graph_that_names_another_tree_shows_no_equal_change(self):
        head = self.change('app.py', text(l20='the export', l30='more'))
        swap_graph(self.tree, head, like(self.tree, head, 'tree ' + self.git('rev-parse', self.seen + '^{tree}')))
        self.not_equal(head)

    def side_taken_in(self):
        for name in ('new.py', 'newer.py'):
            self.main_moves(name, 'main\n', merge=False)
        main = self.git('rev-parse', 'main')
        self.git('switch', '-q', '-c', 'side', 'main~2')
        side = self.change('other.py', text(l5='not of main'))
        self.git('switch', '-q', self.tree.name)
        self.git('merge', '-q', '--no-edit', 'side')
        return main, side, self.git('rev-parse', 'HEAD')

    def test_a_moved_main_shows_no_equal_change_where_the_caller_knows_the_tip_of_origin(self):
        main, side, head = self.side_taken_in()
        self.assertEqual(self.since(head).files, ['other.py'])
        self.git('reset', '-q', '--hard', side, on=self.code)
        self.assertEqual(self.since(head, main).files, ['other.py'])

    def test_a_grafted_main_shows_no_equal_change(self):
        main, side, head = self.side_taken_in()
        below, first = self.git('rev-parse', main + '^', main + '~2').split()
        write(shared(self.tree) / 'info/grafts', f'{below} {first} {side}\n'.encode())
        self.not_equal(head)

    def test_a_commit_graph_that_gives_main_another_parent_shows_no_equal_change(self):
        main, side, head = self.side_taken_in()
        below, first = self.git('rev-parse', main + '^', main + '~2').split()
        swap_graph(self.tree, below, like(self.tree, below, f'parent {first}', f'parent {side}'))
        self.not_equal(head)

    def test_the_tip_of_origin_shows_an_ordinary_change_as_equal_and_has_to_be_in_the_clone(self):
        self.main_moves()
        head, main = self.git('rev-parse', 'HEAD'), self.git('rev-parse', 'main')
        self.assertEqual(self.since(head, main).files, [])
        with self.assertRaisesRegex(own_change.Unread, 'fetch'):
            self.since(head, 'c' * 40)

    def test_a_swapped_folder_is_a_missing_row_and_a_missing_one_a_note(self):
        head = self.change('app.py', text(l20='the export', l30='more'))
        tree = self.git('rev-parse', head + '^{tree}')
        kept = loose(self.tree, tree).read_bytes()
        loose(self.tree, tree).unlink()
        self.not_compared('', head)
        write(loose(self.tree, tree), kept)
        swap_loose(self.tree, tree, self.git('rev-parse', self.seen + '^{tree}'))
        said = self.confirm(1, head)
        self.assertIn('not what its name says', said)
        self.assertNotIn('could not compare', said)

    def test_the_list_of_commits_after_a_pass_with_several_bases_is_not_read_from_the_clone(self):
        self.git('branch', 'parent')
        self.change('item.py', 'the item\n')
        self.main_moves()
        self.seen = self.git('rev-parse', 'HEAD')
        self.git('merge', '-q', '--no-ff', '--no-edit', 'parent', on=self.code)
        late = self.change('item.py', 'the item, changed\n')
        head = self.commit(self.tree)
        self.assertEqual(self.since(head).commits, [late])
        self.other_parents(head, self.seen)
        self.assertEqual(self.since(head).commits, [late])

    def test_what_landed_on_main_is_not_read_from_the_clone(self):
        head = self.change('app.py', text(l20='the export', l30='more'))
        self.git('merge', '-q', '--no-ff', '--no-edit', self.tree.name, on=self.code)
        main = self.change('other.py', text(l3='later'), on=self.code)
        self.assertEqual(self.since(head).files, ['app.py'])
        self.other_parents(main, head)
        self.assertEqual(self.since(head).files, ['app.py'])

    def other_parents(self, commit, parent):
        write(shared(self.tree) / 'info/grafts', f'{commit} {parent}\n'.encode())

    def test_a_tip_that_did_not_reach_the_copy_is_not_read(self):
        copy = own_change.copy_of(str(self.code), self.ws)
        with mock.patch.object(own_change.Copy, 'take'), self.assertRaises(own_change.Unread):
            copy.commits(self.seen)
        self.assertEqual(copy.walked, [])

    def test_what_stands_where_the_list_of_cut_commits_is_read_ends_in_a_note(self):
        head = self.change('app.py', text(l20='the export', l30='more'))
        at = shared(self.tree) / 'shallow'
        for what, make, clear in (('a folder', at.mkdir, at.rmdir), ('a pipe', lambda: os.mkfifo(at), at.unlink),
                                  ('no permission', lambda: at.touch(0), at.unlink)):
            with self.subTest(what):
                own_change.copy_of.cache_clear()
                make()
                started = time.monotonic()
                try:
                    self.not_compared('shallow', head)
                finally:
                    clear()
                self.assertLess(time.monotonic() - started, 30)

    def test_a_folder_or_a_list_that_cannot_be_written_and_a_git_that_takes_too_long_end_in_a_note(self):
        head = self.change('app.py', text(l20='the export', l30='more'))
        real, run_real = open, subprocess.run
        write(shared(self.tree) / 'shallow', f"{self.git('rev-list', '--max-parents=0', 'HEAD')}\n".encode())

        def full(path, mode='r', *args, **kwargs):
            if 'w' in mode and str(path).endswith('shallow'):
                raise OSError(28, 'No space left on device')
            return real(path, mode, *args, **kwargs)

        def slow(cmd, *args, **kwargs):
            if 'pack-objects' in cmd:
                raise subprocess.TimeoutExpired(cmd, 60)
            return run_real(cmd, *args, **kwargs)
        for patch, why in ((mock.patch('builtins.open', full), 'No space left'), (mock.patch.object(subprocess, 'run', slow), 'TimeoutExpired'),
                           (mock.patch.object(own_change.tempfile, 'mkdtemp', side_effect=PermissionError(13, 'Permission denied')), 'Permission denied')):
            with self.subTest(why):
                own_change.copy_of.cache_clear()
                with patch:
                    self.not_compared(why, head)

    def test_the_git_variables_of_the_caller_name_no_other_repository(self):
        head, none = self.change('app.py', text(l20='the export', l30='more')), str(Path(self.tmp.name) / 'none')
        with mock.patch.dict(os.environ, {'GIT_DIR': none, 'GIT_OBJECT_DIRECTORY': none}):
            self.assertEqual(own_change.differing(self.ws, str(self.code), self.seen, head).files, ['app.py'])

    def test_a_copy_goes_with_its_process_and_an_old_one_at_the_next_use(self):
        proof = common.proof_dir(self.ws)
        code = 'import own_change, sys; own_change.copy_of(sys.argv[1], sys.argv[2]).commits(sys.argv[3]); print(own_change.copy_of(*sys.argv[1:3]))'
        made = subprocess.run([sys.executable, '-B', '-c', code, str(self.code), str(self.ws), self.seen], cwd=HERE, capture_output=True, text=True, check=True)
        self.assertEqual(Path(made.stdout.strip()).parent, proof)
        self.assertFalse(Path(made.stdout.strip()).exists())
        old, fresh = proof / 'copy-old', proof / 'copy-fresh'
        for f in (old, fresh):
            (f / '.git').mkdir(parents=True)
        os.utime(old, (0, 0))
        own_change.copy_of.cache_clear()
        own_change.copy_of(str(self.code), self.ws)
        self.assertEqual((old.exists(), fresh.exists()), (False, True))

    def shape(self, files):
        self.git('rm', '-r', '-q', '--cached', '--ignore-unmatch', '.')
        for name, (mode, body) in files.items():
            made = body if mode == '160000' else subprocess.run(['git', 'hash-object', '-w', '--stdin'], cwd=self.tree, input=body.encode(), check=True,
                                                                 capture_output=True).stdout.decode().strip()
            self.git('update-index', '--add', '--cacheinfo', f'{mode},{made},{name}')
        self.git('commit', '-q', '--allow-empty', '-m', 'shape')
        return self.git('rev-parse', 'HEAD')

    def test_every_shape_of_moved_files_is_read_as_git_reads_it_from_the_clone(self):
        one, two, near = text(), text(l3='x', l9='y', **{f'l{n}': 'z' for n in range(20, 38)}), text(l5='near')
        plain, runs, link = ((lambda body, mode=mode: (mode, body)) for mode in ('100644', '100755', '120000'))
        part = ('160000', self.seen)
        shapes = {
            'one content for two gone': ({'a/i': plain(one), 'b': plain(two)}, {'c/i': plain(one), 'd/i': plain(one)}),
            'one content for three gone': ({'a/i': plain(one), 'b': plain(two), 'e': plain(two)}, {n: plain(one) for n in ('c/i', 'd/i', 'f/i')}),
            'one content twice for one gone': ({'a/i': plain(one)}, {'c/i': plain(one), 'd/i': plain(one)}),
            'the same content gone twice and there once': ({'a/i': plain(one), 'b/i': plain(one)}, {'c/i': plain(one)}),
            'the same content gone and there twice': ({'a/i': plain(one), 'b/i': plain(one)}, {'c/i': plain(one), 'd/i': plain(one)}),
            'a copy next to a move': ({'a': plain(one), 'b': plain(two)}, {'a': plain(one), 'c': plain(one), 'd': plain(near), 'e': plain(two)}),
            'a copy of a changed file next to a move': ({'a': plain(one), 'b': plain(two)}, {'a': plain(near), 'c': plain(one), 'd': plain(two)}),
            'a move with an edit': ({'a': plain(one), 'b': plain(two)}, {'c': plain(near), 'd': plain(near)}),
            'a move with a mode': ({'a': plain(one), 'b': plain(two)}, {'c': runs(one), 'd': plain(one)}),
            'only a mode': ({'a': plain(one), 'b': plain(two)}, {'a': runs(one), 'c': plain(near)}),
            'a file turned into a link': ({'a': plain('b'), 'b': plain(two)}, {'a': link('b'), 'c': plain('b')}),
            'a file moved to a link of its content': ({'a': plain('b')}, {'c': link('b')}),
            'links and files of one content': ({'a': link('b'), 'e': plain('b')}, {'c': plain('b'), 'd': link('b'), 'f': plain('b')}),
            'a file turned into a submodule': ({'a': plain(one), 'b': plain(two)}, {'a': part, 'c': plain(one)}),
            'a submodule moved next to a file': ({'a': part, 'b': plain(one)}, {'c': part, 'd': part, 'e': plain(near)}),
            'a file turned into a folder': ({'a': plain(one), 'b': plain(two)}, {'a/x': plain(one), 'a/y': plain(one)}),
            'empty files': ({'a': plain(''), 'b': plain(one)}, {'c': plain(''), 'd': plain('')}),
            'only gone': ({'a': plain(one), 'b': plain(two)}, {'a': plain(one)}),
            'only come': ({'a': plain(one)}, {'a': plain(one), 'b': plain(one), 'c': plain(two)}),
        }
        for name, (before, after) in shapes.items():
            for a, b in ((before, after), (after, before)):
                with self.subTest(name, back=a is after):
                    start, end = self.shape(a), self.shape(b)
                    own_change.copy_of.cache_clear()
                    copy = own_change.copy_of(str(self.code), self.ws)
                    copy.commits(start, end)
                    self.assertEqual(own_change.files(copy, start, end), own_change.files(ReadsClone(self.code), start, end))

    def test_a_change_after_a_pass_is_seen_when_one_content_replaced_two_files(self):
        for name, body in (('a/i', 'import os\n'), ('b', 'other\n' * 9)):
            self.put(self.code, name, body)
        self.commit(self.code)
        self.git('reset', '-q', '--hard', 'main')
        self.git('rm', '-q', 'a/i', 'b')
        for name in ('c/i', 'd/i'):
            self.put(self.tree, name, 'import os\n')
        self.seen = self.commit(self.tree)
        self.qa(self.seen)
        self.change('app.py', text(l30='changed after QA'))
        self.held('app.py')

    def test_file_contents_are_copied_only_where_they_are_compared(self):
        self.put(self.tree, 'big.bin', b'\0\1' * 5000)
        self.seen = self.commit(self.tree)
        self.main_moves()
        head, blob = self.git('rev-parse', 'HEAD'), self.git('rev-parse', 'HEAD:big.bin')
        self.assertEqual(self.since(head).files, [])
        copy = own_change.copy_of(own_change.repositories(self.ws, 'W-1')[0], self.ws)
        self.assertEqual(copy.held(copy, [blob]), set())
        self.assertTrue(copy.held(copy.clone, [blob]))

    def test_a_shallow_clone_one_with_an_alternate_and_a_partial_one_are_compared(self):
        self.main_moves()
        self.main_moves('other.py', text(l3='main was here', l9='twice'))
        head = self.git('rev-parse', 'HEAD')
        self.git('config', 'uploadpack.allowFilter', 'true', on=self.code)
        for name, how in (('shallow', ('--depth', '4', '--no-single-branch', f'file://{self.code}')), ('shared', ('--shared', str(self.code))),
                          ('partial', ('--filter=blob:none', f'file://{self.code}'))):
            clone = Path(self.tmp.name) / name
            self.git('clone', '-q', *how, str(clone), on=self.code)
            with self.subTest(name), mock.patch('learning.clones', return_value=[str(clone)]):
                self.assertEqual(self.since(head).files, [])


class MergeUnderAGrant(test_merge_grant.World):
    def name(self, said):
        return git(self.tree, 'rev-parse', said)

    def tells(self, path, head):
        files, why = merge_grant.changed(self.ws, 'W-1', self.base, head)
        self.assertTrue(why or path in dict(files), files)
        return files

    def test_a_swapped_tree_or_commit_does_not_hide_a_path(self):
        start = self.at()
        clean = self.name('HEAD^{tree}')
        for n, (how, swap) in enumerate(SWAPS.items()):
            for what in ('tree', 'commit'):
                with self.subTest(how=how, what=what):
                    git(self.tree, 'reset', '-q', '--hard', start)
                    path = f'db/migrations/{n}{what}.sql'
                    head = self.commit({path: 'drop\n'})
                    self.assertIn(path, dict(self.tells(path, head)))
                    self.forget()
                    swap(self.tree, *((self.name('HEAD^{tree}'), clean) if what == 'tree' else (head, like(self.tree, head, f'tree {clean}'))))
                    self.tells(path, head)

    def forget(self):
        if hasattr(own_change, 'copy_of'):
            own_change.copy_of.cache_clear()

    def test_such_a_merge_is_not_made_and_a_typed_yes_is_asked(self):
        head = self.commit({'db/migrations/2.sql': 'drop\n'})
        self.stand('W-1', self.ref, head)
        swap_loose(self.tree, self.name('HEAD^{tree}'), self.name('HEAD~1^{tree}'))
        self.refused('cannot be read')

    def test_a_qa_pass_on_older_code_does_not_cover_a_swapped_head(self):
        old = self.at()
        self.stand('W-1', self.ref, self.commit({'src/more.py': 'x = 1\n'}))
        (self.ws / 'sessions/W-1/qa-report.md').write_text(f'## Pass 1, head {old}\n\nVerdict: PASS\n')
        swap_loose(self.tree, self.name('HEAD^{tree}'), self.name(f'{old}^{{tree}}'))
        self.assertIn('not what its name says', self.cmd('confirm', 'W-1', status=1))
        self.forget()
        self.refused('not what its name says')

    def main_taken_in(self):
        old, branch = self.at(), git(self.tree, 'branch', '--show-current')
        git(self.tree, 'switch', '-q', '-c', 'm', self.base)
        main = self.commit({'src/other.py': 'main\n'})
        self.land()
        git(self.tree, 'fetch', '-q', 'origin')
        git(self.tree, 'switch', '-q', branch)
        git(self.tree, 'merge', '-q', '--no-edit', 'm')
        return old, main

    def qa_at(self, old):
        self.stand('W-1', self.ref, self.at())
        (self.ws / 'sessions/W-1/qa-report.md').write_text(f'## Pass 1, head {old}\n\nVerdict: PASS\n')

    def test_a_base_from_when_the_request_was_opened_merges_after_main_was_taken_in(self):
        old, _ = self.main_taken_in()
        self.qa_at(old)
        self.assertNotIn('could not compare', self.cmd('confirm', 'W-1'))
        self.merges()

    def test_an_origin_that_answers_only_the_second_time_opens_nothing(self):
        self.stand('W-1', self.ref, self.commit({'src/more.py': 'x = 1\n'}))
        real, asked = merge_grant.main_of, []

        def late(*args):
            asked.append(args)
            if len(asked) == 1:
                raise merge_grant.Unknown('the main branch of code could not be read')
            return real(*args)
        with mock.patch.object(merge_grant, 'main_of', late):
            self.refused('main branch of code')

    def test_another_main_branch_named_by_the_clone_does_not_carry_a_pass_under_a_grant(self):
        old, main = self.main_taken_in()
        git(self.tree, 'switch', '-q', '-c', 'side', main)
        self.commit({'src/side.py': 'x\n'})
        git(self.tree, 'switch', '-q', '-')
        git(self.tree, 'merge', '-q', '--no-edit', 'side')
        self.qa_at(old)
        with mock.patch.object(own_change, 'main_of', return_value='refs/heads/side'):
            self.assertNotIn('own change differs', self.cmd('confirm', 'W-1'))
            self.refused('own change differs in src/side.py')

    def test_a_commit_graph_that_names_another_tree_hides_nothing(self):
        head = self.commit({'AGENTS.md': 'x\n'})
        swap_graph(self.tree, head, like(self.tree, head, 'tree ' + self.name('HEAD~1^{tree}')))
        self.tells('AGENTS.md', head)

    def test_a_swapped_folder_of_main_gives_a_data_path_no_match(self):
        self.commit({'db/jobs/a.py': 'x\n'})
        for what in ('^{tree}', ':db'):
            with self.subTest(what):
                name = self.name(self.base + what)
                kept = loose(self.tree, name).read_bytes()
                swap_loose(self.tree, name, self.name('HEAD' + what))
                self.forget()
                said = merge_grant.unmatched(self.ws, 'W-1', 'code', {'scope': ['code'], 'data': ['jobs/']})
                self.assertIn('jobs/ matches no file', ' '.join(said))
                write(loose(self.tree, name), kept)

    def test_a_clone_that_changes_once_it_is_copied_hides_no_path_and_matches_no_data_path(self):
        clean = self.name('HEAD^{tree}')
        head = self.commit({'db/jobs/a.py': 'x\n'})
        top, inner, main = self.name('HEAD^{tree}'), self.name('HEAD:db'), self.name(f'{self.base}:db')
        kept = loose(self.tree, main).read_bytes()
        with once_copied(self.base, lambda: swap_loose(self.tree, main, inner)):
            said = merge_grant.unmatched(self.ws, 'W-1', 'code', {'scope': ['code'], 'data': ['jobs/']})
        self.assertIn('jobs/ matches no file', ' '.join(said))
        write(loose(self.tree, main), kept)
        with once_copied(head, lambda: swap_loose(self.tree, top, clean)):
            self.assertIn('db/jobs/a.py', dict(self.tells('db/jobs/a.py', head) or {}))

    def test_other_parents_for_a_commit_hide_nothing_that_main_took_back(self):
        start = self.base
        self.base = took = self.commit({'AGENTS.md': 'v2\n'})
        self.commit({'AGENTS.md': None})
        self.land()
        for how in ('a graft', 'a commit graph'):
            with self.subTest(how):
                git(self.tree, 'reset', '-q', '--hard', start)
                below = self.commit({'AGENTS.md': 'v2\n', 'src/z.py': how})
                head = self.commit({'src/y.py': how})
                if how == 'a graft':
                    write(shared(self.tree) / 'info/grafts', f'{below} {took}\n'.encode())
                else:
                    write(shared(self.tree) / 'info/grafts', b'')
                    swap_graph(self.tree, below, like(self.tree, below, f'parent {took}'))
                self.tells('AGENTS.md', head)

    def test_a_shallow_file_that_cuts_one_side_hides_nothing_and_one_that_cuts_both_is_read(self):
        git(self.tree, 'reset', '-q', '--hard', self.base)
        held = self.commit({'AGENTS.md': 'v2\n'})
        gone = self.commit({'AGENTS.md': None})
        after = self.commit({'src/n.py': 'n\n'})
        git(self.tree, 'reset', '-q', '--hard', held)
        side = self.commit({'src/s.py': 's\n'})
        git(self.tree, 'reset', '-q', '--hard', after)
        git(self.tree, 'merge', '-q', '--no-edit', side)
        self.land()
        git(self.tree, 'reset', '-q', '--hard', gone)
        self.base = held
        head = self.commit({'AGENTS.md': 'v2\n', 'src/z.py': 'z\n'})
        write(shared(self.tree) / 'shallow', f'{held}\n'.encode())
        self.assertIn('AGENTS.md', dict(self.tells('AGENTS.md', head) or {}))
        self.forget()
        write(shared(self.tree) / 'shallow', f'{after}\n'.encode())
        self.tells('AGENTS.md', head)

    def test_what_is_read_lies_where_no_worker_writes(self):
        self.assertIsNone(merge_grant.changed(self.ws, 'W-1', self.base, self.at())[1])
        copy = own_change.copy_of(own_change.repositories(self.ws, 'W-1')[0], self.ws)
        self.assertEqual(Path(str(copy)).parent, common.proof_dir(self.ws))
        self.assertIn(str(common.proof_dir(self.ws.resolve())), run.sandbox(self.ws, 'W-1', self.tree)['filesystem']['denyWrite'])


if __name__ == '__main__':
    unittest.main()
