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

"""Rendering regression check: base commit vs code under test.

Renders the same input graphs with two versions of xdot, in the same
environment, and compares the images pixel by pixel.  Nothing is stored in
git; see docs/rendering-tests.md for the rationale.

Typical use, from the repository root:

    tests/pixel_regression.py run                 # merge-base with origin/main vs working tree
    tests/pixel_regression.py run --base 1.5      # any commit-ish
    tests/pixel_regression.py run --base HEAD~3 --head HEAD tests/issue_94.dot

The base (and --head, if given) is checked out into a detached git worktree
under build/pixel/worktrees/.  Renders of commits are cached under
build/pixel/renders/.  The report goes to build/pixel/report/index.html.

The `render` and `compare` subcommands are the building blocks `run` uses.
"""

import argparse
import glob
import hashlib
import html
import json
import math
import multiprocessing
import multiprocessing.pool
import os
import shutil
import struct
import subprocess
import sys

SCRIPT = os.path.abspath(__file__)
REPO = os.path.dirname(os.path.dirname(SCRIPT))
BUILD = os.path.join(REPO, 'build', 'pixel')

DEFAULT_INPUTS = ['tests/*.dot', 'tests/*.gv', 'tests/graphs/*.gv']

# Bump when the rendering below changes, to invalidate cached renders.
RENDER_VERSION = 2

# Larger images are scaled down.  They take 4 bytes per pixel, and pycairo can't
# access images of 2 GiB or more.
MAX_PIXELS = 100 * 1000 * 1000

# Seconds allowed for drawing one graph with Graphviz for the report.
GRAPHVIZ_TIMEOUT = 120

# Override the attributes that Graphviz applies when it draws, and that xdot
# ignores, so that the images are comparable.  They win over what the graph sets.
# - Not overridden: margin, because clusters inherit it and it changes the layout.
# - With ratio, size affects the layout too, see render_graphviz_like.
GRAPHVIZ_OPTIONS = [
    '-Gpad=0',
    '-Grotate=0',  # also wins over landscape and orientation
    '-Gviewport=',
]
GRAPHVIZ_DPI = 96.0  # like render_one; also wins over resolution

# Per-channel difference shown between xdot's and Graphviz's images.  Lower
# values mark rounding differences too.
GRAPHVIZ_THRESHOLD = 16


def output_name(path):
    """PNG file name for an input path, unique across directories."""
    return path.replace(os.sep, '__') + '.png'


def dot_version():
    try:
        out = subprocess.run(
            ['dot', '-V'], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=True
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        return 'unknown (%s)' % exc
    return out.stdout.decode(errors='replace').strip()


#
# render
#


def render_one(job):
    """Render one graph to PNG.  Runs in a worker process.

    Only uses DotWidget.set_dotcode and Graph.draw, which have been stable
    for years, so that it works with old commits too.  The drawing mirrors
    tests/test_graphs.py, but deliberately doesn't import it."""

    path, out_path = job

    import gi

    gi.require_version('Gtk', '3.0')
    import cairo
    from gi.repository import Gtk  # noqa: F401

    from xdot.ui import DotWidget

    errors = []

    widget = DotWidget()
    widget.connect('error', lambda w, message: errors.append(message))
    try:
        with open(path, 'rb') as fp:
            dotcode = fp.read()
        if not widget.set_dotcode(dotcode):
            return path, False, '\n'.join(errors) or 'set_dotcode failed'

        graph = widget.graph

        # Scale to give 96 dpi instead of 72 dpi
        dpi = 96.0
        scale = dpi / 72.0
        w = int(graph.width * scale)
        h = int(graph.height * scale)

        CAIRO_XMAX = 32767
        CAIRO_YMAX = 32767
        if w >= CAIRO_XMAX:
            w = CAIRO_XMAX
            scale = w / graph.width
            h = int(graph.height * scale)
        if h >= CAIRO_YMAX:
            h = CAIRO_YMAX
            scale = h / graph.height
            w = int(graph.width * scale)
        if w * h > MAX_PIXELS:
            scale *= math.sqrt(MAX_PIXELS / (w * h))
            w = int(graph.width * scale)
            h = int(graph.height * scale)
        w = max(w, 1)
        h = max(h, 1)

        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
        cr = cairo.Context(surface)
        cr.set_source_rgba(1.0, 1.0, 1.0, 1.0)
        cr.paint()
        cr.scale(scale, scale)
        graph.draw(cr, highlight_items=None)
        surface.write_to_png(out_path)
    # The parser exits on unknown opcodes, and a pool never recovers the job of a
    # worker that exits
    except (Exception, SystemExit) as exc:  # noqa: BLE001 (any failure is reported per graph)
        return path, False, '%s: %s' % (type(exc).__name__, exc)
    finally:
        widget.destroy()

    return path, True, None


def cmd_render(args):
    import xdot

    os.makedirs(args.out, exist_ok=True)

    jobs = [(path, os.path.join(args.out, output_name(path))) for path in args.files]

    results = {}
    with multiprocessing.Pool(args.jobs or None) as pool:
        for path, ok, error in pool.imap_unordered(render_one, jobs):
            name = output_name(path)
            results[path] = {'png': name, 'ok': ok, 'error': error}
            if not ok:
                sys.stderr.write('%s: render failed: %s\n' % (path, error))

    manifest = {
        'render_version': RENDER_VERSION,
        'xdot': os.path.dirname(os.path.abspath(xdot.__file__)),
        'commit': args.commit,
        'dot': dot_version(),
        'inputs': inputs_digest(args.files),
        'results': results,
    }
    with open(os.path.join(args.out, 'manifest.json'), 'w') as fp:
        json.dump(manifest, fp, indent=2, sort_keys=True)

    failed = sum(not r['ok'] for r in results.values())
    sys.stdout.write(
        'rendered %u graphs (%u failed) with %s\n'
        % (len(results), failed, manifest['xdot'])
    )
    return 0


#
# compare
#


def load_png(path):
    """Return a (height, width, 4) uint8 array of the image's pixels."""
    import cairo
    import numpy

    surface = cairo.ImageSurface.create_from_png(path)
    w, h, stride = surface.get_width(), surface.get_height(), surface.get_stride()
    data = numpy.frombuffer(surface.get_data(), dtype=numpy.uint8)
    return data.reshape(h, stride)[:, : w * 4].reshape(h, w, 4).copy()


def save_png(path, pixels):
    import cairo
    import numpy

    h, w, _ = pixels.shape
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    stride = surface.get_stride()
    buf = numpy.ndarray((h, stride), dtype=numpy.uint8, buffer=surface.get_data())
    buf[:, : w * 4] = pixels.reshape(h, w * 4)
    surface.mark_dirty()
    surface.write_to_png(path)


def diff_image(base, mask):
    """Changed pixels in red over a faded copy of the base image."""
    import numpy

    out = (base.astype(numpy.uint16) // 4 + 191).astype(numpy.uint8)
    # Cairo's ARGB32 is BGRA in memory on little-endian machines
    red = numpy.array([0, 0, 255, 255], dtype=numpy.uint8)
    if sys.byteorder == 'big':
        red = red[::-1]
    out[mask] = red
    return out


def compare_images(base_path, head_path, threshold):
    """Return (number of differing pixels, mask or None, reason)."""
    import numpy

    base = load_png(base_path)
    head = load_png(head_path)
    if base.shape != head.shape:
        return (
            -1,
            None,
            'size %ux%u -> %ux%u'
            % (base.shape[1], base.shape[0], head.shape[1], head.shape[0]),
        )
    delta = numpy.abs(base.astype(numpy.int16) - head.astype(numpy.int16))
    mask = delta.max(axis=2) > threshold
    return int(mask.sum()), mask, None


def render_graphviz(path, out_path, dpi=GRAPHVIZ_DPI, keep_size=False):
    """Draw a graph with Graphviz itself, for the report only.

    Returns None or an error message."""

    cmd = ['dot'] + GRAPHVIZ_OPTIONS + ['-Gdpi=%.6f' % dpi]
    if not keep_size:
        cmd.append('-Gsize=')
    cmd += ['-Tpng', '-o', out_path, path]
    try:
        # Input paths are relative to the repository root, see render_tree
        proc = subprocess.run(
            cmd,
            cwd=REPO,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            timeout=GRAPHVIZ_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return str(exc)
    # A non-zero status can still come with a usable image
    if proc.returncode >= 0 and os.path.exists(out_path) and os.path.getsize(out_path):
        return None
    message = proc.stderr.decode(errors='replace').strip()
    return message or 'no image, dot exited with status %d' % proc.returncode


def png_size(path):
    """Return the (width, height) of a PNG file."""
    with open(path, 'rb') as fp:
        header = fp.read(24)
    return struct.unpack('>II', header[16:24])


def similar_size(a, b):
    """Whether sizes only differ by rounding, which Graphviz does differently."""
    return abs(a[0] - b[0]) <= 2 and abs(a[1] - b[1]) <= 2


def render_graphviz_like(job):
    """Draw a graph with Graphviz, at the size of xdot's image if possible.

    Returns None or an error message."""

    path, head_path, out_path = job
    error = render_graphviz(path, out_path)
    if error:
        return error
    head_size = png_size(head_path)
    if similar_size(png_size(out_path), head_size):
        return None

    # The layout depends on size when the graph sets ratio.  Keep size, and undo
    # its scaling through the resolution instead.
    retry_path = out_path + '.retry.png'
    error = render_graphviz(path, retry_path, keep_size=True)
    if not error:
        dpi = GRAPHVIZ_DPI * max(head_size) / max(png_size(retry_path))
        error = render_graphviz(path, retry_path, dpi=dpi, keep_size=True)
    if not error and similar_size(png_size(retry_path), head_size):
        os.replace(retry_path, out_path)
    elif os.path.exists(retry_path):
        os.remove(retry_path)
    return None


def over_white(pixels):
    """Composite premultiplied pixels over white, as render_one does."""
    import numpy

    alpha = pixels[..., 3 if sys.byteorder == 'little' else 0]
    out = pixels.astype(numpy.uint16) + (255 - alpha[..., None].astype(numpy.uint16))
    return numpy.minimum(out, 255).astype(numpy.uint8)


def graphviz_diff(head_path, graphviz_path, out_path):
    """Write the diff between xdot's and Graphviz's images.

    Returns None or the reason why there is no diff."""
    import numpy

    head = load_png(head_path)
    graphviz = over_white(load_png(graphviz_path))
    (hh, hw), (gh, gw) = head.shape[:2], graphviz.shape[:2]
    if not similar_size((hw, hh), (gw, gh)):
        return 'size %ux%u, Graphviz %ux%u' % (hw, hh, gw, gh)
    h, w = min(hh, gh), min(hw, gw)
    head, graphviz = head[:h, :w], graphviz[:h, :w]
    delta = numpy.abs(head.astype(numpy.int16) - graphviz.astype(numpy.int16))
    save_png(out_path, diff_image(head, delta.max(axis=2) > GRAPHVIZ_THRESHOLD))
    return None


def add_graphviz_images(report, entries):
    """Add Graphviz's images, and their diffs with head, to the report.

    Returns {path: (image or None, error, diff or None, error)}."""
    report = os.path.abspath(report)
    paths = [entry[0] for entry in entries]
    images = [
        os.path.join('images', output_name(path)[: -len('.png')] + '.graphviz.png')
        for path in paths
    ]
    jobs = [
        (entry[0], os.path.join(report, entry[3]), os.path.join(report, image))
        for entry, image in zip(entries, images)
    ]
    # Threads are enough, the work happens in the dot processes
    with multiprocessing.pool.ThreadPool() as pool:
        errors = pool.map(render_graphviz_like, jobs, chunksize=1)
    result = {}
    for entry, image, error in zip(entries, images, errors):
        path, head_image = entry[0], entry[3]
        if error:
            result[path] = (None, error, None, 'no Graphviz image')
            continue
        diff = image[: -len('.png')] + '-diff.png'
        reason = graphviz_diff(
            os.path.join(report, head_image),
            os.path.join(report, image),
            os.path.join(report, diff),
        )
        result[path] = (image, None, None if reason else diff, reason)
    return result


def load_manifest(directory):
    with open(os.path.join(directory, 'manifest.json')) as fp:
        return json.load(fp)


def cmd_compare(args):
    base = load_manifest(args.base)
    head = load_manifest(args.head)

    report = args.report
    if os.path.isdir(report):
        shutil.rmtree(report)
    os.makedirs(os.path.join(report, 'images'))

    changed = []  # (path, description, base png, head png, diff png)
    added = []  # likewise, for new graphs, which are expected to differ
    notes = []  # (path, description)
    identical = 0

    paths = sorted(set(base['results']) | set(head['results']))
    for path in paths:
        b = base['results'].get(path)
        h = head['results'].get(path)
        if b is None or h is None:
            notes.append(
                (path, 'only rendered by %s' % ('head' if b is None else 'base'))
            )
            continue
        if not b['ok'] or not h['ok']:
            if b['ok'] != h['ok']:
                side, result = ('base', b) if not b['ok'] else ('head', h)
                notes.append((path, 'failed in %s: %s' % (side, result['error'])))
            else:
                notes.append((path, 'failed in both: %s' % h['error']))
            continue

        base_png = os.path.join(args.base, b['png'])
        head_png = os.path.join(args.head, h['png'])
        count, mask, reason = compare_images(base_png, head_png, args.threshold)
        if count == -1 or count > args.max_pixels:
            name = b['png'][: -len('.png')]
            rb = os.path.join('images', name + '.base.png')
            rh = os.path.join('images', name + '.head.png')
            shutil.copyfile(base_png, os.path.join(report, rb))
            shutil.copyfile(head_png, os.path.join(report, rh))
            rd = None
            if mask is not None:
                rd = os.path.join('images', name + '.diff.png')
                save_png(os.path.join(report, rd), diff_image(load_png(base_png), mask))
                total = mask.size
                reason = '%u pixels differ (%.3f%%)' % (count, 100.0 * count / total)
            entry = (path, reason, rb, rh, rd)
            (added if path in args.new else changed).append(entry)
        else:
            identical += 1

    graphviz = add_graphviz_images(report, changed + added)
    write_html(report, base, head, changed, added, graphviz, notes, identical, args)

    for path, reason, _, _, _ in changed:
        sys.stdout.write('CHANGED  %s: %s\n' % (path, reason))
    for path, reason, _, _, _ in added:
        sys.stdout.write('NEW      %s: %s\n' % (path, reason))
    for path, note in notes:
        sys.stdout.write('NOTE     %s: %s\n' % (path, note))
    sys.stdout.write(
        '%u identical, %u changed, %u new and different, %u notes\n'
        % (identical, len(changed), len(added), len(notes))
    )
    sys.stdout.write(
        'report: %s\n' % os.path.join(os.path.abspath(report), 'index.html')
    )

    return 1 if changed else 0


def write_html(report, base, head, changed, added, graphviz, notes, identical, args):
    e = html.escape

    def side(manifest):
        return '%s<br><small>%s<br>%s</small>' % (
            e(manifest['commit'] or '?'),
            e(manifest['xdot']),
            e(manifest['dot']),
        )

    def image(src):
        return '<a href="%s"><img src="%s"></a>' % (e(src), e(src))

    def table(entries):
        if not entries:
            return '<p>None.</p>'
        rows = []
        for path, reason, rb, rh, rd in entries:
            rg, error, rgd, no_diff = graphviz[path]
            cells = (
                image(rd) if rd else '(no diff)',
                image(rb),
                image(rh),
                image(rg) if rg else '(failed: %s)' % e(error),
                image(rgd) if rgd else '(no diff: %s)' % e(no_diff),
            )
            rows.append(
                '<tr><th colspan="5">%s &mdash; %s</th></tr>\n<tr>%s</tr>\n'
                % (e(path), e(reason), ''.join('<td>%s</td>' % c for c in cells))
            )
        return (
            '<table>\n<tr><th>Base diff</th><th>Base</th><th>Head</th>'
            '<th>Graphviz</th><th>Graphviz diff</th></tr>\n'
            '%s</table>' % ''.join(rows)
        )

    note_items = ''.join(
        '<li><code>%s</code>: %s</li>\n' % (e(p), e(n)) for p, n in notes
    )

    with open(os.path.join(report, 'index.html'), 'w') as fp:
        fp.write(
            '''<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>xdot rendering comparison</title>
<style>
body { font-family: sans-serif; margin: 1em; }
table { border-collapse: collapse; }
td, th { border: 1px solid #ccc; padding: 4px; vertical-align: top; text-align: left; }
td img { max-width: 18vw; max-height: 60vh; }
</style></head><body>
<h1>xdot rendering comparison</h1>
<table>
<tr><th>Base</th><td>%s</td></tr>
<tr><th>Head</th><td>%s</td></tr>
<tr><th>Tolerance</th><td>channel delta &gt; %u, more than %u pixels</td></tr>
<tr><th>Result</th><td>%u identical, %u changed, %u new and different, %u notes</td></tr>
</table>
<p>Base diff compares Base and Head.  Graphviz is what <code>dot -Tpng</code>
draws, and Graphviz diff compares Head with it (channel delta &gt; %u).  Both are
for reference only: text is drawn differently, so small differences are
expected.</p>
<h2>Changed</h2>
%s
<h2>New graphs that render differently</h2>
%s
<h2>Notes</h2>
<ul>%s</ul>
</body></html>
'''
            % (
                side(base),
                side(head),
                args.threshold,
                args.max_pixels,
                identical,
                len(changed),
                len(added),
                len(notes),
                GRAPHVIZ_THRESHOLD,
                table(changed),
                table(added),
                note_items or '<li>None.</li>',
            )
        )


#
# run
#


def git(*args, cwd=REPO):
    out = subprocess.run(
        ['git'] + list(args), cwd=cwd, check=True, stdout=subprocess.PIPE
    )
    return out.stdout.decode().strip()


def inputs_digest(files):
    """Digest of the input file names and contents."""
    md5 = hashlib.md5()
    for path in sorted(files):
        md5.update(path.encode() + b'\0')
        with open(path, 'rb') as fp:
            md5.update(hashlib.md5(fp.read()).digest())
    return md5.hexdigest()


def worktree(sha):
    path = os.path.join(BUILD, 'worktrees', sha)
    if not os.path.isdir(os.path.join(path, 'xdot')):
        if os.path.exists(path):
            shutil.rmtree(path)
        subprocess.run(['git', 'worktree', 'prune'], cwd=REPO, check=True)
        sys.stdout.write('creating worktree %s\n' % path)
        subprocess.run(
            ['git', 'worktree', 'add', '--quiet', '--detach', path, sha],
            cwd=REPO,
            check=True,
        )
    return path


def render_tree(tree, out, files, commit, jobs, cache):
    """Render `files` with the xdot in `tree` into `out`, reusing a previous
    render when possible."""

    if cache and os.path.exists(os.path.join(out, 'manifest.json')):
        manifest = load_manifest(out)
        if (
            manifest.get('render_version') == RENDER_VERSION
            and manifest.get('inputs') == inputs_digest(files)
            and manifest.get('dot') == dot_version()
            and manifest.get('commit') == commit
        ):
            sys.stdout.write('reusing render of %s in %s\n' % (commit, out))
            return
    if os.path.isdir(out):
        shutil.rmtree(out)

    env = dict(os.environ)
    env['PYTHONPATH'] = tree
    cmd = [sys.executable, SCRIPT, 'render', '--out', out, '--commit', commit]
    if jobs:
        cmd += ['--jobs', str(jobs)]
    cmd += files
    # Input paths, like shapefile= inside the graphs, are relative to the
    # repository root.
    subprocess.run(cmd, cwd=REPO, env=env, check=True)

    expected = os.path.realpath(os.path.join(tree, 'xdot'))
    actual = os.path.realpath(load_manifest(out)['xdot'])
    if actual != expected:
        raise SystemExit('error: rendered with %s instead of %s' % (actual, expected))


def default_base():
    for ref in ('origin/main', 'main'):
        try:
            return git('merge-base', 'HEAD', ref)
        except subprocess.CalledProcessError:
            pass
    raise SystemExit('error: no origin/main or main; pass --base')


def cmd_run(args):
    if (
        not os.environ.get('DISPLAY')
        and not os.environ.get('WAYLAND_DISPLAY')
        and not os.environ.get('PIXEL_REGRESSION_HEADLESS')
    ):
        if shutil.which('xwfb-run') is None and shutil.which('xvfb-run') is None:
            raise SystemExit('error: no display and no xwfb-run or xvfb-run')
        env = dict(os.environ, PIXEL_REGRESSION_HEADLESS='1')
        cmd = [
            os.path.join(REPO, 'tests', 'headless.sh'),
            sys.executable,
            SCRIPT,
        ] + sys.argv[1:]
        return subprocess.run(cmd, env=env, check=False).returncode

    os.chdir(REPO)

    files = args.files
    if not files:
        files = sorted({f for pattern in DEFAULT_INPUTS for f in glob.glob(pattern)})
    files = [os.path.relpath(os.path.abspath(f), REPO) for f in files]
    if not files:
        raise SystemExit('error: no input graphs')

    # Cached renders are keyed by commit and input set
    key = inputs_digest(files)[:12]

    base_sha = git('rev-parse', '--verify', (args.base or default_base()) + '^{commit}')
    base_dir = os.path.join(BUILD, 'renders', '%s-%s' % (base_sha, key))
    base_tree = worktree(base_sha)
    render_tree(
        base_tree,
        base_dir,
        files,
        base_sha,
        args.jobs,
        cache=not args.no_cache,
    )

    if args.head:
        head_sha = git('rev-parse', '--verify', args.head + '^{commit}')
        head_dir = os.path.join(BUILD, 'renders', '%s-%s' % (head_sha, key))
        render_tree(
            worktree(head_sha),
            head_dir,
            files,
            head_sha,
            args.jobs,
            cache=not args.no_cache,
        )
    else:
        head_sha = git('rev-parse', 'HEAD')
        dirty = git('status', '--porcelain', '--untracked-files=no', '--', 'xdot')
        label = 'working tree (%s%s)' % (head_sha[:12], ', modified' if dirty else '')
        head_dir = os.path.join(BUILD, 'renders', 'worktree')
        render_tree(REPO, head_dir, files, label, args.jobs, cache=False)

    # A graph added along with a fix is meant to render differently, so it
    # doesn't fail the run.  Graphs named on the command line always count.
    new = set()
    if not args.files:
        new = {f for f in files if not os.path.exists(os.path.join(base_tree, f))}

    compare_args = argparse.Namespace(
        base=base_dir,
        head=head_dir,
        new=new,
        report=args.report,
        threshold=args.threshold,
        max_pixels=args.max_pixels,
    )
    return cmd_compare(compare_args)


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest='command', required=True)

    def tolerance(p):
        p.add_argument(
            '--threshold',
            type=int,
            default=0,
            help='per-channel difference (0-255) below which a pixel '
            'counts as equal (default: %(default)s)',
        )
        p.add_argument(
            '--max-pixels',
            type=int,
            default=0,
            help='number of differing pixels allowed per image (default: %(default)s)',
        )

    p = sub.add_parser('run', help='render base and head, then compare')
    p.add_argument(
        '--base',
        help='reference commit-ish (default: merge-base of HEAD and origin/main)',
    )
    p.add_argument('--head', help='commit-ish to test (default: the working tree)')
    p.add_argument(
        '--report',
        default=os.path.join(BUILD, 'report'),
        help='report directory (default: %(default)s)',
    )
    p.add_argument('--jobs', '-j', type=int, help='parallel render processes')
    p.add_argument(
        '--no-cache',
        action='store_true',
        help='re-render commits even if a cached render exists',
    )
    tolerance(p)
    p.add_argument(
        'files', nargs='*', help='input graphs (default: %s)' % ' '.join(DEFAULT_INPUTS)
    )
    p.set_defaults(func=cmd_run)

    p = sub.add_parser('render', help='render graphs with the xdot on PYTHONPATH')
    p.add_argument('--out', required=True)
    p.add_argument('--commit', default=None, help='label stored in the manifest')
    p.add_argument('--jobs', '-j', type=int)
    p.add_argument('files', nargs='+')
    p.set_defaults(func=cmd_render)

    p = sub.add_parser('compare', help='compare two render directories')
    p.add_argument('base')
    p.add_argument('head')
    p.add_argument('--report', default=os.path.join(BUILD, 'report'))
    tolerance(p)
    p.set_defaults(func=cmd_compare, new=())

    args = parser.parse_args()
    # Keep our messages in order with those of child processes.
    sys.stdout.reconfigure(line_buffering=True)
    return args.func(args)


if __name__ == '__main__':
    sys.exit(main())
