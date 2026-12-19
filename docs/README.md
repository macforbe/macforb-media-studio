# macenc documentation

Detailed documentation for the macenc codebase (MIT License, © 2026 Macforb Studio AI Development: see `LICENSE`). The top-level `README.md` is the user-facing
intro (what it does, how to install); these pages go deeper for developers and for AI agents.

| Page | What's in it |
|---|---|
| [architecture.md](architecture.md) | How the parts fit together: core, workers, web dashboard, plug-in system, data folder |
| [code-map.md](code-map.md) | Every Python file, shell script and feature in one place, with its job and line count |
| [development.md](development.md) | How to test, build a release, and the rules that matter when changing code |
| [plan-1.37-plus.md](plan-1.37-plus.md) | The agreed plan: 14 new features + a theme system, as modular plug-ins per release |

The **must-follow rules** (18 of them) live outside this repository, in the shared AI notes:
`macforbe/ai-agent-notes`, folder `macenc/` — see this repo's `AGENTS.md` for the paths.
That repo's `rules.md`, `architecture.md` and `operations.md` remain the source of truth for
operational behaviour; the pages here describe the code.

*Written 2026-12-17 from `main` at version 1.35.0. If you find a mistake, fix the page in the
same pull request as the code it describes.*