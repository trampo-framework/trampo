#!/usr/bin/env python3
import hashlib
import struct
import subprocess
import sys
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


class QaComparison(test_own_change.Repository):
    def since(self, head, base=None):
        return own_change.since(self.ws, 'W-1', self.seen, head, *([base] if base else []))

    def not_equal(self, head, base=None):
        try:
            self.assertTrue(self.since(head, base).files)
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

    def test_a_moved_main_shows_no_equal_change_where_the_code_host_gives_the_base(self):
        main, side, head = self.side_taken_in()
        self.assertEqual(self.since(head).files, ['other.py'])
        self.git('reset', '-q', '--hard', side, on=self.code)
        self.not_equal(head, main)
        self.assertEqual(self.since(head).files, [])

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

    def test_the_base_of_the_code_host_changes_nothing_for_an_ordinary_change(self):
        self.main_moves()
        head, main = self.git('rev-parse', 'HEAD'), self.git('rev-parse', 'main')
        self.assertEqual(self.since(head, main).files, [])
        self.assertEqual(self.since(head, 'c' * 40).files, [])
        with self.assertRaisesRegex(own_change.Unread, 'fetch'):
            own_change.since(self.ws, 'W-1', self.seen, head, 'c' * 40, True)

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
        self.assertIn('could not compare', self.cmd('confirm', 'W-1'))
        self.refused('could not compare')

    def test_a_commit_graph_that_names_another_tree_hides_nothing(self):
        head = self.commit({'AGENTS.md': 'x\n'})
        swap_graph(self.tree, head, like(self.tree, head, 'tree ' + self.name('HEAD~1^{tree}')))
        self.tells('AGENTS.md', head)

    def test_a_swapped_tree_of_main_gives_a_data_path_no_match(self):
        self.commit({'jobs/a.py': 'x\n'})
        swap_loose(self.tree, self.name(f'{self.base}^{{tree}}'), self.name('HEAD^{tree}'))
        said = merge_grant.unmatched(self.ws, 'W-1', 'code', {'scope': ['code'], 'data': ['jobs/']})
        self.assertIn('jobs/ matches no file', ' '.join(said))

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
