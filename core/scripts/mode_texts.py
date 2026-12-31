#!/usr/bin/env python3
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent


def ours():
    return {f.name: f for f in sorted(ROOT.glob('modules/*/modes/*.md'), key=lambda f: f.name)}
