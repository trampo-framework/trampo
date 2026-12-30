#!/usr/bin/env python3
import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import agent  # noqa: E402
import common  # noqa: E402
import hooks  # noqa: E402
import run  # noqa: E402

AGENTS = {'card': 'kind: card\nassignee: Card Bot\n', 'watch': 'kind: monitor\nassignee: Watch Bot\nwatches:\n  - card\n'}
STARTS_OR_STOPS = (
    ('Bash', {'command': 'python3 -B core/scripts/agent.py --ws . pause card'}),
    ('Bash', {'command': 'python3 core/scripts/agent.py --ws=. resume card'}),
    ('Bash', {'command': 'cd /w && python3 -B /x/core/scripts/agent.py --ws /w run card'}),
    ('Bash', {'command': 'python3 -B core/scripts/agent.py monitor watch'}),
    ('Bash', {'command': 'nohup modules/mode-agents/loop/agent-loop.sh /w run card &'}),
    ('Bash', {'command': "sh -c 'python3 agent.py --ws . pause watch'"}),
    ('Bash', {'command': 'python3 -B core/scripts/agent.py --ws . pause --all'}),
    ('Bash', {'command': 'python3 -B core/scripts/agent.py --ws . resume --all'}),
    ('Bash', {'command': 'launchctl bootout gui/501/org.example.card'}),
    ('Bash', {'command': 'launchctl load -w ~/Library/LaunchAgents/org.example.card.plist'}),
    ('Bash', {'command': 'systemctl --user stop agent-card.timer'}),
    ('Bash', {'command': 'systemctl --user enable --now agent-card.timer'}),
    ('Bash', {'command': 'crontab -r'}),
    ('Bash', {'command': 'crontab sessions/W-1/cron.txt'}),
    ('Bash', {'command': 'schtasks /Delete /TN card /F'}),
    ('Bash', {'command': 'cp card.plist ~/Library/LaunchAgents/org.example.card.plist'}),
    ('Write', {'file_path': '~/.config/systemd/user/agent-card.timer', 'content': 'x'}),
    ('Write', {'file_path': '~/Library/LaunchAgents/org.example.card.plist', 'content': 'x'}),
)
WIDER = (
    ('Bash', {'command': "bash -lc 'python3 agent.py --ws . pause card'"}),
    ('Bash', {'command': 'sudo -u bot python3 /x/agent.py pause card'}),
    ('Bash', {'command': 'doas python3 agent.py resume card'}),
    ('Bash', {'command': 'echo card | xargs -I{} python3 agent.py pause {}'}),
    ('Bash', {'command': 'env PATH=/bin python3 -X dev core/scripts/agent.py pause card'}),
    ('Bash', {'command': 'pkill -f agent-loop.sh'}),
    ('Bash', {'command': "kill $(pgrep -f 'agent.py run watch')"}),
    ('Bash', {'command': 'systemd-run --user --on-calendar=hourly python3 /x/agent.py run card'}),
    ('Bash', {'command': "echo 'python3 agent.py run card' | at now + 1 minute"}),
    ('Bash', {'command': 'batch <<< "modules/mode-agents/loop/agent-loop.sh /w run card"'}),
    ('Bash', {'command': "echo 'python3 agent.py --ws . last card' | at now + 1 minute"}),
    ('Bash', {'command': 'systemd-run --user --on-calendar=hourly python3 agent.py --ws . last card'}),
    ('Bash', {'command': 'python3 agent.py --ws . "$VERB" card'}),
    ('Write', {'file_path': '~/.local/share/systemd/user/agent-card.service', 'content': 'x'}),
    ('Write', {'file_path': '/etc/systemd/user/agent-card.timer', 'content': 'x'}),
    ('Write', {'file_path': '/Library/LaunchDaemons/org.example.card.plist', 'content': 'x'}),
)
WORKER_ONLY = (('Bash', {'command': 'claude --bg "carry on" --permission-mode bypassPermissions'}),)
EVERYDAY = (
    ('Bash', {'command': 'python3 -B core/scripts/agent.py --ws . last card'}),
    ('Bash', {'command': 'python3 -B core/scripts/agent.py --ws . handover card W-1'}),
    ('Bash', {'command': 'launchctl list'}),
    ('Bash', {'command': 'crontab -l'}),
    ('Bash', {'command': 'systemctl --user status agent-card.timer'}),
    ('Bash', {'command': 'grep -n pause core/scripts/agent.py'}),
    ('Bash', {'command': 'at -l'}),
    ('Bash', {'command': 'systemd-run --user --scope make test'}),
    ('Bash', {'command': 'kill 4242'}),
    ('Bash', {'command': "git commit -m 'Refuse `launchctl load x`'"}),
    ('Bash', {'command': "git commit -m '(claude --bg x) is refused'"}),
    ('Bash', {'command': """jq '.a | ("agent.py start a")' f"""}),
)
SAID = 'the agents monitor'
WORKER_REFUSED = f'{SAID}|its file tools write nothing'


class AgentLaunch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def workspace(self, who='Robin Vale', extra=''):
        ws = testenv.workspace(Path(self.tmp.name) / who.replace(' ', '-'), who=who, extra=extra)
        for name, text in AGENTS.items():
            (ws / 'agents').mkdir(exist_ok=True)
            (ws / 'agents' / f'{name}.yaml').write_text(text)
        return ws

    def env(self, **values):
        return mock.patch.dict(os.environ, values)

    def call(self, ws, tool, given, worker=False, mode=None):
        given = {k: v.replace('~', str(Path.home())) for k, v in given.items()}
        with self.env(**({'TRAMPO_WORKER': '1'} if worker else {})):
            return hooks.gate_why({'tool_name': tool, 'tool_input': given, 'cwd': str(ws), 'session_id': 's1',
                                   'permission_mode': mode or ('bypassPermissions' if worker else 'default')}) or ''

    def dispatched(self, ws):
        import reader
        tree, own = Path(self.tmp.name) / 'tree', Path(self.tmp.name) / 'own'
        tree.mkdir(exist_ok=True)
        own.mkdir(exist_ok=True)
        return {'run': run.settings(ws, 'W-1', tree).get('env', {}), 'read': reader.settings(ws, own).get('env', {})}

    def test_a_person_in_bypass_mode_may_start_and_stop_agents_and_schedule_them(self):
        ws = self.workspace()
        for tool, given in STARTS_OR_STOPS + WIDER + WORKER_ONLY:
            self.assertNotIn(SAID, self.call(ws, tool, given, mode='bypassPermissions'), given)
        for verb in ('pause', 'resume'):
            with contextlib.redirect_stderr(io.StringIO()) as said:
                agent.main(['--ws', str(ws), verb, 'card'])
            self.assertNotIn(SAID, said.getvalue(), verb)

    def test_every_dispatch_path_marks_its_worker_and_the_marked_worker_is_refused(self):
        ws = self.workspace()
        for path, env in self.dispatched(ws).items():
            self.assertTrue({'TRAMPO_WORKER', 'TRAMPO_READ_ONLY'} & set(env), path)
            with self.env(**env):
                for mode in ('bypassPermissions', 'dontAsk', 'default'):
                    self.assertIn(SAID, self.call(ws, *STARTS_OR_STOPS[0], mode=mode), (path, mode))
                with contextlib.redirect_stderr(io.StringIO()) as said:
                    self.assertEqual(agent.main(['--ws', str(ws), 'pause', 'watch']), 2, path)
                self.assertIn(SAID, said.getvalue())
                self.assertFalse(agent.mark(ws, 'watch', 'pause').exists(), path)
                with contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(agent.main(['--ws', str(ws), 'pause', '--all']), 2, path)
                self.assertEqual(run.workspace_pause(ws), '', path)

    def test_a_worker_cannot_start_stop_pause_or_schedule_an_agent(self):
        ws = self.workspace()
        for tool, given in STARTS_OR_STOPS + WORKER_ONLY:
            self.assertRegex(self.call(ws, tool, given, worker=True), WORKER_REFUSED, given)

    def test_an_agent_other_than_the_monitor_cannot_either(self):
        ws = self.workspace('Card Bot')
        for tool, given in STARTS_OR_STOPS:
            why = self.call(ws, tool, given)
            self.assertIn(SAID, why, given)
            self.assertIn('Card Bot', why)

    def test_the_wider_forms_are_refused_too_and_the_monitor_and_a_person_may_use_them(self):
        ws, mine = self.workspace(), self.workspace('Watch Bot')
        for tool, given in WIDER:
            self.assertRegex(self.call(ws, tool, given, worker=True), WORKER_REFUSED, given)
            self.assertNotIn(SAID, self.call(ws, tool, given), given)
            self.assertNotIn(SAID, self.call(mine, tool, given), given)

    def test_an_agent_clone_is_the_monitor_only_when_one_definition_proves_it(self):
        ws = self.workspace('Shared Bot')
        (ws / 'agents' / 'again.yaml').write_text('kind: monitor\nassignee: Shared Bot\n')
        (ws / 'agents' / 'other.yaml').write_text('kind: card\nassignee: Shared Bot\n')
        self.assertIn(SAID, self.call(ws, *STARTS_OR_STOPS[0]))
        broken = self.workspace('Card Bot')
        (broken / 'agents' / 'card.yaml').write_bytes(b'kind: monitor\nassignee: Card Bot\n\xff\n')
        self.assertIn(SAID, self.call(broken, *STARTS_OR_STOPS[0]))

    def test_the_launchers_variable_names_the_agent_whatever_the_clone_says(self):
        ws = self.workspace()
        for name in ('card', 'ghost'):
            with self.env(TRAMPO_AGENT=name):
                self.assertIn(SAID, self.call(ws, *STARTS_OR_STOPS[0]), name)
        with self.env(TRAMPO_AGENT='watch'):
            self.assertNotIn(SAID, self.call(ws, *STARTS_OR_STOPS[0], worker=True))

    def test_a_tick_gives_its_worker_the_agents_name_in_the_launchers_variable(self):
        ws = self.workspace()
        seen = []
        with mock.patch.object(agent, 'program', side_effect=lambda *a, env=None, now=None: seen.append(env) or (True, '')):
            agent.launch(ws, agent.spec(ws, 'card'), 'W-1')
            agent.launch(ws, agent.spec(ws, 'card'), 'W-2', brief='x')
        self.assertEqual([e.get('TRAMPO_AGENT') for e in seen], ['card', 'card'])

    def test_agent_py_itself_refuses_a_start_or_stop_from_another_agent_or_a_read_worker(self):
        ws = self.workspace()
        for env in ({'TRAMPO_AGENT': 'card'}, {'TRAMPO_READ_ONLY': str(ws)}):
            with self.env(**env), contextlib.redirect_stderr(io.StringIO()) as said:
                self.assertEqual(agent.main(['--ws', str(ws), 'pause', 'watch']), 2)
            self.assertIn(SAID, said.getvalue())
            self.assertFalse(agent.mark(ws, 'watch', 'pause').exists())
        with self.env(TRAMPO_AGENT='watch'):
            agent.main(['--ws', str(ws), 'pause', 'card'])
        self.assertTrue(agent.mark(ws, 'card', 'pause').exists())
        loop = HERE.parent.parent / 'modules' / 'mode-agents' / 'loop' / 'agent-loop.sh'
        ran = subprocess.run(['sh', str(loop), str(ws), 'run', 'card'], capture_output=True, text=True,
                             env={**os.environ, 'TRAMPO_AGENT': 'card', 'GIT_CONFIG_GLOBAL': '/dev/null'})
        self.assertNotEqual(ran.returncode, 0)
        self.assertIn(SAID, ran.stderr)

    def test_the_monitor_and_a_person_still_can(self):
        for who in ('Watch Bot', 'Robin Vale'):
            ws = self.workspace(who)
            for tool, given in STARTS_OR_STOPS:
                self.assertNotIn(SAID, self.call(ws, tool, given), (who, given))

    def test_everyday_agent_and_scheduler_reads_run_for_a_worker(self):
        ws = self.workspace()
        for tool, given in EVERYDAY:
            self.assertNotIn(SAID, self.call(ws, tool, given, worker=True), given)

    def test_log_mode_logs_and_lets_it_run_and_the_seed_blocks(self):
        ws = self.workspace(extra='hooks:\n  agent-launch: log\n')
        self.assertEqual(self.call(ws, *STARTS_OR_STOPS[0], worker=True), '')
        self.assertIn('"agent-launch"', (common.state_dir(ws) / 'hook-log.jsonl').read_text())
        seeds = common.parse_yaml((HERE.parent / 'seeds' / 'workspace.yaml').read_text())
        self.assertEqual(seeds['hooks']['agent-launch'], 'block')

    def test_a_dispatched_workers_sandbox_already_keeps_it_out_of_agent_state_and_the_timers(self):
        ws = self.workspace()
        tree = Path(self.tmp.name) / 'tree'
        tree.mkdir()
        writable = [Path(p).expanduser().resolve() for p in run.sandbox(ws, 'W-1', tree)['filesystem']['allowWrite']]
        held = [agent.kept(ws), Path.home() / 'Library' / 'LaunchAgents', Path.home() / '.config' / 'systemd' / 'user']
        for target in held:
            target = target.resolve()
            self.assertFalse([w for w in writable if target == w or w in target.parents], target)


if __name__ == '__main__':
    unittest.main()
