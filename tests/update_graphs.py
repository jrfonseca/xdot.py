#!/usr/bin/env python3
#
# Copyright 2026 Jose Fonseca
#
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU Lesser General Public License as published
# by the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Lesser General Public License for more details.
#
# You should have received a copy of the GNU Lesser General Public License
# along with this program.  If not, see <http://www.gnu.org/licenses/>.
#

"""Update tests/graphs/ from a Graphviz source tree.

    git -C ../graphviz pull
    tests/update_graphs.py ../graphviz

Copies new and changed graphs, except those in SKIP.  Graphs that Graphviz no
longer has are listed but kept.  Use --dry-run to only see what would change.

Afterwards, run ./test.sh.  If a new graph is unsuitable, for example because it
takes too long, delete it and add it to SKIP with the reason.
"""

import argparse
import fnmatch
import os
import subprocess
import sys

DEST = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'graphs')

# File name patterns of graphs that are not copied, and why.
SKIP = {
    'ps.gv': 'needs PostScript shapes',
    'pslib.gv': 'needs PostScript shapes',
    'ps_user_shapes.gv': 'needs PostScript shapes',
    'inv_*.gv': 'tests image search paths, needs a special setup',
    'nul_*.gv': 'tests image search paths, needs a special setup',
    'val_*.gv': 'tests image search paths, needs a special setup',
    'b15.gv': 'crashes dot in Ubuntu 22.04 and 24.04 (Graphviz issue 827)',
    'b100.gv': 'takes about 30 seconds to lay out',
    'b104.gv': 'same as b100.gv',
}


def skip_reason(name):
    for pattern, reason in SKIP.items():
        if fnmatch.fnmatchcase(name, pattern):
            return reason
    return None


def adapt(content):
    """Adapt a graph to our tests, which run from the top directory."""
    return content.replace(b'"graphs/', b'"tests/graphs/')


def read(path):
    try:
        with open(path, 'rb') as fp:
            return fp.read()
    except FileNotFoundError:
        return None


def revision(tree):
    try:
        out = subprocess.run(
            ['git', '-C', tree, 'describe', '--always', '--dirty'],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return 'unknown revision'
    return out.stdout.decode().strip()


def list_graphs(directory):
    return sorted(name for name in os.listdir(directory) if name.endswith('.gv'))


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument('graphviz', help='Graphviz source tree')
    parser.add_argument(
        '--dry-run', '-n', action='store_true', help="don't write anything"
    )
    args = parser.parse_args()

    source = os.path.join(args.graphviz, 'tests', 'graphs')
    if not os.path.isdir(source):
        parser.error('%s is not a directory' % source)

    upstream = list_graphs(source)
    counts = dict.fromkeys(('added', 'updated', 'unchanged', 'skipped'), 0)
    for name in upstream:
        reason = skip_reason(name)
        if reason:
            counts['skipped'] += 1
            sys.stdout.write('skipped  %s: %s\n' % (name, reason))
            continue
        new = adapt(read(os.path.join(source, name)))
        path = os.path.join(DEST, name)
        old = read(path)
        if old == new:
            counts['unchanged'] += 1
            continue
        status = 'added' if old is None else 'updated'
        counts[status] += 1
        sys.stdout.write('%-8s %s\n' % (status, name))
        if not args.dry_run:
            with open(path, 'wb') as fp:
                fp.write(new)

    for name in sorted(set(list_graphs(DEST)) - set(upstream)):
        sys.stdout.write('kept     %s: not in Graphviz\n' % name)

    sys.stdout.write(
        '%s, from Graphviz %s%s\n'
        % (
            ', '.join('%u %s' % (count, status) for status, count in counts.items()),
            revision(args.graphviz),
            ' (dry run)' if args.dry_run else '',
        )
    )
    return 0


if __name__ == '__main__':
    sys.exit(main())
