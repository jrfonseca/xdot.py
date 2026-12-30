#!/usr/bin/env python3
#
# Copyright 2008-2017 Jose Fonseca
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

import argparse
import os.path
import sys
import urllib.parse

from .ui.window import DotWindow, Gdk, GLib, Gtk

ICON = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'xdot.svg')


def set_window_icon():
    """Set the icon of the title bar and the taskbar on X11.

    Wayland desktops use the icon of the installed desktop file instead."""
    # Only after xdot.ui, which checks for PyGObject and loads Gtk
    from gi.repository import GdkPixbuf

    try:
        icons = [
            GdkPixbuf.Pixbuf.new_from_file_at_size(ICON, size, size)
            for size in (16, 24, 32, 48, 64, 128)
        ]
    except GLib.Error as ex:
        # Without librsvg, GdkPixbuf can't load SVG files
        sys.stderr.write('warning: no window icon: %s\n' % ex.message)
    else:
        Gtk.Window.set_default_icon_list(icons)


def on_url_clicked(widget, url, event, win):
    """Follow a link to a web page, or to another graph.

    Anything else is ignored, because the graph may come from an untrusted
    source."""
    try:
        link = urllib.parse.urlsplit(url)
    except ValueError as ex:
        win.error_dialog('%s: %s' % (url, ex))
        return

    if link.scheme in ('http', 'https'):
        try:
            Gtk.show_uri_on_window(win, link.geturl(), event.time)
        except GLib.Error as ex:
            win.error_dialog(ex.message)
    elif not link.scheme and not link.netloc:
        path = urllib.parse.unquote(link.path)
        # On Windows, opening \\host\share would send credentials to the host
        if os.path.splitdrive(path)[0]:
            return
        if path.lower().endswith(('.dot', '.gv')):
            # Relative to the current directory for standard input
            base = os.path.dirname(widget.openfilename or '')
            win.open_file(os.path.join(base, path))


def main():

    parser = argparse.ArgumentParser(
        prog='xdot',
        description="xdot.py is an interactive viewer for graphs written in Graphviz's dot language.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog='''
Shortcuts:
  Up, Down, Left, Right     scroll
  Shift-arrow               scroll by almost a whole window
  PageUp, +, =              zoom in
  PageDown, -               zoom out
  R                         reload dot file
  F                         find
  F3                        next search result
  Q                         quit
  P                         print
  T                         toggle show/hide toolbar
  W                         zoom to fit
  Escape                    halt animation
  Ctrl-drag                 zoom in/out
  Shift-drag                zooms an area
  Click (on edge)           focus edge's source node
  Ctrl-click (on edge)      focus edge's *destination* node
  Click (on link)           open web page or dot file
''',
    )
    parser.add_argument(
        'inputfile', metavar='file', nargs='?', help='input file to be viewed'
    )
    parser.add_argument(
        '-f',
        '--filter',
        choices=['dot', 'neato', 'twopi', 'circo', 'fdp'],
        dest='filter',
        default='dot',
        metavar='FILTER',
        help='graphviz filter: dot, neato, twopi, circo, or fdp [default: %(default)s]',
    )
    parser.add_argument(
        '-n',
        '--no-filter',
        action='store_const',
        const=None,
        dest='filter',
        help='assume input is already filtered into xdot format (use e.g. dot -Txdot)',
    )
    parser.add_argument(
        '-g',
        '--geometry',
        action='store',
        dest='geometry',
        help='default window size in form WxH',
    )
    parser.add_argument(
        '--hide-toolbar',
        action='store_true',
        dest='hide_toolbar',
        help='Hides the toolbar on start.',
    )

    options = parser.parse_args()
    inputfile = options.inputfile

    width, height = 610, 610
    if options.geometry:
        try:
            width, height = (int(i) for i in options.geometry.split('x'))
        except ValueError:
            parser.error('invalid window geometry')

    # Keep WM_CLASS as "xdot", "xdot" (and the Wayland app id "xdot")
    GLib.set_prgname('xdot')
    Gdk.set_program_class('xdot')
    set_window_icon()

    win = DotWindow(width=width, height=height)
    win.connect('delete-event', Gtk.main_quit)
    win.dotwidget.connect('clicked', on_url_clicked, win)
    win.set_filter(options.filter)
    if inputfile and len(inputfile) >= 1:
        if inputfile == '-':
            win.set_dotcode(sys.stdin.buffer.read())
        else:
            win.open_file(inputfile)

    if options.hide_toolbar:
        win.toolbar.set_visible(False)

    if sys.platform != 'win32':
        # Reset KeyboardInterrupt SIGINT handler, so that glib loop can be stopped by it
        import signal

        signal.signal(signal.SIGINT, signal.SIG_DFL)

    Gtk.main()


if __name__ == '__main__':
    main()
