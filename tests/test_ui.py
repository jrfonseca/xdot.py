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

"""Interaction tests for DotWidget/DotWindow.

These run in-process against a real window (use tests/headless.sh when headless),
inject synthetic GDK events through Gtk.main_do_event, so that the regular
GTK signal dispatch takes place, and then check the widget state.

Run with:

    tests/headless.sh python3 -m pytest tests/test_ui.py
"""

import os
import subprocess

import cairo
import gi
import pytest
from pytest import approx

gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')

from gi.repository import Gdk, Gtk

from tests.gtkutil import (
    button,
    click,
    drag,
    draw_now,
    graph_to_window,
    key,
    motion,
    pixel,
    press_widget,
    pump,
    scroll,
    wait_animation,
    window_center,
)
from xdot.ui import DotWidget, actions, animation
from xdot.ui.actions import TooltipContext

#
# Test graphs
#

# A single straight vertical edge, so the edge midpoint is far from both
# nodes.
SIMPLE = b'digraph { a -> b }'

URLS = b'''digraph {
    a [URL="http://example.com/a"];
    b;
    a -> b;
}'''

TOOLTIPS = b'''digraph {
    a [tooltip="<b>bold</b> & <i>not markup</i>"];
    b;
    a -> b [tooltip="edge tip"];
}'''

EDGE_URLS = b'''digraph {
    a -> b [URL="body", headURL="head", tailURL="tail"];
}'''

THREE = b'digraph { a -> b -> c }'

FIND = b'''digraph {
    apple -> banana;
    apricot -> banana;
}'''


#
# Helpers
#


def set_view(widget, x, y, zoom_ratio=1.0):
    widget.zoom_image(zoom_ratio)
    widget.x, widget.y = x, y
    pump()


def node(widget, name):
    for n in widget.graph.nodes:
        if n.id.decode() == name:
            return n
    raise KeyError(name)


def edge_midpoint(widget, edge=None):
    edge = edge or widget.graph.edges[0]
    (x0, y0), (x1, y1) = edge.points[0], edge.points[-1]
    return 0.5 * (x0 + x1), 0.5 * (y0 + y1)


def tooltip_label():
    return TooltipContext.get_widget('tooltip_label')


def tooltip_visible():
    return TooltipContext._tooltip_window.get_visible()


#
# Fixtures
#


@pytest.fixture
def win(make_window):
    return make_window(SIMPLE)


@pytest.fixture
def url_win(make_window):
    return make_window(URLS)


@pytest.fixture
def tooltip_win(make_window):
    return make_window(TOOLTIPS)


@pytest.fixture
def find_win(make_window):
    return make_window(FIND)


class ClickRecorder(DotWidget):
    def __init__(self):
        DotWidget.__init__(self)
        self.clicks = []

    def on_click(self, element, event):
        self.clicks.append(element)
        return True


@pytest.fixture
def click_recorder_win(make_window):
    return make_window(SIMPLE, widget_class=ClickRecorder)


# (512, 480) is DotWindow's default width, narrower than the whole toolbar.
# The find entry used to land in the toolbar overflow, where it has no menu
# item, so find was unreachable and the "f" key focused an unrealized entry,
# logging a GTK critical on the next key press.
@pytest.fixture(params=[(512, 480), (300, 300)], ids=['default', 'narrow'])
def find_key_win(request, make_window):
    return make_window(SIMPLE, size=request.param)


def tool_button(win, action_name):
    for item in win.toolbar.get_children():
        if (
            isinstance(item, Gtk.ToolButton)
            and item.get_action_name() == 'win.' + action_name
        ):
            return item
    raise KeyError(action_name)


def button_sensitive(win, action_name):
    return tool_button(win, action_name).is_sensitive()


def open_overflow_menu(win):
    internal = []
    win.toolbar.forall(internal.append)
    (arrow,) = [child for child in internal if isinstance(child, Gtk.ToggleButton)]
    alloc = arrow.get_allocation()
    # The toolbar pops up its menu from the arrow's button-press handler
    press_widget(arrow, alloc.x + alloc.width / 2, alloc.y + alloc.height / 2)
    assert arrow.get_active()


#
# Load
#


def test_zoom_to_fit(win):
    w = win.dotwidget
    assert w.zoom_to_fit_on_resize
    assert w.x == approx(w.graph.width / 2)
    assert w.y == approx(w.graph.height / 2)
    assert len(w.graph.nodes) == 2
    assert len(w.graph.edges) == 1


#
# Mouse
#


def test_pan(win):
    w = win.dotwidget
    set_view(w, 100.0, 100.0, 2.0)
    drag(w, 100, 100, 150, 130)
    assert w.x == approx(100.0 - 50 / 2.0)
    assert w.y == approx(100.0 - 30 / 2.0)
    assert w.zoom_ratio == approx(2.0)
    assert isinstance(w.drag_action, actions.NullAction)
    assert w.history_back == []


def test_pan_middle_button(win):
    w = win.dotwidget
    set_view(w, 100.0, 100.0, 1.0)
    drag(w, 100, 100, 80, 90, button_=2)
    assert w.x == approx(120.0)
    assert w.y == approx(110.0)


@pytest.mark.parametrize('moved', [False, True])
def test_pan_release_after_last_motion(win, moved):
    # On a slow redraw, the pointer moves on between the last motion event and
    # the button release (issue 75)
    w = win.dotwidget
    set_view(w, 100.0, 100.0, 2.0)
    button(w, Gdk.EventType.BUTTON_PRESS, 100, 100)
    if moved:
        motion(w, 120, 110, Gdk.ModifierType.BUTTON1_MASK)
    button(
        w, Gdk.EventType.BUTTON_RELEASE, 150, 130, state=Gdk.ModifierType.BUTTON1_MASK
    )
    assert w.x == approx(100.0 - 50 / 2.0)
    assert w.y == approx(100.0 - 30 / 2.0)


def test_release_without_press(win):
    w = win.dotwidget
    set_view(w, 100.0, 100.0, 1.0)
    button(w, Gdk.EventType.BUTTON_RELEASE, 150, 130)
    assert (w.x, w.y) == (100.0, 100.0)


def test_zoom_drag(win):
    w = win.dotwidget
    set_view(w, 100.0, 100.0, 1.0)
    # Dragging up/left zooms in
    drag(w, 200, 200, 180, 190, state=Gdk.ModifierType.CONTROL_MASK)
    assert w.zoom_ratio == approx(1.005**30)
    assert not w.zoom_to_fit_on_resize
    # Dragging down/right zooms out
    drag(w, 200, 200, 220, 210, state=Gdk.ModifierType.CONTROL_MASK)
    assert w.zoom_ratio == approx(1.0)
    assert (w.x, w.y) == (100.0, 100.0)


def test_zoom_area(win):
    w = win.dotwidget
    set_view(w, 100.0, 100.0, 1.0)
    rect = w.get_allocation()
    gx0, gy0 = w.window2graph(100, 100)
    gx1, gy1 = w.window2graph(180, 140)
    drag(w, 100, 100, 180, 140, state=Gdk.ModifierType.SHIFT_MASK)
    assert w.zoom_ratio == approx(
        min(rect.width / (gx1 - gx0), rect.height / (gy1 - gy0))
    )
    assert w.x == approx((gx0 + gx1) / 2)
    assert w.y == approx((gy0 + gy1) / 2)


def test_zoom_area_draws_rectangle(win):
    w = win.dotwidget
    set_view(w, 100.0, 100.0, 1.0)
    outside = pixel(draw_now(w), 140, 120)
    button(w, Gdk.EventType.BUTTON_PRESS, 100, 100, state=Gdk.ModifierType.SHIFT_MASK)
    motion(w, 180, 140, Gdk.ModifierType.SHIFT_MASK | Gdk.ModifierType.BUTTON1_MASK)
    surface = draw_now(w)
    key(win, Gdk.KEY_Escape)
    # The selection is filled with translucent blue
    r, g, b = pixel(surface, 140, 120)
    assert b > r and b > g
    assert (r, g, b) != outside
    # and nothing is drawn beyond it
    assert pixel(surface, 200, 160) == pixel(draw_now(w), 200, 160)


@pytest.fixture
def fake_pointer(monkeypatch):
    """Make Gdk.Window.get_device_position, which motion hint events are
    resolved with, report the position given to the returned setter."""
    position = {}

    def get_device_position(window, device):
        return window, position['x'], position['y'], position['state']

    monkeypatch.setattr(Gdk.Window, 'get_device_position', get_device_position)

    def set_position(x, y, state=0):
        position.update(x=float(x), y=float(y), state=Gdk.ModifierType(state))

    return set_position


def test_pan_motion_hint(win, fake_pointer):
    w = win.dotwidget
    set_view(w, 100.0, 100.0, 2.0)
    button(w, Gdk.EventType.BUTTON_PRESS, 100, 100)
    # A hint event's coordinates are stale; the pointer position counts
    fake_pointer(150, 130, Gdk.ModifierType.BUTTON1_MASK)
    motion(w, 0, 0, Gdk.ModifierType.BUTTON1_MASK, is_hint=True)
    button(
        w, Gdk.EventType.BUTTON_RELEASE, 150, 130, state=Gdk.ModifierType.BUTTON1_MASK
    )
    assert w.x == approx(100.0 - 50 / 2.0)
    assert w.y == approx(100.0 - 30 / 2.0)


def test_hover_motion_hint(win, fake_pointer):
    w = win.dotwidget
    a = node(w, 'a')
    fake_pointer(*graph_to_window(w, a.x, a.y))
    motion(w, 0, 0, is_hint=True)
    assert w.highlight == {a}


def test_escape_aborts_drag(win):
    w = win.dotwidget
    set_view(w, 100.0, 100.0, 1.0)
    button(w, Gdk.EventType.BUTTON_PRESS, 100, 100, state=Gdk.ModifierType.SHIFT_MASK)
    motion(w, 150, 150, Gdk.ModifierType.SHIFT_MASK | Gdk.ModifierType.BUTTON1_MASK)
    assert isinstance(w.drag_action, actions.ZoomAreaAction)
    key(win, Gdk.KEY_Escape)
    assert isinstance(w.drag_action, actions.NullAction)
    assert (w.x, w.y, w.zoom_ratio) == (100.0, 100.0, 1.0)


@pytest.mark.parametrize(
    'direction, delta_y, factor',
    [
        (Gdk.ScrollDirection.UP, 0, DotWidget.ZOOM_INCREMENT),
        (Gdk.ScrollDirection.DOWN, 0, 1 / DotWidget.ZOOM_INCREMENT),
        (Gdk.ScrollDirection.SMOOTH, 2.0, 0.8),
    ],
    ids=['up', 'down', 'smooth'],
)
def test_scroll(win, direction, delta_y, factor):
    w = win.dotwidget
    set_view(w, 40.0, 50.0, 2.0)
    px, py = 150.0, 120.0
    before = w.window2graph(px, py)
    scroll(w, px, py, direction, delta_y)
    assert w.zoom_ratio == approx(2.0 * factor)
    # The point under the cursor stays put
    assert w.window2graph(px, py) == approx(before)


#
# Jumps
#


def test_click_edge_jumps_to_source(win):
    w = win.dotwidget
    mx, my = edge_midpoint(w)
    set_view(w, mx, my, 1.0)
    history = []
    w.connect('history', lambda widget, b, f: history.append((b, f)))

    click(w, *window_center(w))
    assert w.history_back == [(mx, my)]
    assert history == [(True, False)]
    assert win.back_action.get_enabled()
    assert not win.forward_action.get_enabled()

    wait_animation(w)
    a = node(w, 'a')
    assert w.x == approx(a.x)
    assert w.y == approx(a.y)
    assert w.zoom_ratio == approx(1.0)


def test_ctrl_click_edge_jumps_to_destination(win):
    w = win.dotwidget
    mx, my = edge_midpoint(w)
    set_view(w, mx, my, 1.0)
    # A Ctrl click (press and release without moving) is a zoom drag of zero
    # length, so the zoom doesn't change.
    click(w, *window_center(w), state=Gdk.ModifierType.CONTROL_MASK)
    wait_animation(w)
    b = node(w, 'b')
    assert w.x == approx(b.x)
    assert w.y == approx(b.y)


def test_click_empty_space(win):
    w = win.dotwidget
    set_view(w, -1000.0, -1000.0, 1.0)
    click(w, *window_center(w))
    assert w.history_back == []
    assert (w.x, w.y) == (-1000.0, -1000.0)


def test_back_forward(win):
    w = win.dotwidget
    mx, my = edge_midpoint(w)
    set_view(w, mx, my, 1.0)
    a = node(w, 'a')

    click(w, *window_center(w))
    wait_animation(w)

    win.back_action.activate(None)
    wait_animation(w)
    assert w.x == approx(mx)
    assert w.y == approx(my)
    assert not win.back_action.get_enabled()
    assert win.forward_action.get_enabled()

    win.forward_action.activate(None)
    wait_animation(w)
    assert w.x == approx(a.x)
    assert w.y == approx(a.y)
    assert win.back_action.get_enabled()
    assert not win.forward_action.get_enabled()


@pytest.mark.parametrize('zoom', [1.0, 4.0])
@pytest.mark.parametrize('offset, hit', [(8, True), (14, False)])
def test_hit_radius_is_constant_in_screen_space(win, zoom, offset, hit):
    # Regression test for d2066a4: the hit radius is 10 pixels whatever the
    # zoom level.
    w = win.dotwidget
    mx, my = edge_midpoint(w)
    cx, cy = window_center(w)
    set_view(w, mx, my, zoom)
    click(w, cx + offset, cy)
    w.animation.stop()
    assert bool(w.history_back) == hit


def test_on_click_overrides_default(click_recorder_win):
    w = click_recorder_win.dotwidget
    mx, my = edge_midpoint(w)
    set_view(w, mx, my, 1.0)
    click(w, *window_center(w))
    assert w.clicks == [w.graph.edges[0]]
    # The default jump didn't happen
    assert w.history_back == []
    assert isinstance(w.animation, animation.NoAnimation)


#
# URLs
#


def test_click_node_with_url(url_win):
    w = url_win.dotwidget
    a = node(w, 'a')
    set_view(w, a.x, a.y, 1.0)
    clicked = []
    w.connect('clicked', lambda widget, url, event: clicked.append(url))
    click(w, *window_center(w))
    assert clicked == ['http://example.com/a']
    assert w.history_back == []


def test_hover_url_highlights(url_win):
    w = url_win.dotwidget
    a = node(w, 'a')
    set_view(w, a.x, a.y, 1.0)
    motion(w, *window_center(w))
    assert w.highlight == {a}
    motion(w, 1, 1)
    assert w.highlight is None


#
# Hover
#


def test_tooltip_custom_widgets(tooltip_win):
    # The API that sample_custom_tooltip.py uses
    image = Gtk.Image()
    TooltipContext.add_widget('test_image', image)
    try:
        assert TooltipContext.get_widget('test_image') is image
        assert image in TooltipContext._tooltip_box.get_children()
    finally:
        TooltipContext.remove_widget('test_image')
    assert image not in TooltipContext._tooltip_box.get_children()
    with pytest.raises(KeyError):
        TooltipContext.get_widget('test_image')
    assert tooltip_label() in TooltipContext._tooltip_box.get_children()


def test_node_tooltip_is_plain_text(tooltip_win):
    # Regression test for 233a70d
    w = tooltip_win.dotwidget
    a = node(w, 'a')
    set_view(w, a.x, a.y, 1.0)
    motion(w, *window_center(w))
    assert w.highlight == {a}
    assert tooltip_visible()
    label = tooltip_label()
    assert not label.get_use_markup()
    assert label.get_text() == '<b>bold</b> & <i>not markup</i>'


def test_edge_tooltip(tooltip_win):
    w = tooltip_win.dotwidget
    mx, my = edge_midpoint(w)
    set_view(w, mx, my, 1.0)
    motion(w, *window_center(w))
    assert tooltip_visible()
    assert tooltip_label().get_text() == 'edge tip'


def test_tooltip_hides_when_leaving(tooltip_win):
    w = tooltip_win.dotwidget
    a = node(w, 'a')
    set_view(w, a.x, a.y, 1.0)
    motion(w, *window_center(w))
    assert tooltip_visible()
    motion(w, 1, 1)
    assert not tooltip_visible()
    assert w.highlight is None


#
# Keyboard
#


def test_arrows_pan(win):
    w = win.dotwidget
    set_view(w, 0.0, 0.0, 2.0)
    step = DotWidget.POS_INCREMENT / 2.0
    # Each key press starts from where the previous one left off
    for keyval, expected in (
        (Gdk.KEY_Left, (-step, 0.0)),
        (Gdk.KEY_Right, (0.0, 0.0)),
        (Gdk.KEY_Up, (0.0, -step)),
        (Gdk.KEY_Down, (0.0, 0.0)),
    ):
        key(win, keyval)
        assert (w.x, w.y) == approx(expected), Gdk.keyval_name(keyval)


def test_shift_arrow_keys(win):
    w = win.dotwidget
    set_view(w, 0.0, 0.0, 2.0)
    rect = w.get_allocation()
    assert rect.width != rect.height
    dx = DotWidget.PAGE_INCREMENT * rect.width / 2.0
    dy = DotWidget.PAGE_INCREMENT * rect.height / 2.0
    # Each key press starts from where the previous one left off
    for keyval, expected in (
        (Gdk.KEY_Left, (-dx, 0.0)),
        (Gdk.KEY_Right, (0.0, 0.0)),
        (Gdk.KEY_Up, (0.0, -dy)),
        (Gdk.KEY_Down, (0.0, 0.0)),
    ):
        key(win, keyval, Gdk.ModifierType.SHIFT_MASK)
        assert (w.x, w.y) == approx(expected), Gdk.keyval_name(keyval)


_inc = DotWidget.ZOOM_INCREMENT


@pytest.mark.parametrize(
    'keyval, factor',
    [
        pytest.param(keyval, factor, id=Gdk.keyval_name(keyval))
        for keyval, factor in (
            (Gdk.KEY_Page_Up, _inc),
            (Gdk.KEY_plus, _inc),
            (Gdk.KEY_equal, _inc),
            (Gdk.KEY_KP_Add, _inc),
            (Gdk.KEY_Page_Down, 1 / _inc),
            (Gdk.KEY_minus, 1 / _inc),
            (Gdk.KEY_KP_Subtract, 1 / _inc),
        )
    ],
)
def test_zoom_keys(win, keyval, factor):
    w = win.dotwidget
    set_view(w, 10.0, 20.0, 1.0)
    key(win, keyval)
    assert w.zoom_ratio == approx(factor)
    assert (w.x, w.y) == (10.0, 20.0)


def test_zoom_to_fit_key(win):
    w = win.dotwidget
    set_view(w, 0.0, 0.0, 10.0)
    key(win, Gdk.KEY_w)
    assert w.zoom_to_fit_on_resize
    assert w.x == approx(w.graph.width / 2)
    assert w.y == approx(w.graph.height / 2)


def test_toggle_toolbar(win):
    toolbar = win.toolbar
    assert toolbar.get_visible()
    key(win, Gdk.KEY_t)
    assert not toolbar.get_visible()
    key(win, Gdk.KEY_t)
    assert toolbar.get_visible()


def test_quit(win):
    destroyed = []
    win.connect('destroy', lambda w: destroyed.append(True))
    key(win, Gdk.KEY_q)
    assert destroyed == [True]


def test_find_entry_visible(find_key_win):
    assert find_key_win.textentry.get_mapped()


def test_find_key_focuses_entry(find_key_win):
    key(find_key_win, Gdk.KEY_f)
    assert find_key_win.get_focus() is find_key_win.textentry
    # Typing now goes to the entry
    key(find_key_win, Gdk.KEY_a)
    assert find_key_win.textentry.get_text() == 'a'


#
# Toolbar
#


def test_zoom_actions(win):
    w = win.dotwidget

    def action(name):
        win.actiongroup.activate_action(name, None)

    inc = DotWidget.ZOOM_INCREMENT
    set_view(w, 0.0, 0.0, 1.0)
    action('zoom-in')
    assert w.zoom_ratio == approx(inc)
    action('zoom-out')
    action('zoom-out')
    assert w.zoom_ratio == approx(1 / inc)
    action('zoom-100')
    assert w.zoom_ratio == approx(1.0)
    action('zoom-fit')
    assert w.zoom_to_fit_on_resize


def test_history_buttons_initially_disabled(win):
    assert not win.back_action.get_enabled()
    assert not win.forward_action.get_enabled()
    assert not button_sensitive(win, 'back')
    assert not button_sensitive(win, 'forward')
    assert button_sensitive(win, 'reload')


def test_overflow_menu(make_window):
    # In a narrow window most buttons overflow into the toolbar menu, whose
    # items must follow the action state and activate the action.
    win = make_window(SIMPLE, size=(300, 300))
    w = win.dotwidget
    open_overflow_menu(win)

    back = tool_button(win, 'back').get_proxy_menu_item('gtk-tool-button-menu-id')
    assert back.get_mapped()
    assert not back.get_sensitive()
    win.back_action.set_enabled(True)
    assert back.get_sensitive()

    zoom_in = tool_button(win, 'zoom-in').get_proxy_menu_item('gtk-tool-button-menu-id')
    zoom_ratio = w.zoom_ratio
    zoom_in.activate()
    pump()
    assert w.zoom_ratio == approx(zoom_ratio * DotWidget.ZOOM_INCREMENT)


#
# Find
#


def test_find(find_win):
    win = find_win
    w = win.dotwidget
    entry = win.textentry
    apple, apricot = node(w, 'apple'), node(w, 'apricot')

    entry.set_text('ap')
    pump()
    assert set(w.highlight) == {apple, apricot}
    assert win.find_count.get_label() == '2 nodes found'

    # Hovering doesn't change the search highlight
    banana = node(w, 'banana')
    set_view(w, banana.x, banana.y, 1.0)
    motion(w, *window_center(w))
    assert set(w.highlight) == {apple, apricot}

    entry.activate()
    wait_animation(w)
    assert w.x == approx(apple.x)
    assert w.y == approx(apple.y)
    assert button_sensitive(win, 'find-next')

    win.actiongroup.activate_action('find-next', None)
    wait_animation(w)
    assert w.x == approx(apricot.x)
    assert w.y == approx(apricot.y)
    assert not button_sensitive(win, 'find-next')

    entry.set_text('')
    pump()
    assert w.highlight is None
    assert win.find_count.get_label() == ''


@pytest.mark.parametrize('toolbar', [True, False], ids=['toolbar', 'no-toolbar'])
def test_find_next_key(find_win, toolbar):
    win = find_win
    w = win.dotwidget
    entry = win.textentry
    apple, apricot = node(w, 'apple'), node(w, 'apricot')

    # Nothing to move to until the search is activated
    win.set_focus(entry)
    entry.set_text('ap')
    key(win, Gdk.KEY_F3)
    assert w.history_back == []

    entry.activate()
    wait_animation(w)
    assert (w.x, w.y) == approx((apple.x, apple.y))

    # The entry keeps the focus after Enter
    assert win.get_focus() is entry
    if not toolbar:
        win.set_focus(w)
        win.toolbar.set_visible(False)
    key(win, Gdk.KEY_F3)
    wait_animation(w)
    assert (w.x, w.y) == approx((apricot.x, apricot.y))
    assert entry.get_text() == 'ap'

    # No more results
    history = list(w.history_back)
    key(win, Gdk.KEY_F3)
    assert w.history_back == history


def test_find_no_match(find_win):
    win = find_win
    entry = win.textentry
    entry.set_text('cherry')
    pump()
    assert win.dotwidget.highlight == []
    assert win.find_count.get_label() == ''
    entry.activate()
    pump()
    assert win.dotwidget.history_back == []


def test_find_invalid_regex(find_win, capsys):
    # Happens routinely while typing, e.g. "a(" on the way to "a(b)"
    win = find_win
    win.textentry.set_text('a(')
    pump()
    assert win.dotwidget.highlight == []
    win.textentry.activate()
    pump()
    assert win.dotwidget.history_back == []
    assert 're.compile() failed' in capsys.readouterr().err


def test_find_activate_empty_returns_focus(find_win):
    win = find_win
    entry = win.textentry
    win.set_focus(entry)
    entry.set_text('ap')
    pump()
    entry.set_text('')
    entry.activate()
    pump()
    assert win.dotwidget.highlight is None
    assert win.get_focus() is win.dotwidget


#
# Files
#


def rewrite(path, dotcode):
    """Rewrite `path`, making sure the mtime changes even on file systems
    with a coarse timestamp resolution."""
    mtime_ns = path.stat().st_mtime_ns + 10**9
    path.write_bytes(dotcode)
    os.utime(path, ns=(mtime_ns, mtime_ns))


@pytest.fixture
def file_win(make_window, tmp_path):
    path = tmp_path / 'g.dot'
    path.write_bytes(SIMPLE)
    win = make_window(b'digraph {}')
    win.open_file(str(path))
    pump()
    win.path = path
    return win


def test_open_file(file_win):
    win = file_win
    w = win.dotwidget
    assert win.get_title() == 'g.dot - Dot Viewer'
    assert w.openfilename == str(win.path)
    assert len(w.graph.nodes) == 2
    assert w.zoom_to_fit_on_resize


def test_open_missing_file(file_win, tmp_path):
    win = file_win
    win.open_file(str(tmp_path / 'missing.dot'))
    assert len(win.errors) == 1
    assert 'missing.dot' in win.errors[0]
    # The previous graph stays
    assert win.dotwidget.openfilename == str(win.path)
    assert len(win.dotwidget.graph.nodes) == 2


def test_open_broken_file(file_win, tmp_path):
    win = file_win
    broken = tmp_path / 'broken.dot'
    broken.write_bytes(b'digraph { a -> }')
    win.open_file(str(broken))
    assert len(win.errors) == 1
    # The previous graph stays, and can still be reloaded
    assert win.get_title() == 'g.dot - Dot Viewer'
    assert win.dotwidget.openfilename == str(win.path)
    rewrite(win.path, THREE)
    win.dotwidget.reload()
    assert len(win.dotwidget.graph.nodes) == 3


def _reload_key(win):
    key(win, Gdk.KEY_r)


def _reload_action(win):
    win.actiongroup.activate_action('reload', None)
    pump()


@pytest.mark.parametrize(
    'trigger', [_reload_key, _reload_action], ids=['key', 'action']
)
def test_reload(file_win, trigger):
    win = file_win
    w = win.dotwidget
    set_view(w, 5.0, 6.0, 2.0)
    w.history_back.append((1.0, 2.0))
    rewrite(win.path, THREE)
    trigger(win)
    assert len(w.graph.nodes) == 3
    # The view isn't reset
    assert (w.x, w.y, w.zoom_ratio) == (5.0, 6.0, 2.0)
    assert w.history_back == []


def test_auto_reload(file_win):
    win = file_win
    w = win.dotwidget
    rewrite(win.path, THREE)
    # The first poll that sees a new mtime waits, in case the file is still
    # being written
    w.update()
    assert len(w.graph.nodes) == 2
    w.update()
    assert len(w.graph.nodes) == 3
    # Nothing changed since
    graph = w.graph
    w.update()
    assert w.graph is graph


def test_reload_syntax_error(file_win):
    win = file_win
    w = win.dotwidget
    rewrite(win.path, b'digraph { a -> }')
    w.reload()
    assert len(win.errors) == 1
    assert 'syntax error' in win.errors[0]
    assert len(w.graph.nodes) == 2


@pytest.mark.parametrize(
    'script, message',
    [
        ('kill -SEGV $$', '%s crashed: Segmentation fault'),
        ('echo oops >&2; kill -SEGV $$', 'oops\n%s crashed: Segmentation fault'),
        ('exit 3', '%s failed with exit status 3'),
        ('echo oops >&2; exit 3', 'oops'),
    ],
)
def test_failing_filter(win, tmp_path, script, message):
    path = tmp_path / 'filter'
    path.write_text('#!/bin/sh\nulimit -c 0\ncat >/dev/null\n%s\n' % script)
    path.chmod(0o755)
    win.set_filter(str(path))
    assert not win.dotwidget.set_dotcode(b'digraph { a }')
    assert win.errors == [message.replace('%s', str(path))]


@pytest.fixture
def error_win(file_win):
    # Use the real error_dialog
    del file_win.error_dialog
    return file_win


def error_close_button(win):
    internal = []
    win.error_bar.forall(internal.append)
    while internal:
        widget = internal.pop()
        if isinstance(widget, Gtk.Button):
            return widget
        if isinstance(widget, Gtk.Container):
            widget.forall(internal.append)
    raise AssertionError('no close button')


def test_error_bar_follows_auto_reload(error_win):
    win = error_win
    w = win.dotwidget
    assert not win.error_bar.get_visible()
    rewrite(win.path, b'digraph { a -> }')
    w.update()
    w.update()
    pump()
    assert win.error_bar.get_mapped()
    assert win.error_label.get_mapped()
    assert 'syntax error' in win.error_label.get_text()
    assert len(w.graph.nodes) == 2
    # Fixing the file is enough
    rewrite(win.path, THREE)
    w.update()
    w.update()
    pump()
    assert not win.error_bar.get_visible()
    assert len(w.graph.nodes) == 3


def test_error_bar_close(error_win):
    win = error_win
    win.error_dialog('oops')
    pump()
    assert win.error_bar.get_mapped()
    # Showing an error doesn't take the focus
    assert win.get_focus() is win.dotwidget
    close = error_close_button(win)
    close.grab_focus()
    close.clicked()
    pump()
    assert not win.error_bar.get_visible()
    # The keyboard shortcuts still work
    assert win.get_focus() is win.dotwidget


def test_error_bar_keeps_typing_focus(error_win):
    win = error_win
    win.set_focus(win.textentry)
    win.error_dialog('oops')
    win.dotwidget.reload()
    pump()
    assert not win.error_bar.get_visible()
    assert win.get_focus() is win.textentry


def show_error(win, message):
    """Show an error, wait until it's laid out, and return the scroll range."""
    win.error_dialog(message)
    scroller = win.error_label.get_ancestor(Gtk.ScrolledWindow)
    adjustment = scroller.get_vadjustment()
    pump(lambda: adjustment.get_page_size() > 1)
    return adjustment


def test_error_bar_at_the_bottom(error_win):
    win = error_win
    show_error(win, 'oops')
    bar = win.error_bar.get_allocation()
    graph = win.dotwidget.get_allocation()
    assert bar.y >= graph.y + graph.height


@pytest.mark.parametrize(
    'message', ['oops', 'long_directory_name/' * 12], ids=['short', 'wrapped']
)
def test_error_bar_fits_message(error_win, message):
    adjustment = show_error(error_win, message)
    # The label is as high as its wrapped text, and visible without scrolling
    label = error_win.error_label
    _, height = label.get_preferred_height_for_width(label.get_allocated_width())
    assert adjustment.get_upper() >= height
    assert adjustment.get_page_size() == adjustment.get_upper()


@pytest.mark.parametrize(
    'message', ['word ' * 1000, 'error\n' * 1000], ids=['wrapped', 'lines']
)
def test_error_bar_long_message(error_win, message):
    win = error_win
    size = win.get_size()
    adjustment = show_error(win, message)
    # It scrolls, instead of growing the window or hiding the graph
    assert adjustment.get_upper() > adjustment.get_page_size()
    assert win.get_size() == size
    assert win.error_bar.get_allocated_height() < size.height / 2


def test_error_bar_shortens_message(error_win):
    win = error_win
    win.error_dialog('first\n' + 'warning\n' * 10000 + 'last')
    text = win.error_label.get_text()
    assert text.startswith('first\nwarning\n')
    assert '\n…\n' in text
    assert text.endswith('warning\nlast')
    assert len(text) < 2100


def test_error_bar_with_partial_output(error_win, tmp_path):
    # The filter can fail and still output a graph: show both
    win = error_win
    path = tmp_path / 'filter'
    path.write_text(
        '#!/bin/sh\n[ "$1" = -V ] && exec dot -V\ndot "$@"\necho oops >&2\nexit 1\n'
    )
    path.chmod(0o755)
    win.set_filter(str(path))
    win.set_dotcode(THREE)
    assert len(win.dotwidget.graph.nodes) == 3
    assert win.error_label.get_text() == 'oops'
    assert win.error_bar.get_visible()
    # Loading xdot directly also hides the previous error
    xdotcode = subprocess.check_output(['dot', '-Txdot'], input=SIMPLE)
    win.set_xdotcode(xdotcode)
    assert not win.error_bar.get_visible()


def test_missing_filter(file_win):
    win = file_win
    w = win.dotwidget
    win.set_filter('no-such-graphviz-filter')
    w.reload()
    assert win.errors == ['no-such-graphviz-filter: No such file or directory']
    assert len(w.graph.nodes) == 2


#
# Export
#


def test_export_file(file_win, tmp_path):
    win = file_win
    win.export_file(str(tmp_path / 'out'), 'svg')
    assert (tmp_path / 'out.svg').read_bytes().startswith(b'<?xml')
    win.export_file(str(tmp_path / 'out2.svg'), 'svg')
    assert (tmp_path / 'out2.svg').exists()
    assert not (tmp_path / 'out2.svg.svg').exists()


def test_export_dialog(file_win, tmp_path, monkeypatch):
    seen = []

    def run(chooser):
        seen.append((chooser.get_current_name(), chooser.get_filter().get_name()))
        return Gtk.ResponseType.OK

    monkeypatch.setattr(Gtk.FileChooserDialog, 'run', run)
    monkeypatch.setattr(
        Gtk.FileChooserDialog,
        'get_filename',
        lambda chooser: str(tmp_path / 'exported'),
    )
    file_win.actiongroup.activate_action('export', None)
    pump()
    assert seen == [('g', 'PNG image')]
    assert (tmp_path / 'exported.png').read_bytes().startswith(b'\x89PNG')


@pytest.fixture
def fake_export_dialog(monkeypatch, tmp_path):
    """Make the export dialog answer OK with tmp_path/exported, and record
    the name it suggested."""
    seen = []

    def run(chooser):
        seen.append(chooser.get_current_name())
        return Gtk.ResponseType.OK

    monkeypatch.setattr(Gtk.FileChooserDialog, 'run', run)
    monkeypatch.setattr(
        Gtk.FileChooserDialog,
        'get_filename',
        lambda chooser: str(tmp_path / 'exported'),
    )
    return seen


def test_export_without_file(win, fake_export_dialog, tmp_path):
    # As with `xdot -`: there is no file to export from, nor a name to suggest
    win.actiongroup.activate_action('export', None)
    pump()
    assert fake_export_dialog == ['']
    assert (tmp_path / 'exported.png').read_bytes().startswith(b'\x89PNG')


def test_export_xdot_without_file(make_window, fake_export_dialog, tmp_path):
    # As with `xdot -n -`
    win = make_window(b'digraph {}')
    win.set_filter(None)
    win.set_dotcode(subprocess.check_output(['dot', '-Txdot'], input=SIMPLE))
    pump()
    assert len(win.dotwidget.graph.nodes) == 2
    win.actiongroup.activate_action('export', None)
    pump()
    assert (tmp_path / 'exported.png').read_bytes().startswith(b'\x89PNG')


def test_export_shown_graph(file_win, tmp_path):
    # What is exported is the graph shown, even if the file has changed since
    shown = len(file_win.dotwidget.graph.nodes)
    file_win.path.write_bytes(b'digraph { x -> y -> z }')
    file_win.export_file(str(tmp_path / 'out'), 'plain')
    nodes = [
        line
        for line in (tmp_path / 'out.plain').read_text().splitlines()
        if line.startswith('node ')
    ]
    assert len(nodes) == shown


def test_export_nothing(make_window, monkeypatch):
    win = make_window(b'not a graph')
    assert win.errors
    assert win.dotwidget.dotcode is None

    def run(chooser):
        raise AssertionError('no dialog expected')

    monkeypatch.setattr(Gtk.FileChooserDialog, 'run', run)
    win.actiongroup.activate_action('export', None)
    pump()


def test_export_without_filter(make_window, tmp_path):
    # As with `xdot -n file.xdot`
    path = tmp_path / 'g.xdot'
    path.write_bytes(subprocess.check_output(['dot', '-Txdot'], input=SIMPLE))
    win = make_window(b'digraph {}')
    win.set_filter(None)
    win.open_file(str(path))
    pump()
    assert len(win.dotwidget.graph.nodes) == 2
    win.export_file(str(tmp_path / 'out'), 'svg')
    assert (tmp_path / 'out.svg').exists()


#
# More view changes
#


def test_resize_refits(win):
    w = win.dotwidget

    def resize(width, height):
        old = w.get_allocated_width()
        win.resize(width, height)
        pump(lambda: w.get_allocated_width() != old)
        pump()

    zoom = w.zoom_ratio
    resize(320, 240)
    assert w.zoom_ratio < zoom
    assert w.zoom_to_fit_on_resize

    # After zooming by hand, resizing leaves the zoom alone
    key(win, Gdk.KEY_plus)
    zoom = w.zoom_ratio
    resize(640, 480)
    assert w.zoom_ratio == zoom


def test_zoom_area_click(win):
    # A Shift click is a zoom area of zero size, which zooms in a step
    w = win.dotwidget
    set_view(w, -1000.0, -1000.0, 1.0)
    click(w, *window_center(w), state=Gdk.ModifierType.SHIFT_MASK)
    assert w.zoom_ratio == approx(DotWidget.ZOOM_INCREMENT)
    assert (w.x, w.y) == approx((-1000.0, -1000.0))


class FakeZoomGesture:
    def __init__(self, point, x=0.0, y=0.0):
        self.point = (point, x, y)

    def get_point(self):
        return self.point


def test_pinch_zoom(win):
    w = win.dotwidget
    set_view(w, 40.0, 50.0, 1.0)
    px, py = 150.0, 120.0
    before = w.window2graph(px, py)
    # Scale changes are damped to the cube root
    w.on_scale_changed(FakeZoomGesture(True, px, py), 8.0)
    assert w.zoom_ratio == approx(2.0)
    assert w.window2graph(px, py) == approx(before)


def test_pinch_zoom_without_point(win):
    w = win.dotwidget
    set_view(w, 40.0, 50.0, 1.0)
    w.on_scale_changed(FakeZoomGesture(False), 8.0)
    assert w.zoom_ratio == approx(2.0)
    assert (w.x, w.y) == (40.0, 50.0)


def test_right_click_does_nothing(win):
    w = win.dotwidget
    mx, my = edge_midpoint(w)
    set_view(w, mx, my, 1.0)
    click(w, *window_center(w), button_=3)
    assert w.history_back == []
    assert (w.x, w.y) == (mx, my)


#
# Edge URLs
#


def _edge_tail(e):
    return e.points[0]


def _edge_head(e):
    return e.points[-1]


def _edge_middle(e):
    (x0, y0), (x1, y1) = e.points[0], e.points[-1]
    return 0.5 * (x0 + x1), 0.5 * (y0 + y1)


@pytest.mark.parametrize(
    'where, url',
    [
        (_edge_tail, 'tail'),
        (_edge_head, 'head'),
        (_edge_middle, 'body'),
    ],
    ids=['tail', 'head', 'body'],
)
def test_click_edge_url(make_window, where, url):
    win = make_window(EDGE_URLS)
    w = win.dotwidget
    e = w.graph.edges[0]
    # pos lists the points from tail (a) to head (b)
    a, b = node(w, 'a'), node(w, 'b')
    assert abs(e.points[0][1] - a.y) < abs(e.points[0][1] - b.y)
    set_view(w, *edge_midpoint(w), 1.0)
    clicked = []
    w.connect('clicked', lambda widget, url, event: clicked.append(url))
    click(w, *graph_to_window(w, *where(e)))
    assert clicked == [url]
    assert w.history_back == []


#
# Window API
#


def test_window_set_xdotcode(win):
    w = win.dotwidget
    set_view(w, 0.0, 0.0, 10.0)
    xdotcode = subprocess.check_output(['dot', '-Txdot'], input=THREE)
    win.set_xdotcode(xdotcode, 'three.xdot')
    pump()
    assert len(w.graph.nodes) == 3
    assert win.get_title() == 'three.xdot - Dot Viewer'
    assert w.zoom_to_fit_on_resize
    assert w.x == approx(w.graph.width / 2)
    assert w.y == approx(w.graph.height / 2)


#
# Printing
#


def test_print(win, monkeypatch):
    w = win.dotwidget
    calls = []

    def run(op, action, parent):
        calls.append((action, parent, op.get_print_settings()))
        # What the print dialog would do
        op.set_print_settings(Gtk.PrintSettings())
        return Gtk.PrintOperationResult.APPLY

    monkeypatch.setattr(Gtk.PrintOperation, 'run', run)
    monkeypatch.setattr(DotWidget, 'print_settings', None)
    key(win, Gdk.KEY_p)
    assert calls == [(Gtk.PrintOperationAction.PRINT_DIALOG, win, None)]
    settings = w.print_settings
    assert settings is not None
    # The settings are reused next time
    key(win, Gdk.KEY_p)
    assert calls[1][2] is settings


def test_print_page_setup(win, monkeypatch):
    w = win.dotwidget
    calls = []

    def run(op, action, parent):
        calls.append((op.get_embed_page_setup(), op.get_default_page_setup()))
        # What the print dialog would do
        page_setup = Gtk.PageSetup()
        page_setup.set_orientation(Gtk.PageOrientation.LANDSCAPE)
        op.set_default_page_setup(page_setup)
        return Gtk.PrintOperationResult.APPLY

    monkeypatch.setattr(Gtk.PrintOperation, 'run', run)
    key(win, Gdk.KEY_p)
    # Without an embedded page setup the dialog can't change the orientation
    assert calls == [(True, None)]
    page_setup = w.page_setup
    assert page_setup.get_orientation() == Gtk.PageOrientation.LANDSCAPE
    # The page setup is reused next time
    key(win, Gdk.KEY_p)
    assert calls[1] == (True, page_setup)


def test_print_error(win, monkeypatch, tmp_path):
    run = Gtk.PrintOperation.run

    def export(op, action, parent):
        # Fail for real, but without the print dialog
        op.set_export_filename(str(tmp_path / 'missing' / 'out.pdf'))
        return run(op, Gtk.PrintOperationAction.EXPORT, parent)

    monkeypatch.setattr(Gtk.PrintOperation, 'run', export)
    key(win, Gdk.KEY_p)
    assert len(win.errors) == 1
    assert win.errors[0]
    assert win.dotwidget.print_settings is None


@pytest.mark.parametrize('width_factor, height_factor', [(0.5, 1), (1, 0.5)])
def test_print_draws_page(win, width_factor, height_factor):
    w = win.dotwidget
    # Zoom in until the graph background extends beyond the view on all sides.
    w.zoom_image(50, center=True)
    rect = w.get_allocation()
    surface = cairo.RecordingSurface(cairo.CONTENT_COLOR_ALPHA, None)

    class FakePrintContext:
        def get_cairo_context(self):
            return cairo.Context(surface)

        def get_width(self):
            return rect.width * width_factor

        def get_height(self):
            return rect.height * height_factor

    op = Gtk.PrintOperation()
    context = FakePrintContext()
    assert w.begin_print(op, context)
    w.draw_page(op, context, 0)

    # Either page shape should fit the visible part at half size, centered.
    x, y, width, height = surface.ink_extents()
    # Cairo rounds both edges of the ink bounds out to whole pixels.
    assert width == approx(rect.width / 2, abs=2)
    assert height == approx(rect.height / 2, abs=2)
    assert x + width / 2 == approx(context.get_width() / 2, abs=1)
    assert y + height / 2 == approx(context.get_height() / 2, abs=1)
