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

"""Tests for the command line (xdot/__main__.py).

main() runs in-process with Gtk.main stubbed out, so it returns as soon as
the window is set up."""

import io
import os
import signal
import subprocess
import sys

import pytest

from tests.gtkutil import click, graph_to_window, pump

GRAPH = b'digraph { a -> b }'


@pytest.fixture
def run_main(monkeypatch):
    import xdot.__main__
    from xdot.ui import DotWindow
    from xdot.ui.window import Gtk

    windows = []

    class RecordingWindow(DotWindow):
        def __init__(self, *args, **kwargs):
            self.errors = []
            DotWindow.__init__(self, *args, **kwargs)
            windows.append(self)

        def error_dialog(self, message):
            self.errors.append(message)

    monkeypatch.setattr(xdot.__main__, 'DotWindow', RecordingWindow)
    monkeypatch.setattr(Gtk, 'main', lambda: None)
    # Keep pytest's KeyboardInterrupt handler
    monkeypatch.setattr(signal, 'signal', lambda signum, handler: None)

    def run(*args):
        monkeypatch.setattr(sys, 'argv', ['xdot'] + list(args))
        xdot.__main__.main()
        pump()
        (win,) = windows
        assert win.errors == []
        return win

    yield run

    for win in windows:
        win.destroy()
    pump()


@pytest.fixture
def dot_file(tmp_path):
    path = tmp_path / 'g.dot'
    path.write_bytes(GRAPH)
    return path


def test_no_file(run_main):
    win = run_main()
    assert win.dotwidget.filter == 'dot'
    assert win.get_title() == 'Dot Viewer'
    assert win.get_default_size() == (610, 610)
    assert win.toolbar.get_visible()


def test_file(run_main, dot_file):
    win = run_main(str(dot_file))
    assert win.get_title() == 'g.dot - Dot Viewer'
    assert win.dotwidget.openfilename == str(dot_file)
    assert len(win.dotwidget.graph.nodes) == 2


def test_stdin(run_main, monkeypatch):
    stdin = io.TextIOWrapper(io.BytesIO(GRAPH))
    monkeypatch.setattr(sys, 'stdin', stdin)
    win = run_main('-')
    assert win.dotwidget.openfilename is None
    assert len(win.dotwidget.graph.nodes) == 2


def test_no_filter(run_main, tmp_path):
    path = tmp_path / 'g.xdot'
    path.write_bytes(subprocess.check_output(['dot', '-Txdot'], input=GRAPH))
    win = run_main('-n', str(path))
    assert win.dotwidget.filter is None
    assert len(win.dotwidget.graph.nodes) == 2


def test_filter(run_main, dot_file):
    win = run_main('-f', 'neato', str(dot_file))
    assert win.dotwidget.filter == 'neato'
    assert len(win.dotwidget.graph.nodes) == 2


def test_geometry(run_main):
    win = run_main('-g', '300x200')
    assert win.get_default_size() == (300, 200)


@pytest.mark.parametrize(
    'args',
    [
        ['-g', 'bogus'],
        ['-f', 'nosuchfilter'],
    ],
)
def test_bad_arguments(run_main, args, capsys):
    with pytest.raises(SystemExit) as excinfo:
        run_main(*args)
    assert excinfo.value.code == 2
    assert 'error:' in capsys.readouterr().err


def test_hide_toolbar(run_main):
    win = run_main('--hide-toolbar')
    assert not win.toolbar.get_visible()


def test_window_icon(run_main):
    win = run_main()
    sizes = [icon.get_width() for icon in win.get_default_icon_list()]
    assert sorted(sizes) == [16, 24, 32, 48, 64, 128]


def test_window_icon_failure(run_main, monkeypatch, tmp_path, capsys):
    import xdot.__main__

    monkeypatch.setattr(xdot.__main__, 'ICON', str(tmp_path / 'missing.svg'))
    run_main()
    assert 'warning: no window icon' in capsys.readouterr().err


#
# Links
#


@pytest.fixture
def opened_uris(monkeypatch):
    from xdot.ui.window import Gtk

    uris = []
    monkeypatch.setattr(
        Gtk, 'show_uri_on_window', lambda window, uri, timestamp: uris.append(uri)
    )
    return uris


@pytest.fixture
def click_link(run_main, opened_uris, tmp_path):
    """Open a graph that has a node with the given URL, and click the node."""

    def click_url(url):
        path = tmp_path / 'links.dot'
        path.write_text('digraph { a [URL="%s"] }' % url, encoding='utf-8')
        win = run_main(str(path))
        click_node(win)
        return win

    return click_url


def click_node(win):
    w = win.dotwidget
    pump(lambda: w.get_window() is not None and w.get_window().is_viewable())
    pump()
    (node,) = w.graph.nodes
    click(w, *graph_to_window(w, node.x, node.y))


@pytest.mark.parametrize(
    'url', ['http://example.com/a?b=c#d', 'https://example.com/', 'HTTPS://example.com']
)
def test_web_link(click_link, opened_uris, url):
    win = click_link(url)
    assert [uri.lower() for uri in opened_uris] == [url.lower()]
    assert win.errors == []
    assert win.get_title() == 'links.dot - Dot Viewer'


def test_web_link_failure(click_link, monkeypatch):
    from xdot.ui.window import GLib, Gtk

    def fail(window, uri, timestamp):
        raise GLib.Error('no browser')

    monkeypatch.setattr(Gtk, 'show_uri_on_window', fail)
    win = click_link('http://example.com/')
    assert win.errors == ['no browser']


@pytest.mark.parametrize(
    'url, name',
    [
        ('sub/other.dot', 'sub/other.dot'),
        ('./other.gv', 'other.gv'),
        ('OTHER.DOT', 'OTHER.DOT'),
        ('with space.dot', 'with space.dot'),
        ('with%20space.dot#node', 'with space.dot'),
    ],
)
def test_graph_link(click_link, opened_uris, tmp_path, url, name):
    # The working directory is not tmp_path, so the link must be resolved
    # relative to the graph that has it
    path = tmp_path / name
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(GRAPH)
    win = click_link(url)
    assert win.errors == []
    assert win.get_title() == path.name + ' - Dot Viewer'
    assert os.path.samefile(win.dotwidget.openfilename, path)
    assert len(win.dotwidget.graph.nodes) == 2
    assert opened_uris == []


def test_graph_link_absolute(click_link, tmp_path):
    path = tmp_path / 'other.dot'
    path.write_bytes(GRAPH)
    win = click_link(path)
    assert win.dotwidget.openfilename == str(path)


def test_graph_link_from_stdin(run_main, monkeypatch, tmp_path):
    (tmp_path / 'other.dot').write_bytes(GRAPH)
    monkeypatch.chdir(tmp_path)
    stdin = io.TextIOWrapper(io.BytesIO(b'digraph { a [URL="other.dot"] }'))
    monkeypatch.setattr(sys, 'stdin', stdin)
    win = run_main('-')
    click_node(win)
    assert win.dotwidget.openfilename == 'other.dot'


def test_graph_link_missing(click_link):
    win = click_link('missing.dot')
    assert len(win.errors) == 1
    assert 'missing.dot' in win.errors[0]
    assert win.get_title() == 'links.dot - Dot Viewer'


def test_graph_link_broken(click_link, tmp_path):
    path = tmp_path / 'other.dot'
    path.write_bytes(b'digraph { a -> }')
    win = click_link('other.dot')
    assert len(win.errors) == 1
    assert 'syntax error' in win.errors[0]
    # The link still works after fixing the file
    path.write_bytes(GRAPH)
    click_node(win)
    assert len(win.errors) == 1
    assert win.dotwidget.openfilename == str(path)


@pytest.mark.parametrize(
    'url',
    [
        '',
        '#a',
        'other.txt',
        'file:///other.dot',
        'ftp://example.com/other.dot',
        'javascript:alert(1)',
        'mailto:a@example.com',
        '//example.com/other.dot',
    ],
)
def test_ignored_link(click_link, opened_uris, url):
    win = click_link(url)
    assert opened_uris == []
    assert win.errors == []
    assert win.get_title() == 'links.dot - Dot Viewer'


def test_malformed_link(click_link, opened_uris):
    win = click_link('http://[example.com/')
    assert opened_uris == []
    assert len(win.errors) == 1
    assert 'http://[example.com/' in win.errors[0]


def test_import_without_gi_warnings():
    # In a fresh interpreter, since the test process has already loaded Gtk
    # and Gdk: importing Gdk before Gtk without gi.require_version('Gdk')
    # warns.
    code = (
        'import warnings, gi; '
        'warnings.simplefilter("error", gi.PyGIWarning); '
        'import xdot.__main__; '
        'xdot.__main__.set_window_icon()'
    )
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    subprocess.run([sys.executable, '-c', code], cwd=repo, check=True, timeout=60)


def test_import_without_pygobject():
    code = 'import sys; sys.modules["gi"] = None; import xdot.__main__'
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    result = subprocess.run(
        [sys.executable, '-c', code],
        cwd=repo,
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 1
    assert 'PyGObject bindings for GTK3 not found' in result.stderr
