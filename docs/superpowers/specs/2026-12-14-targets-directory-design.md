# NATSForge gitignored `targets/` directory — Design Spec

> **Status:** draft (2026-12-14). Conversational design lock: work copies
> only, folder `targets/`, fail-closed first run, tickets stay under
> `examples/*.md`. Implementation plan follows after this file is approved.
> Commit of this spec and of the implementation each need a separate GO.

**Goal:** Operator-created and demo target trees are generated working
copies, not Git objects. Deleting a folder on disk is permanent. Tickets
stay versioned.

**Architecture:** Split `examples/` (tickets only) from `targets/`
(gitignored working copies). The factory allowlist, New project, CLI
`--repo` default, and `mise run` point at `targets/`. No new event type,
agent role, or evidence store.

**Tech stack:** unchanged — Python 3.11, existing monitor scaffold,
`.gitignore`, mise.

---

## 1. Goal

After a fresh clone, Git contains ticket markdown under `examples/` and
an empty `targets/` placeholder. Target trees appear only when the
operator runs **New project** or `mise run seed`. Finder/`rm -rf` on a
target is not undone by Git, Cursor, or the monitor.

Success for the first slice:

1. `git ls-files examples/` lists only `*.md` (plus any non-directory
   files already there). No `examples/invaders-go`, `pomodoro`,
   `target`, or `web-app` tree.
2. `targets/` is gitignored except `.gitkeep` and a short README.
3. New project writes `targets/<name>` and refuses an existing folder.
4. Monitor/CLI allowlist is `targets/*` plus `FACTORY_UI_REPOS`.
5. Missing default `--repo` fails closed; it is not auto-created.
6. Factory tests do not read live trees under `examples/` or `targets/`.

## 2. Rulings

- NATS JetStream remains the only evidence source. No
  `factory.project.*` events. Repo path in existing payloads may change
  from `…/examples/<name>` to `…/targets/<name>`; the schema does not.
- Chat German, agent files and UI strings English.
- No Host / Wave 5 / Commit / Push / Merge without GO.
- The factory never commits, including never adding files under
  `targets/` to Git.
- No history rewrite / filter-repo. `git rm` of the four trees is
  enough; blobs remain in old commits.
- No UI Delete-project button in this slice. Operators delete the
  folder on disk.
- No silent scaffold on monitor start, HTMX poll, or after a delete.
- `FACTORY_UI_REPOS` still adds extra allowlisted roots outside
  `targets/`.
- Ticket sidecar roots that already include `FACTORY_ROOT/examples`
  stay: that directory still holds ticket markdown.

## 3. Layout

```
examples/                 # versioned tickets only
  sample_ticket.md
  go-invaders.md
  go-invaders-v2.md
  pomodoro-timer.md
  web-app.md
targets/                  # gitignored working copies
  .gitkeep
  README.md               # versioned exception: how to create a target
  <name>/                 # not in Git
```

`.gitignore` (repo root), exact extra lines:

```
/targets/*
!/targets/.gitkeep
!/targets/README.md
```

`targets/README.md` (English, short): targets are local working copies;
create with New project or `mise run seed`; do not commit; delete the
folder to remove a project.

`git rm -r` the committed trees `examples/invaders-go`,
`examples/pomodoro`, `examples/target`, `examples/web-app`. Leave
`examples/*.md`.

## 4. Allowlist and scaffold

`orchestrator.policy.allowed_repo_roots` lists directories under
`{factory_root}/targets/` (non-hidden) plus `FACTORY_UI_REPOS`. It no
longer lists `examples/*`.

`monitor.scaffolding.scaffold_target_repo` and
`RunManager.create_project` write `{factory_root}/targets/<name>`.
Name rules (`validate_repo_name`) are unchanged. An existing folder is
still refused on the New project path (never overwritten).

English UI/copy that currently says `examples/<name>` for a created
project becomes `targets/<name>` (`Created project targets/…`, New
project hint, cheatsheet).

Static mount `GET /examples` for ticket markdown is unchanged
(directory of `*.md` files).

## 5. CLI, mise, first run

`--repo` default in `orchestrator.main.parse_args` becomes
`str(FACTORY_ROOT / "targets" / "target")`.

If that path is missing, the run fails closed **before** worktree
creation, with an English stderr line that names New project and
`mise run seed`. No directory is created on that path.

`mise run seed` writes only `targets/target` as the unsolved Python
starter: the same four entries as today's committed `examples/target`
(`.gitignore`, `pytest.ini`, `tests/__init__.py`, `utils.py` with the
sample docstring and **no** `add()`). Idempotent-additive; never
overwrites. It does not call the generic New project scaffold (that
stack may add `factory.toml`). It does not seed invaders-go, pomodoro,
or web-app.

`mise.toml` task `run` uses
`--ticket examples/sample_ticket.md --repo targets/target`.

Doctor may warn when `targets/target` is absent; it must not create it.

## 6. Tickets

Rewrite in-repo ticket paths `examples/<dir>` → `targets/<dir>`:

| Ticket | `--repo` |
| --- | --- |
| `examples/sample_ticket.md` | `targets/target` |
| `examples/go-invaders.md` | `targets/invaders-go` |
| `examples/go-invaders-v2.md` | `targets/invaders-go` |
| `examples/pomodoro-timer.md` | keep the ticket's project name, under `targets/` |
| `examples/web-app.md` | `targets/web-app` |

Finished playable apps are not shipped. A Go/Java/Node/Rust run starts
from New project (stack scaffold) plus the ticket — the intended
Tester-RED baseline.

## 7. Tests and docs

Factory tests must not open `examples/invaders-go`, `examples/target`,
or other live target trees. Use `tmp_path` and `scaffold_target_repo`.
CLI default assertions expect `targets/target`. New-project HTML
assertions expect `targets/`.

Docs: README first-run and `--repo` default, `docs/TARGET-CONTRACT.md`
table, cheatsheets, `AGENTS.md` leftover rule (`targets/` not
`examples/target` leftovers), `docs/MONITOR.md`. Video
`git archive HEAD:examples/pomodoro` is documented as obsolete; film
copies are local, not a suite contract.

## 8. Non-goals

- UI control to delete a project
- Git history purge
- Auto-creating `targets/target` on CLI/UI start
- Seeding invaders-go / pomodoro / web-app skeletons in `mise run seed`
- Changing event schema, strategies, or agent roles
- Moving ticket markdown out of `examples/`

## 9. Threat / freeze

This slice does not add event types, roles, or launch paths. It changes
where allowlisted `--repo` directories live. Threat-model note: target
source trees are operator-local and untrusted in the same way as today;
they are no longer part of the factory Git history on `main` after the
`git rm`. Sidecar ticket reads remain rooted at `examples/` and
configured ticket roots.
