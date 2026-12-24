#!/usr/bin/env python3
from common import config
from untrusted import shown

RANKS = ('critical', 'high', 'medium', 'low')
GOALS = ('security', 'quality', 'velocity')


def word(label):
    return str(label).strip().strip('"\'').casefold()


def table(ws, shipped=None):
    # a part's own mapping wins for its own labels, so a team's file cannot bury one
    team = config(ws).get('severity') if ws else None
    pairs = [*(team.items() if isinstance(team, dict) else ()), *(shipped or {}).items()]
    return {word(k): word(v) for k, v in pairs}


def rank(label, table, unranked):
    w = word(label)
    r = w if w in RANKS else table.get(w)
    if r in RANKS:
        return RANKS.index(r)
    # unknown never passes
    unranked.add(w)
    return 0


def key(label, goal, table, unranked):
    # a goal off the order sorts with security: unknown never passes
    return rank(label, table, unranked), GOALS.index(goal) if goal in GOALS else 0


def unmapped(label):
    return (f'severity "{shown(label, 20)}" maps to no rank, so it ranked critical; if it is the team\'s own word, map it under '
            'severity: in the workspace settings')
