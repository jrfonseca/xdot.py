# Copyright 2008-2015 Jose Fonseca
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

import math
import operator
import os
import re
import signal
import subprocess
import sys
import time

import gi

gi.require_version('Gdk', '3.0')
gi.require_version('Gtk', '3.0')
gi.require_version('PangoCairo', '1.0')

from gi.repository import Gdk, Gio, GLib, GObject, Gtk, Pango

from ..dot.lexer import ParseError
from . import actions, animation
from ._xdotparser import XDotParser
from .elements import Graph

# See http://www.graphviz.org/pub/scm/graphviz-cairo/plugin/cairo/gvrender_cairo.c

# For pygtk inspiration and guidance see:
# - http://mirageiv.berlios.de/
# - http://comix.sourceforge.net/


class DotWidget(Gtk.DrawingArea):
    """GTK widget that draws dot graphs."""

    # TODO GTK3: Second argument has to be of type Gdk.EventButton instead of object.
    __gsignals__ = {
        'clicked': (GObject.SignalFlags.RUN_LAST, None, (str, object)),
        'error': (GObject.SignalFlags.RUN_LAST, None, (str,)),
        'history': (GObject.SignalFlags.RUN_LAST, None, (bool, bool)),
        # Emitted before loading or reloading dot code
        'loading': (GObject.SignalFlags.RUN_LAST, None, ()),
    }

    filter = 'dot'
    graphviz_version = None

    def __init__(self):
        Gtk.DrawingArea.__init__(self)

        self.graph = Graph()
        self.openfilename = None
        # Source of the graph being shown (dot or xdot), for exporting
        self.dotcode = None

        self.set_can_focus(True)

        self.connect("draw", self.on_draw)
        self.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK
        )
        self.connect("button-press-event", self.on_area_button_press)
        self.connect("button-release-event", self.on_area_button_release)
        self.add_events(
            Gdk.EventMask.POINTER_MOTION_MASK
            | Gdk.EventMask.POINTER_MOTION_HINT_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.SCROLL_MASK
            | Gdk.EventMask.SMOOTH_SCROLL_MASK
        )
        self.connect("motion-notify-event", self.on_area_motion_notify)
        self.connect("scroll-event", self.on_area_scroll_event)
        self.connect("size-allocate", self.on_area_size_allocate)

        self.connect('key-press-event', self.on_key_press_event)
        self.last_mtime = None
        self.mtime_changed = False

        GLib.timeout_add(1000, self.update)

        self.x, self.y = 0.0, 0.0
        self.zoom_ratio = 1.0
        self.zoom_to_fit_on_resize = False
        self.animation = animation.NoAnimation(self)
        self.drag_action = actions.NullAction(self)
        self.presstime = None
        self.highlight = None
        self.highlight_search = False
        self.history_back = []
        self.history_forward = []

        self.zoom_gesture = Gtk.GestureZoom.new(self)
        self.zoom_gesture.connect("scale-changed", self.on_scale_changed)

    def error_dialog(self, message):
        self.emit('error', message)

    def set_filter(self, filter):
        self.filter = filter
        self.graphviz_version = None

    def run_filter(self, dotcode):
        if not self.filter:
            return dotcode
        try:
            p = subprocess.Popen(
                [self.filter, '-Txdot'],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                shell=False,
                universal_newlines=False,
            )
        except OSError as exc:
            error = '%s: %s' % (self.filter, exc.strerror)
            p = subprocess.CalledProcessError(exc.errno, self.filter, exc.strerror)
            xdotcode = None
        else:
            xdotcode, error = p.communicate(dotcode)
            error = error.decode()
        error = error.rstrip()
        if p.returncode < 0:
            reason = signal.strsignal(-p.returncode) or 'signal %d' % -p.returncode
            error = ('%s\n%s crashed: %s' % (error, self.filter, reason)).lstrip()
        elif p.returncode > 0 and not error:
            error = '%s failed with exit status %d' % (self.filter, p.returncode)
        if error:
            sys.stderr.write(error + '\n')
        if p.returncode != 0:
            self.error_dialog(error)
            # Still show any partial output, but don't report a second,
            # confusing, parse error for no output at all.
            if not xdotcode:
                return None
        return xdotcode

    def _set_dotcode(self, dotcode, filename=None, center=True):
        # By default DOT language is UTF-8, but it accepts other encodings
        assert isinstance(dotcode, bytes)
        self.emit('loading')
        xdotcode = self.run_filter(dotcode)

        if xdotcode is None:
            return False
        try:
            self.set_xdotcode(xdotcode, center=center)
        except ParseError as ex:
            self.error_dialog(str(ex))
            return False
        else:
            return True

    def set_dotcode(self, dotcode, filename=None, center=True):
        # On failure the previous graph stays, and so does its file name
        if self._set_dotcode(dotcode, filename, center=center):
            if filename is None:
                self.last_mtime = None
            else:
                self.last_mtime = os.stat(filename).st_mtime
            self.mtime_changed = False
            self.openfilename = filename
            self.dotcode = dotcode
            return True

    def set_xdotcode(self, xdotcode, center=True):
        assert isinstance(xdotcode, bytes)

        if self.graphviz_version is None and self.filter is not None:
            stdout = subprocess.check_output(
                [self.filter, '-V'], stderr=subprocess.STDOUT
            )
            stdout = stdout.rstrip()
            mo = re.match(rb'^.* - .* version (?P<version>.*) \(.*\)$', stdout)
            assert mo
            self.graphviz_version = mo.group('version').decode('ascii')

        parser = XDotParser(xdotcode, graphviz_version=self.graphviz_version)
        self.graph = parser.parse()
        # xdot is dot too, so it can be exported as is.  set_dotcode
        # replaces it with the original dot code.
        self.dotcode = xdotcode
        self.zoom_image(self.zoom_ratio, center=center)
        return True

    def reload(self):
        if self.openfilename is not None:
            try:
                with open(self.openfilename, 'rb') as fp:
                    dotcode = fp.read()
            except OSError:
                pass
            else:
                self._set_dotcode(dotcode, self.openfilename, center=False)
                del self.history_back[:], self.history_forward[:]

    def update(self):
        if self.openfilename is not None:
            try:
                current_mtime = os.stat(self.openfilename).st_mtime
            except OSError:
                return True
            if current_mtime != self.last_mtime:
                self.last_mtime = current_mtime
                self.mtime_changed = True
            elif self.mtime_changed:
                self.mtime_changed = False
                self.reload()
        return True

    def _draw_graph(self, cr, rect):
        w, h = float(rect.width), float(rect.height)
        cx, cy = 0.5 * w, 0.5 * h
        x, y, ratio = self.x, self.y, self.zoom_ratio
        x0, y0 = x - cx / ratio, y - cy / ratio
        x1, y1 = x0 + w / ratio, y0 + h / ratio
        bounding = (x0, y0, x1, y1)

        cr.translate(cx, cy)
        cr.scale(ratio, ratio)
        cr.translate(-x, -y)
        self.graph.draw(cr, highlight_items=self.highlight, bounding=bounding)

    def on_draw(self, widget, cr):
        rect = self.get_allocation()
        Gtk.render_background(
            self.get_style_context(), cr, 0, 0, rect.width, rect.height
        )

        cr.save()
        self._draw_graph(cr, rect)
        cr.restore()

        self.drag_action.draw(cr)

        return False

    def get_current_pos(self):
        return self.x, self.y

    def set_current_pos(self, x, y):
        self.x = x
        self.y = y
        self.queue_draw()

    def set_highlight(self, items, search=False):
        # Enable or disable search highlight
        if search:
            self.highlight_search = items is not None
        # Ignore cursor highlight while searching
        if self.highlight_search and not search:
            return
        if self.highlight != items:
            self.highlight = items
            self.queue_draw()

    def zoom_image(self, zoom_ratio, center=False, pos=None):
        # Constrain zoom ratio to a sane range to prevent numeric instability.
        zoom_ratio = min(zoom_ratio, 1e4)
        zoom_ratio = max(zoom_ratio, 1e-6)

        if center:
            self.x = self.graph.width / 2
            self.y = self.graph.height / 2
        elif pos is not None:
            rect = self.get_allocation()
            x, y = pos
            x -= 0.5 * rect.width
            y -= 0.5 * rect.height
            self.x += x / self.zoom_ratio - x / zoom_ratio
            self.y += y / self.zoom_ratio - y / zoom_ratio
        self.zoom_ratio = zoom_ratio
        self.zoom_to_fit_on_resize = False
        self.queue_draw()

    def zoom_to_area(self, x1, y1, x2, y2):
        rect = self.get_allocation()
        width = abs(x1 - x2)
        height = abs(y1 - y2)
        if width == 0 and height == 0:
            self.zoom_ratio *= self.ZOOM_INCREMENT
        else:
            self.zoom_ratio = min(
                float(rect.width) / float(width), float(rect.height) / float(height)
            )
        self.zoom_to_fit_on_resize = False
        self.x = (x1 + x2) / 2
        self.y = (y1 + y2) / 2
        self.queue_draw()

    def zoom_to_fit(self):
        rect = self.get_allocation()
        rect.x += self.ZOOM_TO_FIT_MARGIN
        rect.y += self.ZOOM_TO_FIT_MARGIN
        rect.width -= 2 * self.ZOOM_TO_FIT_MARGIN
        rect.height -= 2 * self.ZOOM_TO_FIT_MARGIN
        zoom_ratio = min(
            float(rect.width) / float(self.graph.width),
            float(rect.height) / float(self.graph.height),
        )
        self.zoom_image(zoom_ratio, center=True)
        self.zoom_to_fit_on_resize = True

    ZOOM_INCREMENT = 1.25
    ZOOM_TO_FIT_MARGIN = 12

    def on_zoom_in(self, action):
        self.zoom_image(self.zoom_ratio * self.ZOOM_INCREMENT)

    def on_zoom_out(self, action):
        self.zoom_image(self.zoom_ratio / self.ZOOM_INCREMENT)

    def on_zoom_fit(self, action):
        self.zoom_to_fit()

    def on_zoom_100(self, action):
        self.zoom_image(1.0)

    POS_INCREMENT = 100
    # Fraction of the window that Shift+arrow scrolls by
    PAGE_INCREMENT = 0.9

    def on_key_press_event(self, widget, event):
        dx = dy = self.POS_INCREMENT / self.zoom_ratio
        modifiers = Gtk.accelerator_get_default_mod_mask()
        if event.state & modifiers == Gdk.ModifierType.SHIFT_MASK:
            rect = self.get_allocation()
            dx = self.PAGE_INCREMENT * rect.width / self.zoom_ratio
            dy = self.PAGE_INCREMENT * rect.height / self.zoom_ratio
        if event.keyval == Gdk.KEY_Left:
            self.x -= dx
            self.queue_draw()
            return True
        if event.keyval == Gdk.KEY_Right:
            self.x += dx
            self.queue_draw()
            return True
        if event.keyval == Gdk.KEY_Up:
            self.y -= dy
            self.queue_draw()
            return True
        if event.keyval == Gdk.KEY_Down:
            self.y += dy
            self.queue_draw()
            return True
        if event.keyval in (
            Gdk.KEY_Page_Up,
            Gdk.KEY_plus,
            Gdk.KEY_equal,
            Gdk.KEY_KP_Add,
        ):
            self.zoom_image(self.zoom_ratio * self.ZOOM_INCREMENT)
            self.queue_draw()
            return True
        if event.keyval in (Gdk.KEY_Page_Down, Gdk.KEY_minus, Gdk.KEY_KP_Subtract):
            self.zoom_image(self.zoom_ratio / self.ZOOM_INCREMENT)
            self.queue_draw()
            return True
        if event.keyval == Gdk.KEY_Escape:
            self.drag_action.abort()
            self.drag_action = actions.NullAction(self)
            return True
        if event.keyval == Gdk.KEY_r:
            self.reload()
            return True
        if event.keyval == Gdk.KEY_f:
            win = widget.get_toplevel()
            win.set_focus(win.textentry)
            return True
        if event.keyval == Gdk.KEY_q:
            self.get_toplevel().close()
            return True
        if event.keyval == Gdk.KEY_p:
            self.on_print()
            return True
        if event.keyval == Gdk.KEY_t:
            # toggle toolbar visibility
            win = widget.get_toplevel()
            toolbar = win.toolbar
            toolbar.set_visible(not toolbar.get_visible())
            return True
        if event.keyval == Gdk.KEY_w:
            self.zoom_to_fit()
            return True
        return False

    print_settings = None
    page_setup = None

    def on_print(self, action=None):
        print_op = Gtk.PrintOperation()
        # Let the print dialog change the paper size and orientation
        print_op.set_embed_page_setup(True)

        if self.print_settings is not None:
            print_op.set_print_settings(self.print_settings)
        if self.page_setup is not None:
            print_op.set_default_page_setup(self.page_setup)

        print_op.connect("begin_print", self.begin_print)
        print_op.connect("draw_page", self.draw_page)

        try:
            res = print_op.run(
                Gtk.PrintOperationAction.PRINT_DIALOG, self.get_toplevel()
            )
        except GLib.Error as ex:
            self.error_dialog(ex.message)
            return
        if res == Gtk.PrintOperationResult.APPLY:
            self.print_settings = print_op.get_print_settings()
            self.page_setup = print_op.get_default_page_setup()

    def begin_print(self, operation, context):
        operation.set_n_pages(1)
        return True

    def draw_page(self, operation, context, page_nr):
        cr = context.get_cairo_context()
        rect = self.get_allocation()
        width, height = context.get_width(), context.get_height()
        scale = min(width / rect.width, height / rect.height)

        # Fit the visible part of the graph, keeping the current pan and zoom.
        cr.save()
        cr.translate(
            (width - rect.width * scale) / 2, (height - rect.height * scale) / 2
        )
        cr.scale(scale, scale)
        cr.rectangle(0, 0, rect.width, rect.height)
        cr.clip()
        self._draw_graph(cr, rect)
        cr.restore()

    def get_drag_action(self, event):
        state = event.state
        if event.button in (1, 2):  # left or middle button
            modifiers = Gtk.accelerator_get_default_mod_mask()
            if state & modifiers == Gdk.ModifierType.CONTROL_MASK:
                return actions.ZoomAction
            elif state & modifiers == Gdk.ModifierType.SHIFT_MASK:
                return actions.ZoomAreaAction
            else:
                return actions.PanAction
        return actions.NullAction

    def on_area_button_press(self, area, event):
        self.animation.stop()
        self.drag_action.abort()
        action_type = self.get_drag_action(event)
        self.drag_action = action_type(self)
        self.drag_action.on_button_press(event)
        self.presstime = time.time()
        self.pressx = event.x
        self.pressy = event.y
        return False

    def is_click(self, event, click_fuzz=4, click_timeout=1.0):
        assert event.type == Gdk.EventType.BUTTON_RELEASE
        if self.presstime is None:
            # got a button release without seeing the press?
            return False
        # XXX instead of doing this complicated logic, shouldn't we listen
        # for gtk's clicked event instead?
        deltax = self.pressx - event.x
        deltay = self.pressy - event.y
        return (
            time.time() < self.presstime + click_timeout
            and math.hypot(deltax, deltay) < click_fuzz
        )

    def on_click(self, element, event):
        """Override this method in subclass to process
        click events. Note that element can be None
        (click on empty space)."""
        return False

    def on_hover(self, element, action, tooltip):
        """Override this method in a subclass to process
        hover events. Note that hover events are triggered
        for every move on an element, i.e. multiple hover
        events will trigger for a single element

        :param xdot.ui.elements.Element element: the element that is being hovered
        :param xdot.ui.action.DragAction action: the action that triggered the hover (always a NullAction)
        :param TooltipContext: The global tooltip context
        """
        label = tooltip.get_widget("tooltip_label")

        if element.tooltip is not None:
            if element.tooltip is not tooltip.tooltip_text:
                tooltip.tooltip_text = element.tooltip
                label.set_text(tooltip.tooltip_text)

            label.show()
            tooltip.activate()

    def on_area_button_release(self, area, event):
        self.drag_action.on_button_release(event)
        self.drag_action = actions.NullAction(self)
        x, y = int(event.x), int(event.y)
        if self.is_click(event):
            el = self.get_element(x, y)
            if self.on_click(el, event):
                return True

            if event.button == 1:
                url = self.get_url(x, y)
                if url is not None:
                    self.emit('clicked', url.url, event)
                else:
                    ctrl_held = event.state & Gdk.ModifierType.CONTROL_MASK
                    jump = self.get_jump(x, y, to_dst=ctrl_held)
                    if jump is not None:
                        self.animate_to(jump.x, jump.y)

                return True

        return event.button in (1, 2)

    def on_area_scroll_event(self, area, event):
        if event.direction == Gdk.ScrollDirection.UP:
            self.zoom_image(
                self.zoom_ratio * self.ZOOM_INCREMENT, pos=(event.x, event.y)
            )
            return True
        elif event.direction == Gdk.ScrollDirection.DOWN:
            self.zoom_image(
                self.zoom_ratio / self.ZOOM_INCREMENT, pos=(event.x, event.y)
            )
        else:
            deltas = event.get_scroll_deltas()
            self.zoom_image(
                self.zoom_ratio * (1 - deltas.delta_y / 10), pos=(event.x, event.y)
            )
            return True
        return False

    def on_area_motion_notify(self, area, event):
        self.drag_action.on_motion_notify(event)
        return True

    def on_area_size_allocate(self, area, allocation):
        if self.zoom_to_fit_on_resize:
            self.zoom_to_fit()

    def on_scale_changed(self, gesture, scale):
        point, x, y = gesture.get_point()
        pos = (x, y) if point else None
        new_zoom_ratio = self.zoom_ratio * math.exp(math.log(scale) / 3)
        self.zoom_image(new_zoom_ratio, pos=pos)

    def animate_to(self, x, y):
        del self.history_forward[:]
        self.history_back.append(self.get_current_pos())
        self.history_changed()
        self._animate_to(x, y)

    def _animate_to(self, x, y):
        self.animation = animation.ZoomToAnimation(self, x, y)
        self.animation.start()

    def history_changed(self):
        self.emit('history', bool(self.history_back), bool(self.history_forward))

    def on_go_back(self, action=None):
        try:
            item = self.history_back.pop()
        except LookupError:
            return
        self.history_forward.append(self.get_current_pos())
        self.history_changed()
        self._animate_to(*item)

    def on_go_forward(self, action=None):
        try:
            item = self.history_forward.pop()
        except LookupError:
            return
        self.history_back.append(self.get_current_pos())
        self.history_changed()
        self._animate_to(*item)

    def window2graph(self, x, y):
        rect = self.get_allocation()
        x -= 0.5 * rect.width
        y -= 0.5 * rect.height
        x /= self.zoom_ratio
        y /= self.zoom_ratio
        x += self.x
        y += self.y
        return x, y

    @property
    def hit_radius(self):
        return 10.0 / self.zoom_ratio

    def get_element(self, x, y):
        x, y = self.window2graph(x, y)
        return self.graph.get_element(x, y, self.hit_radius)

    def get_url(self, x, y):
        x, y = self.window2graph(x, y)
        return self.graph.get_url(x, y, self.hit_radius)

    def get_jump(self, x, y, to_dst=False):
        x, y = self.window2graph(x, y)
        return self.graph.get_jump(x, y, self.hit_radius, to_dst)


class ErrorScroller(Gtk.ScrolledWindow):
    """Fits the height of a label that wraps, and scrolls beyond a maximum.

    Gtk.ScrolledWindow ignores the lines added by wrapping."""

    MAX_HEIGHT = 120

    def __init__(self, label):
        Gtk.ScrolledWindow.__init__(self, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.label = label
        self.add(label)

    def do_get_request_mode(self):
        return Gtk.SizeRequestMode.HEIGHT_FOR_WIDTH

    def do_get_preferred_height_for_width(self, width):
        _minimum, natural = self.label.get_preferred_height_for_width(width)
        height = min(natural, self.MAX_HEIGHT)
        return height, height


class DotWindow(Gtk.Window):
    base_title = 'Dot Viewer'

    def __init__(self, widget=None, width=512, height=512):
        Gtk.Window.__init__(self)

        self.graph = Graph()

        window = self

        window.set_title(self.base_title)
        window.set_default_size(width, height)
        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        window.add(vbox)

        self.dotwidget = widget or DotWidget()
        self.dotwidget.connect("error", lambda e, m: self.error_dialog(m))
        self.dotwidget.connect("history", self.on_history)
        # Not when loading succeeds, because the filter may fail and still
        # output a graph
        self.dotwidget.connect("loading", lambda w: self._hide_error())

        # Actions, activated by the toolbar buttons as "win.<name>"
        self.actiongroup = Gio.SimpleActionGroup()
        self.insert_action_group('win', self.actiongroup)

        self._add_action('open', self.on_open)
        self._add_action('export', self.on_export)
        self._add_action('reload', self.on_reload)
        self._add_action('print', self.dotwidget.on_print)
        self._add_action('zoom-in', self.dotwidget.on_zoom_in)
        self._add_action('zoom-out', self.dotwidget.on_zoom_out)
        self._add_action('zoom-fit', self.dotwidget.on_zoom_fit)
        self._add_action('zoom-100', self.dotwidget.on_zoom_100)
        self.back_action = self._add_action(
            'back', self.dotwidget.on_go_back, enabled=False
        )
        self.forward_action = self._add_action(
            'forward', self.dotwidget.on_go_forward, enabled=False
        )
        self.find_next_action = self._add_action(
            'find-next', self.on_find_next, enabled=False
        )

        # Bound to the window because the find entry keeps the focus after Enter
        accel_group = Gtk.AccelGroup()
        accel_group.connect(
            Gdk.KEY_F3,
            Gdk.ModifierType(0),
            Gtk.AccelFlags.VISIBLE,
            self._on_find_next_key,
        )
        self.add_accel_group(accel_group)

        self.toolbar = toolbar = Gtk.Toolbar()

        # Find comes first because the toolbar overflows from the end, and
        # unlike the buttons the find entry has no overflow menu item.
        find_toolitem = Gtk.ToolItem()
        find_toolitem.set_tooltip_text("Find a node by name")
        self.textentry = Gtk.Entry()
        self.textentry.set_icon_from_icon_name(
            Gtk.EntryIconPosition.PRIMARY, 'edit-find'
        )
        find_toolitem.add(self.textentry)
        toolbar.insert(find_toolitem, -1)

        self._add_separator(draw=False)
        self.find_next_toolitem = self._add_button(
            'find-next', 'go-next', 'Next Result', 'Move to the next search result'
        )
        self._add_separator(draw=False)

        findstatus_toolitem = Gtk.ToolItem()
        findstatus_toolitem.set_tooltip_text("Number of results found")
        self.find_count = Gtk.Label()
        findstatus_toolitem.add(self.find_count)
        toolbar.insert(findstatus_toolitem, -1)

        self._add_separator()
        self._add_button('open', 'document-open', '_Open', 'Open dot-file')
        self._add_button(
            'export', 'document-save-as', 'Save _As', 'Export graph to other format'
        )
        self._add_button('reload', 'view-refresh', '_Refresh', 'Reload graph')
        self._add_button(
            'print',
            'document-print',
            '_Print',
            'Prints the currently visible part of the graph',
        )
        self._add_separator()
        self._add_button('back', 'go-previous', '_Back', 'Go back')
        self._add_button('forward', 'go-next', '_Forward', 'Go forward')
        self._add_separator()
        self._add_button('zoom-in', 'zoom-in', 'Zoom _In', 'Zoom in')
        self._add_button('zoom-out', 'zoom-out', 'Zoom _Out', 'Zoom out')
        self._add_button('zoom-fit', 'zoom-fit-best', 'Best _Fit', 'Fit zoom')
        self._add_button(
            'zoom-100', 'zoom-original', '_Normal Size', 'Reset zoom level'
        )

        self._create_error_bar()

        vbox.pack_start(toolbar, False, False, 0)
        vbox.pack_start(self.dotwidget, True, True, 0)
        vbox.pack_start(self.error_bar, False, False, 0)

        self.last_open_dir = "."

        self.set_focus(self.dotwidget)

        self.textentry.set_activates_default(True)
        self.textentry.connect("activate", self.textentry_activate, self.textentry)
        self.textentry.connect("changed", self.textentry_changed, self.textentry)
        self.show_all()

    MAX_ERROR_LENGTH = 2000

    def _create_error_bar(self):
        self.error_label = Gtk.Label(xalign=0, wrap=True, selectable=True)
        # Break long file names too, or they would widen the window
        self.error_label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        scroller = ErrorScroller(self.error_label)
        scroller.show_all()

        self.error_bar = Gtk.InfoBar(
            message_type=Gtk.MessageType.ERROR, show_close_button=True
        )
        self.error_bar.get_content_area().pack_start(scroller, True, True, 0)
        self.error_bar.connect('response', lambda bar, response: self._hide_error())
        # Stay hidden until there is an error, even after show_all()
        self.error_bar.set_no_show_all(True)

    def _hide_error(self):
        focus = self.get_focus()
        had_focus = focus is not None and focus.is_ancestor(self.error_bar)
        self.error_bar.hide()
        if had_focus:
            # Otherwise nothing has the focus, and the shortcuts stop working
            self.set_focus(self.dotwidget)

    def _add_action(self, name, handler, enabled=True):
        action = Gio.SimpleAction.new(name, None)
        # Handlers take the action as their only argument.
        action.connect('activate', lambda action, parameter: handler(action))
        action.set_enabled(enabled)
        self.actiongroup.add_action(action)
        return action

    def _add_button(self, action_name, icon_name, label, tooltip):
        button = Gtk.ToolButton(icon_name=icon_name, label=label, use_underline=True)
        button.set_tooltip_text(tooltip)
        button.set_action_name('win.' + action_name)
        # The tool item itself must follow the action's state, because it sets
        # the sensitivity of its overflow menu item.
        action = self.actiongroup.lookup_action(action_name)
        action.bind_property(
            'enabled', button, 'sensitive', GObject.BindingFlags.SYNC_CREATE
        )
        self.toolbar.insert(button, -1)
        return button

    def _add_separator(self, draw=True):
        separator = Gtk.SeparatorToolItem()
        separator.set_draw(draw)
        self.toolbar.insert(separator, -1)

    def find_text(self, entry_text):
        found_items = []
        dot_widget = self.dotwidget
        try:
            regexp = re.compile(entry_text)
        except re.error as err:
            sys.stderr.write('warning: re.compile() failed with error "%s"\n' % err)
            return []
        for element in (
            dot_widget.graph.nodes + dot_widget.graph.edges + dot_widget.graph.shapes
        ):
            if element.search_text(regexp):
                found_items.append(element)
        return sorted(found_items, key=operator.methodcaller('get_text'))

    def textentry_changed(self, widget, entry):
        self.find_count.set_label('')
        self.find_index = 0
        self.find_next_action.set_enabled(False)
        entry_text = entry.get_text()
        dot_widget = self.dotwidget
        if not entry_text:
            dot_widget.set_highlight(None, search=True)
            return

        found_items = self.find_text(entry_text)
        dot_widget.set_highlight(found_items, search=True)
        if found_items:
            self.find_count.set_label('%d nodes found' % len(found_items))

    def textentry_activate(self, widget, entry):
        self.find_index = 0
        self.find_next_action.set_enabled(False)
        entry_text = entry.get_text()
        dot_widget = self.dotwidget
        if not entry_text:
            dot_widget.set_highlight(None, search=True)
            self.set_focus(self.dotwidget)
            return

        found_items = self.find_text(entry_text)
        dot_widget.set_highlight(found_items, search=True)
        if found_items:
            dot_widget.animate_to(found_items[0].x, found_items[0].y)
        self.find_next_action.set_enabled(len(found_items) > 1)

    def set_filter(self, filter):
        self.dotwidget.set_filter(filter)

    def set_dotcode(self, dotcode, filename=None):
        if self.dotwidget.set_dotcode(dotcode, filename):
            self.update_title(filename)
            self.dotwidget.zoom_to_fit()

    def set_xdotcode(self, xdotcode, filename=None):
        self._hide_error()
        if self.dotwidget.set_xdotcode(xdotcode):
            self.update_title(filename)
            self.dotwidget.zoom_to_fit()

    def update_title(self, filename=None):
        if filename is None:
            self.set_title(self.base_title)
        else:
            self.set_title(os.path.basename(filename) + ' - ' + self.base_title)

    def open_file(self, filename):
        try:
            with open(filename, 'rb') as fp:
                dotcode = fp.read()
        except OSError as ex:
            self.error_dialog(str(ex))
        else:
            self.set_dotcode(dotcode, filename)

    def on_open(self, action):
        chooser = Gtk.FileChooserDialog(
            transient_for=self,
            title="Open Graphviz File",
            action=Gtk.FileChooserAction.OPEN,
        )
        chooser.add_buttons(
            "_Cancel", Gtk.ResponseType.CANCEL, "_Open", Gtk.ResponseType.OK
        )
        chooser.set_default_response(Gtk.ResponseType.OK)
        chooser.set_current_folder(self.last_open_dir)
        filter = Gtk.FileFilter()
        filter.set_name("Graphviz files")
        filter.add_pattern("*.gv")
        filter.add_pattern("*.dot")
        chooser.add_filter(filter)
        filter = Gtk.FileFilter()
        filter.set_name("All files")
        filter.add_pattern("*")
        chooser.add_filter(filter)
        if chooser.run() == Gtk.ResponseType.OK:
            filename = chooser.get_filename()
            self.last_open_dir = chooser.get_current_folder()
            chooser.destroy()
            self.open_file(filename)
        else:
            chooser.destroy()

    def export_file(self, filename, format_):
        if not filename.endswith("." + format_):
            filename += '.' + format_
        cmd = [
            # Program name, usually "dot".  Use dot when the input is
            # already xdot (no filter).
            self.dotwidget.filter or 'dot',
            '-T' + format_,
            '-o',
            filename,
        ]
        # Feed the code being shown, as there is no file to read when it
        # came from standard input, and the file may have changed since.
        subprocess.run(cmd, input=self.dotwidget.dotcode, check=True)

    def on_export(self, action):

        if self.dotwidget.dotcode is None:
            return

        default_filter = "PNG image"

        output_formats = {
            "dot file": "dot",
            "GIF image": "gif",
            "JPG image": "jpg",
            "JSON": "json",
            "PDF": "pdf",
            "PNG image": "png",
            "PostScript": "ps",
            "SVG image": "svg",
            "XFIG image": "fig",
            "xdot file": "xdot",
        }
        chooser = Gtk.FileChooserDialog(
            transient_for=self,
            title="Export to other file format.",
            action=Gtk.FileChooserAction.SAVE,
        )
        chooser.add_buttons(
            "_Cancel", Gtk.ResponseType.CANCEL, "_Save", Gtk.ResponseType.OK
        )
        chooser.set_default_response(Gtk.ResponseType.OK)
        chooser.set_current_folder(self.last_open_dir)

        if self.dotwidget.openfilename is not None:
            openfilename = os.path.basename(self.dotwidget.openfilename)
            openfileroot = os.path.splitext(openfilename)[0]
            chooser.set_current_name(openfileroot)

        for name, ext in output_formats.items():
            filter_ = Gtk.FileFilter()
            filter_.set_name(name)
            filter_.add_pattern('*.' + ext)
            chooser.add_filter(filter_)
            if name == default_filter:
                chooser.set_filter(filter_)

        if chooser.run() == Gtk.ResponseType.OK:
            filename = chooser.get_filename()
            format_ = output_formats[chooser.get_filter().get_name()]
            chooser.destroy()
            self.export_file(filename, format_)
        else:
            chooser.destroy()

    def on_reload(self, action):
        self.dotwidget.reload()

    def error_dialog(self, message):
        """Show an error message, without waiting for the user.

        It stays until it is closed, or until another graph is loaded.
        Override this method in a subclass to report errors differently."""
        # Wrapping thousands of lines takes seconds.  The filter's messages
        # are also written to stderr, in full.
        half = self.MAX_ERROR_LENGTH // 2
        if len(message) > 2 * half:
            message = message[:half] + '\n…\n' + message[-half:]
        self.error_label.set_text(message)
        self.error_bar.show()

    def on_find_next(self, action):
        self.find_index += 1
        entry_text = self.textentry.get_text()
        # Maybe storing the search result would be better
        found_items = self.find_text(entry_text)
        found_item = found_items[self.find_index]
        self.dotwidget.animate_to(found_item.x, found_item.y)
        self.find_next_action.set_enabled(len(found_items) > self.find_index + 1)

    def _on_find_next_key(self, accel_group, window, keyval, modifier):
        # Does nothing while the action is disabled
        self.find_next_action.activate(None)
        return True

    def on_history(self, action, has_back, has_forward):
        self.back_action.set_enabled(has_back)
        self.forward_action.set_enabled(has_forward)
