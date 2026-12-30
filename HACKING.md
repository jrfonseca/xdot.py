# Testing

Tests use pytest (`apt install python3-pytest python3-pytest-xdist`) and need a
display.  Headless, as CI runs them:

    ./test.sh

which runs `python3 -m pytest -n auto` under `tests/headless.sh` (`xwfb-run`, or
`xvfb-run` where xwayland-run is not packaged), and passes any extra
arguments to pytest.  Inside a Docker container that reproduces a CI job (the
Ubuntu 26.04 one by default; the apt packages are read from
`.github/workflows/build.yml`):

    ./docker-test.sh
    ./docker-test.sh -r 22.04 tests/test_ui.py::test_pan

With a display:

    python3 -m pytest -n auto
    python3 -m pytest tests/test_graphs.py -k issue_94
    python3 -m pytest tests/test_ui.py::test_pan
    python3 -m pytest tests/test_graphs.py --graphs path/to/foo.dot

Coverage report (in `htmlcov/`; needs `apt install python3-pytest-cov`):

    ./coverage.sh

# Checks

Style and lint checks run through [pre-commit](https://pre-commit.com/), locally
and in CI:

    pre-commit run --all-files      # or: uvx pre-commit run --all-files
    pre-commit install              # run them on every commit

To skip the reformatting commits in `git blame`:

    git config blame.ignoreRevsFile .git-blame-ignore-revs

# Updating the Graphviz test graphs

`tests/graphs/` comes from Graphviz.  To update it from a Graphviz source tree:

    tests/update_graphs.py ../graphviz

It skips graphs that don't suit xdot (see `SKIP` in the script).  Run the tests
on all releases afterwards (`./docker-test.sh -r 22.04` etc.), as some graphs
crash older versions of `dot`.

# Rendering regressions

Compare the rendering of the test graphs between a reference commit and your
working tree:

    tests/pixel_regression.py run                  # against the merge-base with origin/main
    tests/pixel_regression.py run --base 1.6       # against any commit-ish
    tests/pixel_regression.py run --base HEAD~1 --head HEAD tests/issue_94.dot

It exits with status 1 if any image changed (except for graphs that the
reference commit doesn't have, unless you name them), and writes a side-by-side report
to `build/pixel/report/index.html`.  It runs under `tests/headless.sh` automatically
when there is no display.  Pull requests and pushes to branches other than
`main` run the same check in CI.  Label a PR `rendering-change` when a change is
intended; on a branch push, an intended change shows up as a failed run.

Reference commits are checked out as git worktrees under `build/pixel/`.  To
clean up:

    rm -rf build/pixel && git worktree prune

See `docs/rendering-tests.md` for the design.
