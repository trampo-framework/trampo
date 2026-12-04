#!/usr/bin/env python3
"""One ordered scale every finding ranks on, whatever words its source uses: critical, high, medium, low. A team maps
its own labels once under `severity:` in workspace.yaml; a part's shipped mapping wins for its own labels, so a team's
file cannot bury one. Unknown never passes: an unmapped label ranks critical. The goal order only breaks ties."""
from common import config
from untrusted import shown

RANKS = ('critical', 'high', 'medium', 'low')
GOALS = ('security', 'quality', 'velocity')


def word(label):
    return str(label).strip().strip('"\'').casefold()


def table(ws, shipped=None):
    """{label: rank word}, the team's mapping with the part's `shipped` one over it."""
    team = config(ws).get('severity') if ws else None
    pairs = [*(team.items() if isinstance(team, dict) else ()), *(shipped or {}).items()]
    return {word(k): word(v) for k, v in pairs}


def rank(label, table, unranked):
    """Where label stands on RANKS, 0 the worst. A label mapped to no rank ranks critical and goes into unranked, for the
    caller to tell a person once."""
    w = word(label)
    r = w if w in RANKS else table.get(w)
    if r in RANKS:
        return RANKS.index(r)
    unranked.add(w)
    return 0


def key(label, goal, table, unranked):
    """A sort key, worst first. A goal off the order sorts with security: unknown never passes."""
    return rank(label, table, unranked), GOALS.index(goal) if goal in GOALS else 0


def unmapped(label):
    """The one line a person is told of a label that maps to no rank."""
    return (f'severity "{shown(label, 20)}" maps to no rank, so it ranked critical; if it is the team\'s own word, map it under '
            'severity: in workspace.yaml')
