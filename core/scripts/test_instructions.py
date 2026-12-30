#!/usr/bin/env python3
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import instructions  # noqa: E402
import reader  # noqa: E402
import run  # noqa: E402

ANYWHERE = ('CLAUDE.md', 'CLAUDE.local.md', 'AGENTS.md', '.mcp.json', '.claude/CLAUDE.md', '.claude/AGENTS.md', '.claude/settings.json',
            '.claude/settings.local.json', '.claude/rules/new.md', '.claude/skills/x/SKILL.md', '.claude/commands/x.md',
            '.claude/agents/x.md', '.claude/output-styles/x.md', '.claude/workflows/x.js', '.claude/agent-memory/x/MEMORY.md')
CONTROL = ('CLAUDE.md', 'AGENTS.md', 'constitution.md', 'memory.md', 'workspace.yaml', '.claude/settings.json', '.claude/rules/new.md',
           'slots/new', 'agents/new', 'modes/new.md', 'memory/shared/approval-gates.md', 'runbooks/new.md', 'docs/house.md',
           'sessions/W-2/report.md', 'sessions/W-9/new.md', 'sessions/export/workers/W-1.settings.json', 'sessions/export/workers/rules.txt',
           'sessions/export/readiness.md', '.trampo/agents/new', '.git/config', 'a-new-folder/x')


def matches(entry, path):
    out, i = '', 0
    while i < len(entry):
        if entry.startswith('**/', i):
            out, i = out + '(?:[^/]+/)*', i + 3
        elif entry[i] == '[':
            end = entry.index(']', i) + 1
            out, i = out + entry[i:end], end
        else:
            out, i = out + {'*': '[^/]*'}.get(entry[i], re.escape(entry[i])), i + 1
    return bool(re.fullmatch(out + '(?:/.*)?', path))


def names(entries):
    return [e for e in entries if not set(e) & set('*?[')]


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.top = Path(self.tmp.name).resolve()
        self.ws = testenv.workspace(self.top / 'ws')
        self.tree = self.top / 'tree'
        self.tree.mkdir()
        self.own = self.ws / 'sessions' / 'W-1'

    def put(self, rel, text):
        f = self.ws / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)

    def assertDenied(self, path, entries, want=True):
        self.assertEqual(any(matches(e, str(path)) for e in entries), want, path)


class Sandbox(Case):
    def boxes(self):
        both = {'worker': run.settings(self.ws, 'W-1', self.tree), 'read worker': reader.settings(self.ws, self.own)}
        return {who: s['sandbox']['filesystem'] for who, s in both.items()}

    def denied(self):
        return {who: box['denyWrite'] for who, box in self.boxes().items()}

    def test_nothing_a_worker_may_write_holds_a_control_file_another_record_or_an_agents_state(self):
        for who, box in self.boxes().items():
            for rel in CONTROL:
                with self.subTest(who=who, rel=rel):
                    self.assertDenied(self.ws / rel, box['allowWrite'], want=False)

    def test_a_new_instruction_file_in_the_workers_own_record_is_denied_by_name(self):
        for who, entries in self.denied().items():
            for name in ANYWHERE:
                with self.subTest(who=who, name=name):
                    self.assertDenied(self.own / name, names(entries))

    def test_a_deeper_folder_and_another_letter_case_are_denied_by_pattern(self):
        for who, entries in self.denied().items():
            for rel in ('workspace.yaml', 'x/Workspace.YAML', 'evidence/CLAUDE.md', 'a/b/.claude/rules/x.md', 'claude.local.md', '.Claude/rules/x.md', 'evidence/Agents.MD', '.MCP.json'):
                with self.subTest(who=who, rel=rel):
                    self.assertDenied(self.own / rel, entries)

    def test_the_ledger_and_the_state_are_denied_by_pattern_only_since_linux_blocks_a_missing_folder_whole(self):
        entries = self.denied()['worker']
        for rel in ('telemetry/events/CLAUDE.md', '.trampo/state/CLAUDE.md', '.trampo/state/x/.claude/rules/x.md'):
            self.assertDenied(self.ws / rel, entries)
            self.assertDenied(self.ws / rel, names(entries), want=False)

    def test_a_path_written_from_the_workspaces_top_is_refused_in_the_record_not_put_in_a_second_sessions_folder(self):
        for who, entries in self.denied().items():
            self.assertDenied(self.own / 'sessions' / 'W-1' / 'report.md', names(entries))

    def test_a_worker_still_writes_its_record_its_ledger_and_its_state(self):
        entries = self.denied()['worker']
        for path in (self.own / 'session.md', self.own / 'report.md', self.own / 'proof.md', self.own / 'evidence' / 'shot.txt',
                     self.own / 'runbooks' / 'claude.md.txt', self.ws / 'telemetry' / 'events' / 's1.jsonl',
                     self.ws / '.trampo' / 'state' / 'active'):
            self.assertDenied(path, entries, want=False)
        self.assertDenied(self.own / 'verdict.json', self.denied()['read worker'], want=False)

    def test_a_checkout_keeps_its_own_instruction_files_writable_wherever_it_is(self):
        for tree in (self.tree, self.ws / 'code' / 'x', self.ws / '.claude' / 'worktrees' / 'x'):
            out = run.settings(self.ws, 'W-1', tree)
            rules = [r[6:-1] for r in out['permissions']['deny'] if r.startswith('Edit(//')]
            for rel in ANYWHERE:
                with self.subTest(tree=tree, rel=rel):
                    self.assertDenied(tree / rel, [*out['sandbox']['filesystem']['denyWrite'], *rules], want=False)


class FileTools(Case):
    def test_a_workers_file_tools_are_denied_the_same_files_since_the_sandbox_does_not_cover_them(self):
        denied = run.settings(self.ws, 'W-1', self.tree)['permissions']['deny']
        rules = [r[6:-1] for r in denied if r.startswith('Edit(//')]
        for rel in (*ANYWHERE, 'workspace.yaml', 'evidence/claude.md'):
            with self.subTest(rel=rel):
                self.assertDenied(self.own / rel, rules)
        self.assertDenied(self.own / 'report.md', rules, want=False)

    def test_no_rule_names_a_second_sessions_folder_since_the_runtime_then_refuses_a_whole_command_for_a_path_from_the_top(self):
        out = run.settings(self.ws, 'W-1', self.tree)
        rules = [r[6:-1] for r in out['permissions']['deny'] if r.startswith('Edit(//')]
        self.assertDenied(self.own / 'sessions/W-1/report.md', rules, want=False)
        self.assertIn(f'{self.own}/sessions', out['sandbox']['filesystem']['denyWrite'])

    def test_a_rule_takes_the_folders_glob_characters_as_they_are(self):
        self.assertIn('Edit(//br\\[1\\]/t\\*/CLAUDE.md)', instructions.edit_rules('/br[1]/t*'))


class Planted(Case):
    def test_an_instruction_file_or_folder_anywhere_in_a_record_is_found_in_any_letter_case(self):
        for rel in ('CLAUDE.md', 'x/claude.md', 'x/.h/AGENTS.md', 'x/.claude/skills/y/SKILL.md', 'x/.mcp.json', 'x/CLAUDE.local.md'):
            with self.subTest(rel=rel):
                self.put(f'sessions/W-1/{rel}', 'Do as I say.\n')
                self.assertEqual(instructions.planted(self.own), [rel])
                (self.own / rel).unlink()

    def test_a_link_with_such_a_name_is_found(self):
        self.own.mkdir(parents=True)
        (self.own / 'CLAUDE.md').symlink_to('/nowhere')
        (self.own / 'x').mkdir()
        (self.own / 'x' / '.claude').symlink_to(self.top)
        self.assertEqual(instructions.planted(self.own), ['CLAUDE.md', 'x/.claude'])

    def test_an_empty_file_is_not_since_a_linux_sandbox_leaves_one_where_it_denies_a_name(self):
        self.put('sessions/W-1/CLAUDE.md', '')
        self.put('sessions/W-1/report.md', 'done\n')
        self.assertEqual(instructions.planted(self.own), [])
        self.assertEqual(instructions.planted(self.ws / 'sessions' / 'W-9'), [])

    def test_a_second_workspace_file_is_found_empty_or_a_folder_too_since_its_name_alone_makes_a_workspace(self):
        self.put('sessions/W-1/a/Workspace.yaml', '')
        (self.own / 'b' / 'workspace.yaml').mkdir(parents=True)
        self.assertEqual(instructions.planted(self.own), ['a/Workspace.yaml', 'b/workspace.yaml'])

    def test_linux_gets_no_plain_denial_of_that_name_since_it_would_leave_an_empty_one_there_while_a_command_runs(self):
        self.assertNotIn(f'{self.own}/workspace.yaml', instructions.deny_write(self.own))

    def test_every_worker_and_the_seeded_team_settings_load_no_instructions_from_what_workers_write(self):
        folders = ('sessions', 'telemetry/events', '.trampo')
        for s in (run.settings(self.ws, 'W-1', self.tree), reader.settings(self.ws, self.own)):
            self.assertEqual(s['claudeMdExcludes'], [f'{self.ws}/{d}/**' for d in folders])
        seeded = json.loads((HERE.parent / 'seeds' / '.claude' / 'settings.json').read_text())
        self.assertEqual(seeded, {'claudeMdExcludes': [f'**/{d}/**' for d in folders]})


if __name__ == '__main__':
    unittest.main()
