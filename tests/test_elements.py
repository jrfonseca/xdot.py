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

"""Tests for the graph model in xdot.ui.elements: drawing order, highlight
and clipping decisions, and hit-testing, checked on graphs laid out by
Graphviz and drawn onto an off-screen Cairo surface."""

import sys
from pathlib import Path

import cairo
import pytest

from xdot.ui import elements
from xdot.ui.pen import Pen


@pytest.fixture
def graph(make_window):
    """Lay out dot code and return the resulting Graph."""

    def layout(dotcode):
        window = make_window(dotcode)
        assert not window.errors
        return window.dotwidget.graph

    return layout


@pytest.fixture
def cr():
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 16, 16)
    return cairo.Context(surface)


@pytest.fixture
def draws(monkeypatch, cr):
    """Record (element, highlight, bounding) for each node and edge drawn
    onto `cr`, ignoring the window's own on-screen draws."""
    calls = []

    def recorder(cls):
        original = cls._draw

        def _draw(self, context, highlight, bounding):
            if context is cr:
                calls.append((self, highlight, bounding))
            original(self, context, highlight, bounding)

        return _draw

    monkeypatch.setattr(elements.Node, '_draw', recorder(elements.Node))
    monkeypatch.setattr(elements.Edge, '_draw', recorder(elements.Edge))
    return calls


def node(graph, name):
    for n in graph.nodes:
        if n.id.decode() == name:
            return n
    raise KeyError(name)


EVERYWHERE = (-1e6, -1e6, 1e6, 1e6)


@pytest.mark.parametrize(
    'outputorder, first',
    [
        ('breadthfirst', elements.Node),
        ('nodesfirst', elements.Node),
        ('edgesfirst', elements.Edge),
    ],
)
def test_outputorder(graph, cr, draws, outputorder, first):
    g = graph(b'digraph { outputorder=%s; a -> b }' % outputorder.encode())
    g.draw(cr)
    kinds = [type(element) for element, _, _ in draws]
    assert kinds[0] is first
    assert kinds.count(elements.Node) == 2
    assert kinds.count(elements.Edge) == 1


def test_highlight_edge_highlights_its_nodes(graph, cr, draws):
    g = graph(b'digraph { a -> b; c }')
    (edge,) = g.edges
    g.draw(cr, highlight_items={edge})
    highlighted = {element for element, highlight, _ in draws if highlight}
    assert highlighted == {edge, node(g, 'a'), node(g, 'b')}


def test_highlight_node_highlights_its_edges(graph, cr, draws):
    g = graph(b'digraph { a -> b; c }')
    (edge,) = g.edges
    g.draw(cr, highlight_items={node(g, 'a')})
    highlighted = {element for element, highlight, _ in draws if highlight}
    assert highlighted == {edge, node(g, 'a')}


@pytest.mark.parametrize('highlight', [0, 1, 2, 3])
def test_highlighted_edges_on_top(graph, cr, draws, highlight):
    g = graph(Path(__file__).with_name('issue_79.dot').read_bytes())
    others = list(g.edges)
    edge = others.pop(highlight)
    g.draw(cr, highlight_items=[edge])
    drawn = [element for element, _, _ in draws if isinstance(element, elements.Edge)]
    # The other edges stay in order
    assert drawn == [*others, edge]


def test_bounding_dropped_when_graph_fully_visible(graph, cr, draws):
    # Text has unbounded height, so only an unlabelled graph fits entirely
    g = graph(b'digraph { node [label=""]; a -> b }')
    g.draw(cr, bounding=EVERYWHERE)
    assert draws
    assert all(bounding is None for _, _, bounding in draws)


def test_bounding_kept_when_graph_partly_visible(graph, cr, draws):
    # Labels have unbounded height, so lay the nodes out side by side
    g = graph(b'digraph { rankdir=LR; a -> b }')
    a = node(g, 'a')
    bounding = (a.x - 1, a.y - 1, a.x + 1, a.y + 1)
    g.draw(cr, bounding=bounding)
    assert [element for element, _, _ in draws] == [a]
    assert draws[0][2] == bounding


def test_draw_outside_bounding(graph, cr, draws):
    g = graph(b'digraph { a -> b }')
    _x0, _y0, x1, y1 = g.bounding
    far = (x1 + 100, y1 + 100, x1 + 200, y1 + 200)
    g.draw(cr, bounding=far)
    a = node(g, 'a')
    a.draw(cr, bounding=far)
    assert draws == []
    a.draw(cr)
    assert draws == [(a, False, None)]


def test_get_text(graph):
    g = graph(b'digraph { a; b [label=""] }')
    assert node(g, 'a').get_text() == 'a'
    assert node(g, 'b').get_text() is None


def test_label_backslashes(graph):
    with open('tests/label_backslashes.dot', 'rb') as fp:
        g = graph(fp.read())
    shapes = list(g.shapes)
    for element in g.nodes + g.edges:
        shapes += element.shapes
    texts = [shape.t for shape in shapes if isinstance(shape, elements.TextShape)]
    for name in 'graph', 'cluster', 'node', 'edge', 'head', 'tail':
        assert 'C:\\%s\\x' % name in texts
    assert texts.count('second line') == 6


def test_tooltip_newlines(graph):
    with open('tests/pull_128.dot', 'rb') as fp:
        g = graph(fp.read())
    # Like in Graphviz's SVG output, only \n, \l and \r are line breaks
    assert node(g, 'Src').tooltip == 'S×o"u\nrtce'
    assert node(g, 'Dst').tooltip == 'Destination'
    (edge,) = g.edges
    assert edge.tooltip == 'To×ol\ntip'


def test_get_size(graph):
    g = graph(b'digraph { a }')
    assert g.get_size() == (g.width, g.height)


def test_repr(graph):
    g = graph(b'digraph { a -> b }')
    (edge,) = g.edges
    a, b = node(g, 'a'), node(g, 'b')
    assert repr(a) == '<Node %s>' % a.id
    assert repr(edge) == '<Edge %r -> %r>' % (a, b)


@pytest.mark.parametrize('fontsize', [14, 48])
@pytest.mark.parametrize('width', [100, 5], ids=['fits', 'shrunk'])
def test_text_sits_on_baseline(fontsize, width):
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 100, 100)
    pen = Pen()
    pen.fontsize = fontsize
    baseline = 80
    # 'H' has no descender, so its lowest pixels touch the baseline
    text = elements.TextShape(pen, 50, baseline, 0, width, 'H')
    text.draw(cairo.Context(surface))
    surface.flush()
    stride = surface.get_stride()
    data = bytes(surface.get_data())
    inked = [y for y in range(100) if any(data[y * stride : (y + 1) * stride])]
    assert inked
    assert abs(inked[-1] + 1 - baseline) <= 1


@pytest.mark.parametrize('fontname', ['Times-Roman', 'Helvetica', 'Courier'])
def test_overline_above_text(fontname):
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 100, 100)
    pen = Pen()
    pen.fontsize = 48
    pen.fontname = fontname
    pen.color = (1.0, 0.0, 0.0, 1.0)
    pen.overline = True
    elements.TextShape(pen, 50, 80, 0, 100, 'b').draw(cairo.Context(surface))
    surface.flush()
    stride = surface.get_stride()
    data = bytes(surface.get_data())
    inked = [any(data[y * stride : (y + 1) * stride]) for y in range(100)]
    # The line, a gap, and the letter
    runs = [y for y in range(1, 100) if inked[y] and not inked[y - 1]]
    assert len(runs) == 2
    # The line has the color of the text
    b, g, r, a = data[runs[0] * stride + 50 * 4 :][:4]
    if sys.byteorder == 'big':
        a, r, g, b = b, g, r, a
    assert a and r == a and g == b == 0


@pytest.mark.parametrize('filled', [False, True])
def test_ellipse_without_size(cr, filled):
    # Graphviz before 12 writes a radius of 0 for shape=point width=0
    elements.EllipseShape(Pen(), 8, 8, 0, 0, filled).draw(cr)


@pytest.mark.parametrize(
    'cls, args',
    [
        (elements.PolygonShape, ([(0, 0), (16, 0), (16, 16), (0, 16)],)),
        (elements.BezierShape, ([(0, 0), (40, 0), (40, 16), (0, 16)],)),
        (elements.EllipseShape, (8, 8, 8, 8)),
    ],
)
def test_translucent_fill(cr, cls, args):
    pen = Pen()
    pen.fillcolor = (1.0, 0.0, 0.0, 0.25)
    cls(pen, *args, filled=True).draw(cr)
    surface = cr.get_target()
    surface.flush()
    pixel = 8 * surface.get_stride() + 8 * 4
    alpha = surface.get_data()[pixel + (3 if sys.byteorder == 'little' else 0)]
    assert abs(alpha - 64) <= 1


def test_unreadable_image(cr, capsys):
    image = elements.ImageShape(Pen(), 0, 16, 16, 16, 'nosuchimage.png')
    image.draw(cr)
    image.draw(cr)
    # Only warn once, not on every redraw
    assert capsys.readouterr().err.count('could not load image') == 1


def test_edge_jump_off_curve(graph):
    # Inside the bounding box of a diagonal edge's spline, but away from the
    # curve itself, there is nothing to jump through.
    g = graph(b'digraph { a -> {b c d} }')
    radius = 1.0
    for edge in g.edges:
        for shape in edge.shapes:
            x0, y0, x1, y1 = shape.bounding
            for x, y in ((x0, y0), (x0, y1), (x1, y0), (x1, y1)):
                distance = shape.get_smallest_distance(x, y)
                if (
                    distance is not None
                    and distance > 10 * radius
                    and not edge.is_inside_begin(x, y, radius)
                    and not edge.is_inside_end(x, y, radius)
                ):
                    assert edge.get_jump(x, y, radius) is None
                    assert not edge.is_inside(x, y, radius)
                    return
    pytest.fail('no diagonal edge found')


def test_hit_test_skips_far_edges(graph, monkeypatch):
    # Solving for the distance to a curve is slow, so on big graphs it must
    # only be done for the edges near the pointer (issue 75)
    g = graph(b'digraph { rankdir=LR; a -> b [label=x]; c -> d [label=y] }')
    near, far = g.edges
    measured = []
    original = elements.BezierShape.get_smallest_distance

    def get_smallest_distance(self, x, y):
        measured.append(self)
        return original(self, x, y)

    monkeypatch.setattr(
        elements.BezierShape, 'get_smallest_distance', get_smallest_distance
    )
    # The middle of the edge, away from its ends
    (x0, y0), (x1, y1) = near.points[0], near.points[-1]
    x, y = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
    assert near.is_inside(x, y, 1.0)
    assert near.get_jump(x, y, 1.0).item is near
    assert measured
    del measured[:]
    assert not far.is_inside(x, y, 1.0)
    assert far.get_jump(x, y, 1.0) is None
    assert not measured
