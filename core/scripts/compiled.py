#!/usr/bin/env python3
# loads before the check of the version, so it holds no newer syntax
import marshal
import os
import sys
from importlib.machinery import FileFinder, SourceFileLoader
from importlib.util import MAGIC_NUMBER, source_hash

CHECK_BYTES = 8
# many times the largest module, since this is read before any time limit runs
MOST_BYTES = 8 * 2 ** 20


def keep(path, data):
    # a torn write needs no guard: the check over the whole file finds it at the next read
    try:
        os.makedirs(os.path.dirname(path), 0o755, exist_ok=True)
        with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NONBLOCK, 0o644), 'wb') as f:
            f.write(data)
    except OSError:
        pass


class Loader(SourceFileLoader):
    def get_code(self, fullname):
        source = self.get_data(self.path)
        folder, name = os.path.split(self.path)
        # Python itself never opens this name, so a broken file can't stop another script
        path = os.path.join(folder, '__pycache__', '%s.%s.hooks.pyc' % (name[:-len('.py')], sys.implementation.cache_tag))
        # the real path, so that a session through a link and one without it share the file
        real = os.path.realpath(self.path)
        made_from = b'%s %d %s ' % (MAGIC_NUMBER, sys.flags.optimize, os.fsencode(real)) + source
        try:
            with open(os.open(path, os.O_RDONLY | os.O_NONBLOCK), 'rb') as f:
                check, body = f.read(CHECK_BYTES), f.read(MOST_BYTES)
            if check == source_hash(made_from + body):
                return marshal.loads(body)
        except (OSError, EOFError, ValueError, TypeError):
            pass
        code = self.source_to_code(source, real)
        body = marshal.dumps(code)
        keep(path, source_hash(made_from + body) + body)
        return code


def use(folder):
    sys.path_importer_cache[folder] = FileFinder(folder, (Loader, ['.py']))
