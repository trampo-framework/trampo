#!/usr/bin/env python3
# an older Python runs this file and all that loads before it, so none of them may use newer syntax
import json
import os
import sys

LINE = 'Trampo needs Python 3.12 or later; this is %d.%d.%d at %s' % (*sys.version_info[:3], sys.executable)
HOOKS_LOAD = (3, 11)


def tell_once():
    # at a typed prompt, since a resumed session does not run the start step
    import hashlib
    import tempfile
    try:
        session = hashlib.sha256(json.load(sys.stdin)['session_id'].encode()).hexdigest()[:16]
        open(os.path.join(tempfile.gettempdir(), 'trampo-python-' + session), 'x').close()
    except FileExistsError:
        return
    except Exception:
        pass
    print(json.dumps({'systemMessage': LINE + '. Until that is fixed the hooks check nothing: no gate asks, no secret file is guarded.'}))


if sys.version_info < (3, 12):
    started = os.path.basename(sys.argv[0])
    if started == 'prepare-commit-msg':
        print(LINE, file=sys.stderr)
    elif started != 'hooks.py':
        sys.exit(LINE)
    elif sys.version_info < HOOKS_LOAD:
        if sys.argv[1:2] == ['touch']:
            tell_once()
        sys.exit(0)
