# What changed, newest first

For the agent that just ran `git ctx update`: read the top entry and do what
it asks, if anything.

## 0.1.1

The CI workflow moves to `actions/checkout@v7`. Nothing to do. If the weekly
update job could not push this release (an automated token may not change a
workflow file), run `git ctx update` and `git push` from a session under the
owner's own login.

## 0.1.0

The first release: `check`, `index`, `brief`, `session-start`, `setup`,
`init`, `doctor`, `update`; adapters for Claude Code and GitHub Copilot; the
CI workflow. Nothing to do.
