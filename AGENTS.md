# AGENTS.md

Guidance for coding agents (and humans) working in this repository. `HACKING.md` has the same commands in a shorter, human-oriented form.

## Overview

xdot.py is an interactive viewer for Graphviz dot graphs, built on PyGObject (GTK 3) and Cairo. It works as a standalone app (`xdot` / `python3 -m xdot`) and as a library embedded in other GTK apps (see `sample.py` and `sample_custom_tooltip.py`). Runtime dependencies: PyGObject, NumPy, `packaging`, and the Graphviz binaries on `PATH`.

## Commands

GTK bindings come from system packages (`apt install gir1.2-gtk-3.0 python3-gi python3-gi-cairo python3-numpy graphviz`, plus `libgvplugin-neato-layout8` on Ubuntu 26.04, whose `graphviz` only has the `dot` layout; the tests need `neato` and `fdp` too, and `tests/conftest.py` checks for them), so use the system `/usr/bin/python3`. A virtualenv or `uv run` will not have `gi` (PyGObject from PyPI needs a C toolchain and GTK dev headers), which is why the tests don't use one.

- Run from the source tree: `python3 -m xdot [file.dot|-]` (options: `-f <filter>`, `-n` for input that is already xdot, `-g WxH`)
- Tests use pytest (`python3-pytest`, `python3-pytest-xdist`) and need a display.
- Full test suite, as CI runs it (headless): `./test.sh` (runs `python3 -m pytest -n auto` under `tests/headless.sh`, which uses `xwfb-run` with `GDK_BACKEND=x11`, or `xvfb-run` where xwayland-run is not packaged, as on Ubuntu 22.04; extra arguments go to pytest)
- Same, inside Docker, reproducing a CI job: `./docker-test.sh [-r 26.04|24.04|22.04] [pytest args]` (apt packages are read from that job in `build.yml`)
- With a display: `python3 -m pytest -n auto`
- One graph: `python3 -m pytest tests/test_graphs.py -k issue_94`; graphs outside `tests/`: `python3 -m pytest tests/test_graphs.py --graphs foo.dot`
- One UI test: `python3 -m pytest tests/test_ui.py::test_pan`
- Rendering regression check, base commit vs working tree: `tests/pixel_regression.py run [--base REV] [--head REV] [files...]` (report in `build/pixel/report/index.html`)
- Coverage report: `./coverage.sh` (pytest-cov with xdist; needs `python3-pytest-cov`; HTML when run interactively)
- Build the sdist and wheel: `python3 -m build` (`apt install python3-build python3-venv`) or `uv build`. Metadata is in `pyproject.toml` (setuptools backend); there is no `setup.py`. Both build in an isolated environment that downloads `setuptools>=77` from PyPI, since Ubuntu 22.04 and 24.04 ship older setuptools; CI builds only on Ubuntu 26.04. The icon (`xdot/xdot.svg`, which `xdot/__main__.py` also sets as the window icon, for X11) and the desktop file (`data/xdot.desktop`) are installed under `share/` through `[tool.setuptools.data-files]`. The desktop file's name, `StartupWMClass` and `Icon` must match the program name that `xdot/__main__.py` sets.

Checks: `pre-commit run --all-files` (or `uvx pre-commit run --all-files`) runs `ruff check`, `ruff format`, codespell, shellcheck, actionlint and whitespace fixers, as the `pre-commit` CI job does. `ruff format` keeps the existing quote style. `ruff check` uses ruff's default rules, except `UP031` (printf-style formatting) and `RUF012` (mutable class attributes), which stay ignored. Prefer fixing a violation; use a `# noqa: RULE (reason)` only where the code is intended. Test inputs (`tests/*.dot`, `*.gv`, `*.svg`) are excluded from the hooks and must stay byte for byte as reported. Mass reformatting commits go in `.git-blame-ignore-revs`.

`pytest.ini` turns `DeprecationWarning` into errors, except for two that PyGObject raises internally. Every module that imports Gtk or Gdk from `gi.repository` first calls `gi.require_version('Gtk', '3.0')` and `gi.require_version('Gdk', '3.0')`, so the import order doesn't matter (`tests/test_main.py` checks that importing `xdot.ui` doesn't warn). New code must stick to GTK 3 API that is not deprecated and works on Ubuntu 22.04 (GTK 3.24.33, PyGObject 3.42).

### How the pytest suite works

`tests/conftest.py` holds the checks that both suites share:
- A GLib log writer, installed once per process (GLib only allows one). An autouse fixture fails the test if any GLib/GTK warning, critical or error was logged. "Error loading theme icon" is ignored.
- The same fixture replaces `sys.excepthook`, because PyGObject only prints exceptions raised in signal handlers and vfuncs (`on_draw`, `on_hover`, …). Such exceptions fail the test. Both checks run at teardown, so they show up as errors, not failures.
- `make_window(dotcode, widget_class=DotWidget, size=(640, 480))` opens a real `DotWindow`, waits until it is shown and destroys it afterwards. `DotWindow.error_dialog` is replaced by a list in `window.errors`; `del window.error_dialog` brings the real one back.
- `pytest_configure` stops with a usage error when there is no display, because importing `xdot.ui` without one aborts the process (`actions.py` creates a window at import time). For the same reason, conftest imports `xdot.ui` lazily.

`tests/gtkutil.py` has the main-loop and synthetic-event helpers. `tests/` is a package so that tests can import `tests.gtkutil`, and so that `xdot` can be imported from the source tree.

### How tests/test_graphs.py works

It is parametrized over `tests/*.dot` and `tests/graphs/*.gv`, or over the paths given with `--graphs`. For each graph it opens a `DotWindow`, waits for one on-screen draw, writes `<name>.png` next to the input, and exercises the tooltip path for every node and edge. A graph also fails if the Graphviz filter or the parser reports an error. Parallelism comes from pytest-xdist.

The `tests/*.png` files are not tracked (`tests/.gitignore`). Rendering changes are caught by `tests/pixel_regression.py` instead (see below). `tests/graphs/` is copied from Graphviz: don't edit it by hand, use `tests/update_graphs.py GRAPHVIZ_DIR`, which also holds the list of skipped graphs. Regression inputs are named after the GitHub issue or PR they reproduce (`issue_NN.dot`, `pull_NNN.dot`).

### How tests/test_ui.py works

`tests/test_ui.py` covers user interaction. Each test gets a window from a fixture built on `make_window`, injects synthetic `Gdk.Event`s (button, motion, scroll, key) through `Gtk.main_do_event`, pumps the main loop, and asserts on widget state (`x`, `y`, `zoom_ratio`, `highlight`, history, tooltip label). Tests aim at elements through `graph_to_window`/`window_center` rather than hard-coded pixels, and `wait_animation` waits for jump animations to finish. AT-SPI tools like dogtail were ruled out because nodes and edges are drawn on a single `DrawingArea` and are invisible to accessibility.

### How tests/pixel_regression.py works

It renders the same inputs with two versions of xdot in the same environment and compares pixels. The base is checked out into a detached worktree under `build/pixel/worktrees/<sha>`, and renders are cached under `build/pixel/renders/`. It runs a `render` subcommand as a subprocess with `PYTHONPATH` set to the tree under test, so the renderer must only use long-stable API (`DotWidget.set_dotcode`, `Graph.draw`). Graphs that the base doesn't have are reported but never fail the run, so a new regression graph doesn't need the `rendering-change` label. CI runs it in `.github/workflows/pixels.yml` for PRs (against the PR base; the `rendering-change` label marks intended changes) and for pushes to branches other than `main` without an open PR (against the merge-base with `origin/main`; an intended change shows up as a failed run). Design rationale and rejected alternatives: `docs/rendering-tests.md`.

## Architecture

The pipeline from dot source to pixels:

1. **Layout.** `DotWidget.run_filter` (`xdot/ui/window.py`) pipes dot source through the Graphviz filter (`dot`, `neato`, …) with `-Txdot`. `set_xdotcode` skips this step.
2. **Parse.** `xdot/dot/` holds a small hand-written dot-language scanner, lexer and recursive-descent parser. `XDotParser` (`xdot/ui/_xdotparser.py`) subclasses it. It reads graph, node and edge attributes, and `XDotAttrParser` decodes the xdot drawing ops (`_draw_`, `_ldraw_`, …) into shape objects. Its behaviour depends on the Graphviz version (`dot -V`), for example the broken-backslash handling. `xdot.dot.parser.XDotParser` is a lazy re-export kept for backward compatibility.
3. **Model.** `xdot/ui/elements.py` defines `Shape` subclasses (Text, Ellipse, Polygon, Bezier, Image, …) and `Graph`/`Node`/`Edge`. These do their own Cairo drawing and hit-testing (`get_element`, `get_url`, `get_jump`, with a radius that depends on zoom). `Pen` (`pen.py`) holds drawing state, and `colors.py` maps X11 color names.
4. **View.** `DotWidget` (a `Gtk.DrawingArea`) owns zoom and pan, the highlight set, back/forward history, and input handling. Mouse drags are delegated to `DragAction` subclasses (`actions.py`: pan, zoom, zoom-area, and `NullAction` for hover). Animated jumps use `animation.py`. Embedders customise behaviour by overriding `on_click`, `on_hover` and `error_dialog`. Clicking a URL only emits `clicked`; the standalone app follows the link in `xdot/__main__.py`, not in `DotWindow`, so that embedders' own handlers don't get both.
5. **Window.** `DotWindow` wraps a `DotWidget` with a hand-built `Gtk.Toolbar` (`self.toolbar`). The buttons are actionable `Gtk.ToolButton`s bound to `Gio.SimpleAction`s in `self.actiongroup`, which is inserted into the window as `win`. Each button's `sensitive` property is bound to its action's `enabled` property, because the tool item, not the action, decides whether its overflow menu item is sensitive. The find entry and the result count are plain `Gtk.ToolItem`s placed first, because the toolbar overflows from the end. The window also handles open, export, reload and printing. Despite its name, `DotWindow.error_dialog` doesn't block: it shows the message in a `Gtk.InfoBar` below the graph (`self.error_bar`), which the widget's `loading` signal hides again.

Tooltips go through the static `TooltipContext` in `actions.py`. The Graphviz `tooltip` attribute is an escString, so it is shown as plain text and never as Pango markup.

## Conventions

- One concern per commit, small diffs. Commit subjects are imperative sentences, optionally prefixed with the area (`ci:`, `tests:`), e.g. `ci: Install librsvg2-common on Ubuntu 22.04 too`.
- Bug fixes come with a test. If a graph triggers the bug, always add a minimal one (`tests/*.dot`, named after the issue if there is one, otherwise after what it shows), even if a unit test covers the fix too: unit tests such as `tests/test_elements.py` are tied to internals that may change, and are an addition to the graph, not a replacement. For other bugs, add a case to the matching `tests/test_*.py`. If the bug depends on the Graphviz version, say so in a comment in the graph, and check that it fails without the fix on an affected release (`./docker-test.sh -r 24.04 tests/test_graphs.py -k <name>`).
- A change that alters rendering on purpose is labelled `rendering-change` when it goes through a PR, and the pixel report is reviewed.
- Keep the public embedding API stable (`DotWidget`, `DotWindow`, `on_click`, `on_hover`, `error_dialog`, `set_dotcode`, `set_xdotcode`, the `xdot.dot.parser.XDotParser` re-export): other applications subclass it.
- The apt package lists in `.github/workflows/build.yml` are parsed by `docker-test.sh`: keep each job's `apt-install` step as a single `run:` line. Install packages through `.github/apt-install.sh`, which retries stalled downloads.
- The version is written by hand in `pyproject.toml`; release tags are bare `X.Y` (e.g. `1.7`). To release: bump the version, commit, and push the tag once CI passed on that commit. The `deploy` job in `build.yml` checks the tag against the version, publishes the distributions built on Ubuntu 26.04 to PyPI (Trusted Publishing, environment `pypi`, limited to tags matching `[0-9]*`) and creates the GitHub Release with the commits since the previous tag.
