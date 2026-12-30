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

"""Unit tests for the dot/xdot parsers and color lookup.

They don't open windows, but importing xdot.ui still needs a display."""

import bz2
import io
import os
import warnings

import pytest
from pytest import approx

from xdot.dot.lexer import EOF, DotLexer, ParseError
from xdot.dot.parser import DotParser

#
# DotParser
#


class RecordingParser(DotParser):
    def __init__(self, dotcode):
        DotParser.__init__(self, DotLexer(buf=dotcode, filename='g.dot'))
        self.graphs = []
        self.nodes = []
        self.edges = []

    def handle_graph(self, attrs):
        self.graphs.append(attrs)

    def handle_node(self, id, attrs):
        self.nodes.append((id, attrs))

    def handle_edge(self, src_id, dst_id, attrs):
        self.edges.append((src_id, dst_id, attrs))


def parse(dotcode):
    parser = RecordingParser(dotcode)
    parser.parse()
    return parser


def test_edge_chain():
    p = parse(b'digraph { a -> b -> c [color=red] }')
    assert p.edges == [
        (b'a', b'b', {'color': b'red'}),
        (b'b', b'c', {'color': b'red'}),
    ]


def test_graph_attrs():
    p = parse(b'strict digraph { graph [rankdir=LR]; rankdir = TB; a }')
    assert p.graphs == [{'rankdir': b'LR'}]
    # `ID = ID` statements are skipped and don't make nodes
    assert p.nodes == [(b'a', {})]


def test_attr_without_value():
    p = parse(b'digraph { a [foo, bar="x"] [baz] }')
    assert p.nodes == [(b'a', {'foo': b'true', 'bar': b'x', 'baz': b'true'})]


def test_quoted_and_html_ids():
    p = parse(b'digraph { "a \\"b\\"" [label=<<b>x</b>>] }')
    assert p.nodes == [(b'a "b"', {'label': b'<b>x</b>'})]


def test_ports():
    p = parse(b'digraph { a:p:n -> b:s }')
    assert p.edges == [(b'a', b'b', {})]


def test_subgraphs():
    p = parse(b'digraph { subgraph cluster_x { a } { b } subgraph { c } }')
    # A named subgraph is also a node
    assert [id for id, attrs in p.nodes] == [b'cluster_x', b'a', b'b', b'c']


def test_extra_graphs_ignored(capsys):
    p = parse(b'digraph { a } digraph { b }')
    assert p.nodes == [(b'a', {})]
    assert (
        capsys.readouterr().err == 'warning: g.dot:1:15: ignoring extra token digraph\n'
    )


@pytest.mark.parametrize(
    'dotcode, message',
    [
        (b'digraph {\n  a -> ;\n}', 'g.dot:2:8:unexpected token ;'),
        (b'digraph {\n  a -> b', 'g.dot:2:9:unexpected end of file'),
        (b'digraph', 'g.dot:1:8:unexpected end of file'),
        (b'digraph {\n  a @ b\n}', "g.dot:2:5:unexpected char b'@'"),
    ],
)
def test_parse_error(dotcode, message):
    with pytest.raises(ParseError) as excinfo:
        parse(dotcode)
    assert str(excinfo.value) == message


def test_parse_error_without_location():
    assert str(ParseError('oops')) == 'oops'


#
# DotLexer input from files
#

DOTCODE = b'digraph { a -> b }'


def token_texts(lexer):
    texts = []
    while True:
        token = next(lexer)
        if token.type == EOF:
            return texts
        texts.append(token.text)


def test_lexer_regular_file(tmp_path):
    # Files are read from the current position.
    path = tmp_path / 'g.dot'
    path.write_bytes(b'junk' + DOTCODE)
    with open(path, 'rb') as fp:
        fp.seek(4)
        lexer = DotLexer(fp=fp)
        assert lexer.filename == str(path)
        assert token_texts(lexer) == [b'digraph', b'{', b'a', b'->', b'b', b'}']


def test_lexer_partly_read_file(tmp_path):
    path = tmp_path / 'g.dot'
    path.write_bytes(b'header\n' + DOTCODE)
    with open(path, 'rb') as fp:
        fp.readline()
        assert DotLexer(fp=fp).buf == DOTCODE


def test_lexer_compressed_file(tmp_path):
    path = tmp_path / 'g.dot.bz2'
    with bz2.open(path, 'wb') as fp:
        fp.write(DOTCODE)
    with bz2.open(path, 'rb') as fp:
        assert DotLexer(fp=fp).buf == DOTCODE


def test_lexer_empty_file(tmp_path):
    path = tmp_path / 'empty.dot'
    path.write_bytes(b'')
    with open(path, 'rb') as fp:
        lexer = DotLexer(fp=fp)
        assert lexer.buf == b''
        assert token_texts(lexer) == []


def test_lexer_stream():
    lexer = DotLexer(fp=io.BytesIO(DOTCODE), filename='g.dot')
    assert lexer.buf == DOTCODE
    assert lexer.filename == 'g.dot'
    assert token_texts(lexer)[0] == b'digraph'


def test_lexer_pipe():
    read_fd, write_fd = os.pipe()
    with os.fdopen(write_fd, 'wb') as w:
        w.write(DOTCODE)
    with os.fdopen(read_fd, 'rb') as fp:
        lexer = DotLexer(fp=fp)
        assert lexer.buf == DOTCODE


def test_lexer_stream_without_name():
    class Stream:
        def read(self):
            return DOTCODE

    lexer = DotLexer(fp=Stream())
    assert lexer.buf == DOTCODE
    assert lexer.filename is None


#
# XDotParser
#


def xdot_graph(node_draw=b'', graph_attrs=b'', edge=b''):
    from xdot.ui._xdotparser import XDotParser

    draw = (node_draw + b' e 50 50 10 10').strip()
    xdotcode = b'''digraph {
        graph [bb="0,0,100,100" %s];
        a [pos="50,50", width=1, height=1, _draw_="%s"];
        %s
    }''' % (graph_attrs, draw, edge)
    return XDotParser(xdotcode).parse()


def xdot_text(s):
    s = s.encode('utf-8')
    return b'%d -%s' % (len(s), s)


@pytest.mark.parametrize(
    'color, expected',
    [
        ('#ff0000', (1.0, 0.0, 0.0, 1.0)),
        ('#00ff0080', (0.0, 1.0, 0.0, 128 / 255)),
        ('0.0,1.0,1.0', (1.0, 0.0, 0.0, 1.0)),
        ('0.0 1.0 1.0', (1.0, 0.0, 0.0, 1.0)),
        ('.5, 1, 1', (0.0, 1.0, 1.0, 1.0)),
        ('navajowhite', (1.0, 0xDE / 255, 0xAD / 255, 1.0)),
    ],
)
def test_color(color, expected):
    graph = xdot_graph(b'c ' + xdot_text(color) + b' C ' + xdot_text(color))
    (shape,) = graph.nodes[0].shapes
    assert shape.pen.color == approx(expected, abs=1e-4)
    assert shape.pen.fillcolor == approx(expected, abs=1e-4)


@pytest.mark.parametrize(
    'color, warning',
    [
        ('[#ff0000;0.5:#0000ff]', 'invalid gradient'),
        ('nosuchcolor', "unknown color 'nosuchcolor'"),
    ],
)
def test_unsupported_color(color, warning, capsys):
    graph = xdot_graph(b'c ' + xdot_text(color))
    (shape,) = graph.nodes[0].shapes
    # The pen keeps its previous (default) color
    assert shape.pen.color == (0.0, 0.0, 0.0, 1.0)
    assert warning in capsys.readouterr().err


RED = (1.0, 0.0, 0.0, 1.0)
BLUE = (0.0, 0.0, 1.0, 1.0)


@pytest.mark.parametrize(
    'gradient, points, stops',
    [
        (
            '[0 10 100 20 2 0 7 -#ff0000 1 7 -#0000ff]',
            (0, 90, 100, 80),
            [(0, *RED), (1, *BLUE)],
        ),
        (
            '(50 60 10 50 50 40 2 0.3 7 -#ff0000 0.3 7 -#0000ff)',
            (50, 40, 10, 50, 50, 40),
            [(0.3, *RED), (0.3, *BLUE)],
        ),
        (
            '[0 0 100 0 2 0 11 -0.0 1.0 1.0 1 4 -blue ]',
            (0, 100, 100, 100),
            [(0, *RED), (1, *BLUE)],
        ),
    ],
    ids=['linear', 'radial', 'spaces'],
)
def test_gradient(gradient, points, stops, capsys):
    graph = xdot_graph(b'C ' + xdot_text(gradient) + b' E 50 50 10 10')
    pen = graph.nodes[0].shapes[0].pen
    if len(points) == 4:
        assert pen.fillgradient.get_linear_points() == approx(points)
    else:
        assert pen.fillgradient.get_radial_circles() == approx(points)
    assert [approx(stop) for stop in pen.fillgradient.get_color_stops_rgba()] == stops
    assert pen.fillcolor == RED
    assert pen.highlighted().fillgradient is None
    assert capsys.readouterr().err == ''


def test_outline_gradient_uses_first_color(capsys):
    graph = xdot_graph(b'c ' + xdot_text('[0 0 9 0 2 0 7 -#ff0000 1 7 -#0000ff]'))
    assert graph.nodes[0].shapes[0].pen.color == RED
    assert 'only supported in fills' in capsys.readouterr().err


def test_solid_fill_after_gradient():
    gradient = b'C ' + xdot_text('[0 0 9 0 1 0 7 -#ff0000]')
    graph = xdot_graph(gradient + b' C ' + xdot_text('#0000ff'))
    pen = graph.nodes[0].shapes[0].pen
    assert pen.fillgradient is None
    assert pen.fillcolor == BLUE


@pytest.mark.parametrize(
    'gradient',
    ['[', '[0 0 9 0 2 0 7 -#ff0000]', '[0 0 9 0 0 ]', '(0 0 9 0 1 0 7 -red)'],
)
def test_invalid_gradient(gradient, capsys):
    graph = xdot_graph(b'C ' + xdot_text(gradient))
    assert graph.nodes[0].shapes[0].pen.fillgradient is None
    assert 'warning: invalid gradient' in capsys.readouterr().err


@pytest.mark.parametrize(
    'style, dash', [('solid', ()), ('dashed', (6,)), ('dotted', (2, 6))]
)
def test_line_style(style, dash):
    # The same dashes as Graphviz's Cairo renderer
    graph = xdot_graph(b'S ' + xdot_text(style))
    (shape,) = graph.nodes[0].shapes
    assert shape.pen.dash == dash


def test_newer_xdotversion_warns(capsys):
    xdot_graph(graph_attrs=b', xdotversion=99.0')
    assert 'warning: xdot version 99.0' in capsys.readouterr().err


def test_label_backslashes_in_second_graph_statement():
    label = rb'_ldraw_="F 14 5 -Times T 50 50 0 20 3 -a\\b T 50 30 0 20 1 -c"'
    graph = xdot_graph(edge=b'graph [%s];' % label)
    assert [shape.t for shape in graph.shapes] == ['a\\b', 'c']


@pytest.mark.parametrize('rotate, warns', [(b'90', True), (b'0', False)])
def test_rotate_warns(rotate, warns, capsys):
    xdot_graph(graph_attrs=b', rotate=' + rotate)
    assert ('rotate=90 not supported' in capsys.readouterr().err) == warns


def test_edge_without_pos_is_skipped():
    graph = xdot_graph(edge=b'a -> a;')
    assert graph.edges == []


def test_dot_parser_reexport():
    import xdot.dot.parser
    from xdot.ui._xdotparser import XDotParser

    assert xdot.dot.parser.XDotParser is XDotParser
    assert not hasattr(xdot.dot.parser, 'NoSuchThing')


#
# Colors
#


def test_lookup_color(capsys):
    from xdot.ui.colors import lookup_color

    assert lookup_color('white') == (1.0, 1.0, 1.0, 1.0)
    assert lookup_color('nosuchcolor') is None
    assert "unknown color 'nosuchcolor'" in capsys.readouterr().err


#
# Package
#


def test_deprecated_top_level_names():
    import xdot
    import xdot.ui

    with pytest.warns(UserWarning, match=r'^xdot.DotWidget is deprecated'):
        assert xdot.DotWidget is xdot.ui.DotWidget
    with warnings.catch_warnings():
        warnings.simplefilter('error')
        assert xdot.ui is xdot.ui
    with pytest.raises(AttributeError):
        xdot.NoSuchThing  # noqa: B018 (the access must raise)
