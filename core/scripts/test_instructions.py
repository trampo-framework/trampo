#!/usr/bin/env python3
"""A worker and a read worker cannot change what a later session of the workspace loads as its instructions."""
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
AT_THE_TOP = ('constitution.md', 'memory.md', 'memory/shared/approval-gates.md')


def matches(entry, path):
    """Whether a deny entry, a name or a pattern, covers the path or a folder above it."""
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
    """The entries Linux enforces: a write denial there is a plain path."""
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
    def denied(self):
        both = {'worker': run.settings(self.ws, 'W-1', self.tree), 'read worker': reader.settings(self.ws, self.own)}
        return {who: s['sandbox']['filesystem']['denyWrite'] for who, s in both.items()}

    def test_every_instruction_file_of_the_workspace_is_denied_by_name_so_linux_holds_it_too(self):
        for who, entries in self.denied().items():
            for rel in (*ANYWHERE, *AT_THE_TOP):
                with self.subTest(who=who, rel=rel):
                    self.assertDenied(self.ws / rel, names(entries))

    def test_a_new_instruction_file_in_the_workers_own_record_is_denied_by_name(self):
        for who, entries in self.denied().items():
            for name in ANYWHERE:
                with self.subTest(who=who, name=name):
                    self.assertDenied(self.own / name, names(entries))

    def test_the_ledger_folder_holds_no_named_denial_since_linux_blocks_a_missing_folder_whole(self):
        entries = self.denied()['worker']
        self.assertEqual([e for e in names(entries) if e.startswith(f'{self.ws}/telemetry')], [])
        self.assertDenied(self.ws / 'telemetry' / 'events' / 'CLAUDE.md', entries)

    def test_a_deeper_folder_and_another_letter_case_are_denied_by_pattern(self):
        for who, entries in self.denied().items():
            for rel in ('sessions/W-1/evidence/CLAUDE.md', 'sessions/W-1/a/b/.claude/rules/x.md', 'claude.local.md', '.Claude/rules/x.md',
                        'sessions/W-1/evidence/Agents.MD', 'Constitution.md', '.MCP.json'):
                with self.subTest(who=who, rel=rel):
                    self.assertDenied(self.ws / rel, entries)

    def test_a_worker_still_writes_its_record_its_ledger_its_state_and_its_own_checkout(self):
        entries = self.denied()['worker']
        for path in (self.own / 'session.md', self.own / 'report.md', self.own / 'proof.md', self.own / 'evidence' / 'shot.txt',
                     self.own / 'runbooks' / 'claude.md.txt', self.ws / 'telemetry' / 'events' / 's1.jsonl',
                     self.ws / '.trampo' / 'state' / 'active', self.tree / 'CLAUDE.md', self.tree / '.claude' / 'rules' / 'x.md'):
            self.assertDenied(path, entries, want=False)
        self.assertDenied(self.own / 'verdict.json', self.denied()['read worker'], want=False)

    def test_what_the_teams_own_instructions_import_is_denied_whether_or_not_it_is_there_yet(self):
        self.put('CLAUDE.md', '@AGENTS.md\n@docs/house.md\n')
        self.put('docs/house.md', 'See @more.md first\n')
        self.put('.claude/rules/team.md', '@../../docs/scoped.md\n')
        for who, entries in self.denied().items():
            for rel in ('docs/house.md', 'docs/more.md', 'docs/scoped.md'):
                with self.subTest(who=who, rel=rel):
                    self.assertDenied(self.ws / rel, names(entries))

    def test_an_import_that_names_a_folder_a_pattern_or_a_place_outside_denies_nothing(self):
        plain = self.denied()
        self.own.mkdir(parents=True)
        self.put('CLAUDE.md', '@. @sessions @sessions/W-1/ @* @~/notes.md @../other.md @/etc/hosts\n')
        self.assertEqual(self.denied(), plain)

    def test_a_checkout_inside_the_workspaces_own_claude_folder_is_refused(self):
        tree = self.ws / '.claude' / 'worktrees' / 'x'
        tree.mkdir(parents=True)
        with self.assertRaises(run.Refused) as said:
            run.sandbox(self.ws, 'W-1', tree)
        self.assertIn('.claude', str(said.exception))


class FileTools(Case):
    def test_a_workers_file_tools_are_denied_the_same_files_since_the_sandbox_does_not_cover_them(self):
        self.put('CLAUDE.md', '@docs/house.md\n')
        denied = run.settings(self.ws, 'W-1', self.tree)['permissions']['deny']
        rules = [r[6:-1] for r in denied if r.startswith('Edit(//')]
        for rel in (*ANYWHERE, *AT_THE_TOP, 'docs/house.md', 'sessions/W-1/evidence/claude.md'):
            with self.subTest(rel=rel):
                self.assertDenied(self.ws / rel, rules)
        self.assertDenied(self.own / 'report.md', rules, want=False)

    def test_a_rule_takes_the_workspaces_glob_characters_as_they_are(self):
        self.assertIn('Edit(//br\\[1\\]/t\\*/constitution.md)', instructions.edit_rules('/br[1]/t*'))


if __name__ == '__main__':
    unittest.main()
