# Contributing to xdot.py

xdot.py is mature and maintained in spare time, so small, focused changes
with tests are the ones most likely to be merged.

## Reporting a bug

Please include:

- the xdot.py version (`pip show xdot`, your distribution's package version,
  or the git commit) and the output of `dot -V`;
- your OS or distribution, and how you installed xdot.py (`pip`, `pipx`,
  distribution package, source checkout);
- a minimal `.dot` file that shows the problem, and what you expected to see.

Installation problems are usually about PyGObject (the GTK bindings), which
xdot.py depends on but does not provide.  Installing PyGObject from your
distribution (e.g. `apt install python3-gi python3-gi-cairo gir1.2-gtk-3.0`)
avoids building it from source.  See the PyGObject
[getting started guide](https://pygobject.gnome.org/getting_started.html)
for other platforms.

## Submitting changes

- Run the tests before submitting: `./test.sh` (headless, as CI does) or
  `python3 -m pytest -n auto` with a display.  See `HACKING.md`.
- Run `pre-commit run --all-files` (formatting with ruff, lint, spelling).
- Add a test for bug fixes.  If a graph triggers the bug, add a minimal one
  (`tests/*.dot`), even if you also add a unit test: it covers the whole path
  from Graphviz to the screen, and keeps working when the internals change.
  `tests/test_graphs.py` picks it up automatically.  For other bugs, add a
  case to the matching `tests/test_*.py`.
- If your change alters rendering on purpose, say so in the PR; the
  maintainer will add the `rendering-change` label.  CI compares the
  rendering of every test graph before and after your change.
- Keep one concern per commit, and don't mix reformatting with other
  changes.
- Use GTK 3 API that is not deprecated and works on Ubuntu 22.04
  (GTK 3.24.33, PyGObject 3.42).
