# CLI reference

Complete description of the `maestro` and `maestro-daemon` commands. The CLI is
version 0.18.0; verify with `maestro --version`.

## Global options

| Option | Meaning |
|---|---|
| `--version` | Print the version and exit |
| `--workspace DIR` | Scope task commands to this workspace. Mutually exclusive with `--project`. Default: `$MAESTRO_WORKSPACE`, else the current directory. An empty value scopes to the home directory |
| `--project DIR` | Scope task commands to this project root (all of its worktrees). The path must exist and be a directory |

## Exit codes

| Code | Meaning |
|---|---|
| `0` | Success |
| `1` | `task tail <id>`: the followed task ended in a non-`completed` terminal state; a daemon connection failure for `dashboard`; `peers remove` for an unknown peer; `daemon status` when the daemon is **stopped**; a failed `daemon start`/`restart` (spawn/readiness failure); any unexpected error in a `daemon` subcommand, reported as one `maestro:` line on stderr; or `skill install`/`uninstall` when an agent operation fails |
| `2` | Usage or runtime error. A message prefixed `maestro:` is printed to stderr (e.g. unknown task, missing daemon, invalid handoff) |
| `130` | `task tail` interrupted by Ctrl-C |

## Daemon resolution

Commands that talk to the daemon (`delegate`, `task tail`, `dashboard`) resolve
the endpoint in this order:

1. `MAESTRO_DAEMON_URL` (optionally with `MAESTRO_DAEMON_TOKEN`).
2. The `daemon.json` marker written by the daemon that owns the state
   directory (only one daemon can own it at a time). The marker is checked
   exactly as `maestro daemon status` checks it: its process must be alive,
   must be confirmed to be the daemon that wrote the marker, and must answer
   HTTP. A pid that is merely alive is not enough, because it may have been
   reused by another program after a crash. A stale marker yields the error
   `no daemon reachable — start one with 'maestro daemon start' (or run 'maestro-daemon' in the foreground) or set MAESTRO_DAEMON_URL`.

Non-loopback daemons record their auth token in the marker, so local CLI calls
are authorized automatically.

## maestro-daemon

```text
maestro-daemon [--port N] [--bind IF] [--state-dir DIR] [--allow-origin ORIGIN ...]
```

Starts the broker daemon and blocks until SIGINT/SIGTERM. Prints one JSON line
on startup: `pid`, `port`, `bind`, `advertised_host`, `state_dir`, and `token`
when authentication is enabled.

Only one daemon can own a state directory. If a live daemon already owns it,
`maestro-daemon` prints an error to stderr that names the running daemon's pid
and URL, and exits with status `1`. It does not touch that daemon's marker or
its tasks. Stop the running daemon with `maestro daemon stop`, or pass a
different `--state-dir`.

| Option | Default | Meaning |
|---|---|---|
| `--port N` | `9785` | Port to listen on. Without the flag the port comes from `MAESTRO_DAEMON_PORT`, then `[daemon] port` in `config.toml`, then 9785. `0` picks a free port. If the port is used by another program, the command prints which port and how to choose another, and exits 1. An invalid value exits 2 |
| `--bind IF` | `127.0.0.1` | Listen interface. `127.0.0.1` (loopback, no token), `0.0.0.0`/`::` (all interfaces — token auth enabled, primary LAN IP advertised), or an explicit IP (advertised and dialed as-is; token auth enabled) |
| `--state-dir DIR` | `~/.maestro` or `$MAESTRO_HOME` | State directory for this daemon |
| `--allow-origin ORIGIN` | `$MAESTRO_DAEMON_ALLOWED_ORIGINS` | A browser origin, written `scheme://host[:port]`, that may POST to the daemon besides the daemon's own address. Use it for the public address of a reverse proxy. Repeat the option for more than one origin. When given, it replaces the environment variable's list. An invalid origin stops the daemon from starting |

## maestro daemon

```text
maestro daemon start [--port N]
maestro daemon stop
maestro daemon status [--json]
maestro daemon restart [--port N]
```

The lifecycle manager for the background daemon. It drives the same broker as
`maestro-daemon`, but detaches it so no terminal needs to stay open:

| Subcommand | Behavior |
|---|---|
| `start` | Starts the daemon in a detached session (survives shell exit) and returns immediately. Output goes to `<state-dir>/daemon.log`. **Idempotent**: if a live, answering daemon already exists for this state directory it is reused — never duplicated (an advisory lock serializes concurrent starts). If a process exists but does not answer HTTP, `start` refuses rather than stacking a second daemon |
| `stop` | SIGTERM first, then a grace period (`MAESTRO_DAEMON_STOP_GRACE_S`, default 10 s), then SIGKILL if required. Removes the marker on completion and cleans stale markers. A process is signalled only when it is confirmed to be the daemon that wrote the marker (it holds `daemon.owner.lock`, or, for a marker from an older version, its endpoint answers with a Maestro agent card; a card that names a pid and state directory must name the marker's pid and this state directory, and a card from 0.12.0 or earlier, which names neither, is accepted when the marker's pid runs a `maestro-daemon`, `maestro.daemon_main`, `maestro-mcp` or `maestro.mcp_server` command). If the daemon crashed and its pid now belongs to an unrelated process, `stop` removes the stale marker, does not signal that process, and says so. Before SIGKILL, `stop` checks that the pid still has the start time it had before SIGTERM (or, when the start time cannot be read, that it still holds `daemon.owner.lock`); if not, it leaves the process alone and says it was not force-killed. `stop` never removes the marker while a daemon holds `daemon.owner.lock`. **Idempotent**: stopping when nothing is running is not an error |
| `status` | Reports running/stopped with PID, port, URL, state directory, and uptime. Distinguishes *no marker*, *marker but dead process* (stale), *a live process that is not the daemon* (stale: the pid was reused), and *alive but not answering*. Exit code: `0` running, `1` stopped. `--json` prints the machine-readable form (`running`, `pid`, `port`, `host`, `url`, `state_dir`, `started_at`, `uptime_s`) |
| `restart` | `stop` + `start` with error handling |

The daemon listens on port 9785 by default. `--port N` on `start` or `restart`
chooses another; without it the port comes from `MAESTRO_DAEMON_PORT`, then
`[daemon] port` in `<state-dir>/config.toml`, then 9785. `0` means any free
port. If the port is used by another program, `start` fails with a message
that names the port and these options, and exits 1. Clients find the port in
`daemon.json`, so only the daemon needs to know it.

The `daemon.json` marker (written by the daemon itself) is the single source of
truth; `maestro daemon start` never keeps a second copy.

## skill

```text
maestro skill list
maestro skill status
maestro skill install [--agent NAME | --all]
maestro skill uninstall [--agent NAME]
```

Manages the global **`maestro-driven-development`** skill — the operational
instructions that make Maestro the default development execution backend for
supported coding agents. Each agent uses its own global mechanism: Claude Code
gets a global Agent Skill (`~/.claude/skills/maestro-driven-development/SKILL.md`);
Codex, GitHub Copilot CLI, Hermes, Pi, Cline, and OpenCode get a managed block
in their global instructions/rules file (OpenCode's is
`~/.config/opencode/AGENTS.md`); Cursor gets a global user rule
(`~/.cursor/rules/maestro-driven-development.mdc`); OpenHands gets the skill
inside `custom_instructions` of `~/.openhands/agent_settings.json`.

| Subcommand | Behavior |
|---|---|
| `list` | JSON: the managed skill, its source path, and every supported agent |
| `status` | JSON array per agent: `kind`, `display_name`, `mechanism`, `path`, `binary`, `detected` (CLI on PATH), `installed`. Codex also reports `legacy_installed`, which is true when an old block is still in `~/.codex/instructions.md`. For agents whose instructions live in one markdown file, an `error` key appears when that file exists but cannot be read, for example because it is not valid UTF-8 text; `installed` is then false because Maestro cannot tell whether its block is there |
| `install` | Installs the skill for every **detected** agent by default. `--agent NAME` targets one agent (adapter kind, binary name, or display name; installed even if not yet detected). `--all` installs for every supported agent regardless of detection. Updates are delete-then-reinstall: the existing skill is removed before the new one is written, so stale files from a previous Maestro version never survive |
| `uninstall` | Removes the skill from every agent where it is installed, or one `--agent NAME`. User-written content around a managed block is preserved; files that only ever contained the managed block are removed. An instructions file that cannot be read or is not valid UTF-8 is never rewritten: `install` and `uninstall` report an error for that agent and leave the file as it is, and the other agents are handled normally |

## run

```text
maestro run "<request>" [--title T] [--target A | --mode NAME] [--fallback A …]
                        [--no-wait] [--no-start-daemon] [--workspace DIR | --project DIR]
```

The one-line way to delegate. Starts the daemon if it is not running (unless
`--no-start-daemon` is given or `MAESTRO_DAEMON_URL` names an explicit
daemon), derives the title from the first line of the request (override with
`--title`), and, when neither `--target` nor `--mode` is given, picks a
registered agent that is actually installed instead of silently delegating to
`codex`. If no agent is registered, it exits 2 with a pointer to
`maestro quickstart` and `maestro demo`. Everything else is exactly
`maestro delegate` with that title and request.

## demo

```text
maestro demo [--keep]
```

Runs the flagship loop once, offline, in an isolated temporary state
directory: two deterministic fake agents (an implementer and a verifier
that fails its first pass, forcing one fix bounce), a work-mode delegation,
and the durable receipt. No real agent CLI and no network are needed, and
`~/.maestro` is never touched. `--keep` leaves the temporary workspace and
state in place and prints their path. Exits 2 when git is not on `PATH`.

## quickstart

```text
maestro quickstart [--skip-skill] [--workspace DIR | --project DIR]
```

One non-interactive command from a fresh install to a working Maestro:
checks the environment with `doctor` (stops with exit 1 if a blocking problem
is found), starts the daemon, registers discovered agent CLIs, installs the
global `maestro-driven-development` skill for detected agents (unless
`--skip-skill`), and prints the next three commands. Skill installation
never blocks setup. Existing registrations and skill configuration are
never overwritten.

## open

```text
maestro open [--no-browser]
```

Starts the daemon if needed and opens the web console in the default
browser. `--no-browser` just prints the console URL.

## delegate

```text
maestro delegate (--file FILE | --title T --request R [--target A | --mode NAME])
                 [--fallback A …] [--design-file FILE] [--branch NAME] [--agent-may-commit]
                 [--context TEXT …] [--context-file PATH …] [--skill DIR …]
                 [--no-wait] [--workspace DIR | --project DIR]
```

Submits a handoff to the daemon and, by default, blocks while streaming the
task's event stream.

| Option | Meaning |
|---|---|
| `--file FILE` | Handoff document file (TOML or JSON; 4-section or legacy format). Mutually exclusive in effect with the flag form — one of the two forms is required |
| `--title T` / `--request R` / `--target A` | Minimal handoff from flags. `--title` and `--request` are required in this form; `--target`/`--mode` are optional — without them the daemon resolves routing from config `[defaults]`, or parks the task with a question if no default is configured |
| `--mode NAME` | Apply the work-mode preset of that name (a `[modes.NAME]` config table) — it pins the implementer/verifier/reviewer/fixer agents for this task. With `--file`, a flag value overrides the file's `[routing] mode` |
| `--fallback A` | Fallback agent, tried in order after the target fails or is unavailable. Repeatable |
| `--design-file FILE` | File whose text becomes the handoff's authoritative design |
| `--agent-may-commit` | Allow the agent to commit its work to the task branch. Without it the agent is told not to commit, so its changes stay uncommitted for you to review. With `--file`, the flag sets the file's `[expectations] agent_may_commit` to true. Refused, exit 2, with `commit_policy = "no-commit"` |
| `--branch NAME` | Name for the task's git branch, for example `feat/login-form`. Without it the branch is `maestro/<task-id>`. With `--file`, the flag value overrides the file's `[expectations] branch`. The branch must not exist yet, and its name must not clash with an existing branch as a folder (with a branch `feat` present, `feat/login` cannot be created, and with `feat/x` present, `feat` cannot be created). An invalid, existing or clashing name exits 2 before any agent runs |
| `--context TEXT` | Add a `text` context entry to the handoff. Repeatable; labels are auto-numbered (`context-1`, …) |
| `--context-file PATH` | Add a `file` context entry for that path (inlined when ≤8KB, otherwise artifact-referenced). Repeatable; label = file stem |
| `--skill DIR` | Add a `skill` context entry: an [Agent Skills](https://agentskills.io/) directory containing a `SKILL.md`, staged for the task. Repeatable; label = directory name |
| `--no-wait` | Return immediately after enqueueing; prints the daemon's response (task id or queued notice) and exits 0 |

Output while waiting: a `[task] <id> — target=… workspace=…` line (`mode=…`
instead of `target=…` when a work mode is set), then stream lines — agent
output, `[state] <state>` (with `— <error>` or `(question: …)` annotations),
and `[usage] {…}`. Exit code follows the final state (0 for `completed`, 1
otherwise; 130 on Ctrl-C).

If the workspace already has an active task, the handoff is queued FIFO and the
command prints `{"queued": true, "reason": …}` and exits 0.

## task

```text
maestro task list [--workspace DIR | --project DIR]
maestro task status <task-id|number> [--workspace DIR | --project DIR]
maestro task show <task-id|number>        # alias of status
maestro task tail <task-id|number>
maestro task tail --all
maestro task audit <task-id>
maestro task receipt <task-id|number> [--json]
maestro task continue <task-id> --request "new instruction" [--context reuse|fresh] [--no-wait] [--branch NAME]
maestro task answer <task-id|number> <answer…> [--no-wait]
maestro task cancel <task-id|number> [--reason TEXT]
maestro task rename-branch <task-id|number> <new-branch>
maestro task cleanup <task-id|number> [--force]
```

Bare `maestro task <n>` is normalized to `task status`. This also works after
the top-level options, so `maestro --workspace DIR task 1` runs
`task status 1`. Top-level aliases: `maestro list …`, `maestro status <id> …`.

| Subcommand | Behavior |
|---|---|
| `list` | Prints JSON array of tasks (`task_id`, number, title, phase, workspace). Without a scope flag or `$MAESTRO_WORKSPACE`: all user-level tasks. With `--project`: tasks of that project. With an explicit `--workspace`: the project's tasks if the path is a project root or a `.claude/worktrees` parent, else exactly that workspace |
| `status` / `show` | Prints one task's state as JSON (see [Inspect tasks and artifacts](../how-to/inspect-tasks-and-artifacts.md#read-one-tasks-state) for the fields). Accepts a full task id or a numeric task number. Unknown references exit 2 |
| `tail` | Live-follows one task's event stream over SSE (no polling). Accepts a full task id or a numeric task number; the daemon resolves the number to the task id before the stream starts. An unknown reference exits 2 with a message instead of waiting. If the task has already finished, including a task that finished in an earlier daemon run, tail prints its final state and exits at once. If tail falls so far behind that the daemon drops the stream (an `overflow` event), tail prints a note that some output lines may be missing, subscribes again and keeps following, without printing an event twice. If the stream ends without a final state, tail asks the daemon for the task (`tasks/get`) and prints its final state when the task has finished. `--all` follows the global stream of every task and takes no task reference; with `--all` the exit code is always 0 (absent Ctrl-C). Giving neither a reference nor `--all`, or giving both, exits 2 |
| `audit` | Prints the durable record as JSON: title, state, workspace, branch, origin/target agents, attempts (agent, ok, exit code, duration, usage, error), the composed context entries (`context`, with their sources), accumulated usage, error, and parsed result files. Works after daemon restarts |
| `receipt` | Prints the **execution receipt** — a human-readable summary (or stable JSON with `--json`) of what happened on one task: final state; per-attempt phase, agent, duration, cost, and ok/error; the deterministic verification result and command; work-mode gate verdicts and bounce count; totals (wall-clock or attempt-sum duration, aggregated cost when any attempt reported one), plus turn count, task-knowledge schema metadata, and continuation context stats for continued tasks. The receipt is a projection of the durable task state — it works for running, completed, failed, and canceled tasks alike, and after daemon restarts. If a daemon is reachable the receipt is served over its API (`GET /tasks/<id>/receipt`); otherwise it is built locally from the state directory. Unknown references exit 2 when no daemon can answer |
| `continue` | Continues a finished task (completed/failed/canceled) with a new instruction: the same task id, workspace, branch, and routing resume — the follow-up turn runs under the handoff's fixer agent when one is pinned. `--context reuse` (default) injects the compact [task-knowledge snapshot](../reference/configuration.md#continuation--task-continuation-context); `--context fresh` starts a clean reasoning context. Blocks and streams the turn like `delegate` unless `--no-wait` prints the submission JSON and returns immediately. `--branch NAME` first renames the task's branch to NAME, with the same rules and refusals as `rename-branch`, and then runs the turn on it; for a task whose first turn could not create its branch, it sets the name this turn creates. Requires a reachable daemon; unknown tasks, exhausted delegation depth and a refused `--branch` exit 2 |
| `answer` | Answers the question a task in state `input-required` is waiting on, and the task resumes. `task status` shows the question, and what the task waits for (`routing`, `approval`, `question` or `gate`). The words of the answer are joined with spaces, so `maestro task answer 12 agent=codex model=gpt-5.6-luna` sends `agent=codex model=gpt-5.6-luna`. For a routing question, answer with an agent name such as `codex`. When the answer starts a new turn, the command streams it like `task continue`; `--no-wait` prints the result instead. If the task is still waiting after the answer (for example, the routing answer named an unknown agent), or the answer was queued behind another task in the workspace, the command prints the result and exits. Answering a task that is not waiting, or sending an empty answer, exits 2. Needs a running daemon. |
| `cancel` | Cancels a task that is waiting, queued or running, and prints the result as JSON. `--reason` is kept in the task's record. Canceling frees the task's workspace, so the next task queued for that workspace starts. Canceling a task that already finished exits 2. Needs a running daemon. |
| `cleanup` | Removes the git worktree of a task that ran next to a busy workspace, and prints the result as JSON (`task_id`, `run_dir`, `removed`, `reason`). The task's branch and its commits are always kept. For a task that ran in the workspace itself it removes nothing and says so, because Maestro never removes your checkout. Refused, exit 2, while the task is running or a turn is starting, and when the worktree has uncommitted changes; the message lists the files. `--force` removes a worktree with uncommitted changes anyway. A later `task continue` creates the worktree again from the branch; only committed work comes back. Needs a running daemon. |
| `rename-branch` | Renames a task's git branch and updates the task's record, so `task list`, `task status`, receipts and later `task continue` turns all use the new name. If you already renamed the branch yourself with `git branch -m`, the command only updates the record; it first checks git's reflog for that rename, and refuses if the new branch was not renamed from the task's branch, so an unrelated branch that happens to exist never becomes the task's branch. Only the local branch is renamed; a copy already pushed to a remote keeps its old name there. If the task has no branch yet, because it has not started or its first turn could not create the branch it asked for, the command changes the name that the next turn will create and prints `has no branch yet; its next turn will create <name>`. The new name must then be one that can be created, as at delegation. The command is refused while an agent is working on the task or a turn is starting, when the task uses `commit_policy = "no-commit"` (it never has a branch), when the new name already exists or clashes with an existing branch as a folder, and when neither the old nor the new branch exists. A `task continue` sent while a rename is under way waits for it to finish. It goes through the daemon when one is reachable and writes the state directory directly otherwise. Refusals and unknown tasks exit 2 |

## dashboard

```text
maestro dashboard
```

Full-screen terminal view of the local daemon, driven by SSE. Keys: `j`/down
and `k`/up move between tasks; `q`, Esc, or Ctrl-C quits. Exits 1 if no daemon
is reachable (message on stderr).

## agents

```text
maestro agents list
maestro agents add --name N --kind K [--display-name S] [--skill S …]
                   [--command CMD] [--input-mode arg|stdin]
                   [--output-format text|jsonl|rpc]
                   [--workspace-policy cwd|flag] [--token T]
maestro agents remove <name>
maestro agents discover
maestro agents register-discovered [--dry-run]
maestro agents status <name>
```

| Subcommand | Behavior |
|---|---|
| `list` | JSON array of registered agent specs (user-level, `~/.maestro/agents/<name>.toml`) |
| `add` | Registers an agent. `--kind` must be one of: `codex`, `claude_code`, `hermes`, `pi`, `cline`, `openhands`, `cursor`, `copilot`, `opencode`, `a2a_remote`, or `generic`. `--skill` is repeatable. For `generic`: `--command` is required in practice (supports `{prompt}` substitution); `--input-mode stdin` pipes the prompt instead; `--output-format jsonl` enables usage/cost parsing from JSON lines. For `a2a_remote`: `--command` is the daemon URL and `--token` its bearer token |
| `remove` | Unregisters by name; exits 2 if not registered |
| `discover` | Scans `PATH` for known agent CLIs and reports findings (does not register) |
| `register-discovered` | Converts discovery results into registrations programmatically: every found CLI that is not registered yet gets a default spec (`source="discovered"`). **Idempotent and conservative** — existing registrations (custom names, models, tokens, skills) are preserved exactly as-is. `--dry-run` reports what would be registered without writing |
| `status` | Registration + availability check for one agent: binary found, version, (for `a2a_remote`) remote agent card |

## peers

```text
maestro peers list
maestro peers add --name N --url URL
maestro peers remove <peer>
```

Manages the peer roster (`~/.maestro/peers.json`). `add` requires an
`http(s)` URL (exit 2 otherwise); manually added peers are marked `manual` and
never go stale. `list` prints key, status (`live`, `stale <N>s`, or `manual`),
name, and URL per peer; discovered peers go stale after ~15 s of silence.

## budgets

```text
maestro budgets
```

Prints configured caps and current spend from the claim journal: per-agent
totals (with an `(EXHAUSTED)` flag) and today's (UTC) total against the daily
cap. Prints a notice when no caps are configured (`MAESTRO_BUDGET_PER_AGENT_USD`
/ `MAESTRO_BUDGET_DAILY_USD`).

## config

```text
maestro config [--workspace DIR | --project DIR]
```

Prints the effective config for the resolved scope as JSON: Codex defaults,
routing `[defaults]`, work-mode presets, and standing context entries —
`{"model": …, "effort": …, "defaults": {"agent": …, "fallback": […], "model":
…, "effort": …}, "modes": {NAME: {"implementer": …, "verifier": …, "reviewer":
…, "fixer": …, "max_bounces": N}}, "context": {LABEL: {"label": …, "kind": …,
"text"|"path": …, "phases": […]}}}` — `model`/`effort` may be `null`,
`defaults` is `{}` when no `[defaults]` table is configured, `modes` is `{}`
when no presets are defined, and `context` is `{}` when no entries are. Entries
carry their source (`user config` / `project config`) after the config chain
merges them. See [Configuration reference](configuration.md).

## storage

```text
maestro storage migrate-memvara [--workspace DIR | --project DIR]
```

Imports legacy Memvara state into the current backend; prints a JSON summary.

## gc

```text
maestro gc [--days N] [--dry-run]
```

Deletes terminal tasks (phases `COMPLETE`/`FAILED`; canceled tasks land in
`FAILED`) older than `N` days (default 90). Age is taken from the task's state
directory or registry record. `--dry-run` lists what would be deleted without
deleting. Prints a JSON summary (`removed`, `kept`). Manual only — never runs
automatically.

A task that ran in a worktree of its own (see `maestro task cleanup`) has its
worktree removed together with its record, but only when the worktree has no
uncommitted changes. A task whose worktree has uncommitted changes is kept,
worktree and record both, and listed under `kept_worktrees` with its
`run_dir` and the changed files, so you can find the work. If git refuses to
remove a worktree (for example, it is locked), the task is kept too, and the
entry carries git's message in `error`. Branches are never removed.

It is safe to run while the daemon is working: gc removes each task under the
same locks the daemon uses to register tasks and append claims, so nothing the
daemon writes at that moment is lost. Before it removes a task, gc checks again
under those locks that the task is still finished and still older than `N`
days. If the task changed in the meantime (for example a follow-up started
and set its status back to working), gc keeps it and counts it in `kept`. Removed task
numbers are never given out again. gc is refused on the `memvara` storage
backend, which keeps claims as history and cannot drop them yet; nothing is
deleted in that case and the command exits 2.

This safety depends on file locking. On Windows, where Python has no `fcntl`
module, and on file systems that refuse `flock` (some NFS and SMB mounts),
Maestro cannot take the locks. It then prints a warning once that names the
lock file and carries on without the lock. In that case, stop the daemon
before you run `maestro gc`.

## doctor

```text
maestro doctor [--workspace DIR | --project DIR] [--json] [--fix]
```

`--fix` first applies the repairs that are safe to automate — starting the
daemon when one was expected but is not reachable, and registering
discovered agent CLIs that are not registered yet — then re-runs the report
and prints what it did (with `--json`, as `{"fixes": […], "report": …}`).
Configuration errors, an unwritable state directory, and missing agent
CLIs are left for a human; a failed repair is reported as an action string
instead of raising, so a half-fixed environment still prints a report.

Diagnoses whether this environment can run Maestro. Fast, deterministic, and
strictly read-only: it never modifies the environment, installs anything, or
changes `PATH`. The report covers:

- **Maestro / Python / system** — version, interpreter, platform.
- **State** — the state directory (`$MAESTRO_HOME` or `~/.maestro`): existence,
  writability, effective config paths, and storage backend; an error line when
  the configuration is invalid, the directory is unusable, or the configured
  storage backend cannot be loaded (for example `[storage] backend = "memvara"`
  when the `memvara` package is not installed).
- **Daemon** — reachability resolved like the CLI (env URL, or the
  `daemon.json` marker checked as `maestro daemon status` checks it: the
  marker's process must be alive and confirmed to be the daemon that wrote
  it), with auth status (`none`, `token`, or `missing` on a 401). A stale
  marker (dead process, or a pid now used by another program) is reported
  like no daemon, with `stale_marker: true` and a `detail` saying why. A
  missing daemon is reported, not failed.
- **Git** — installed and versioned.
- **Agents** — every known CLI kind (found/version/status) plus registered
  agents; missing optional agents are reported, never treated as failures.
- **Workspace** — the target directory: git root, project type (python/node/go/
  rust/make), read/write access, and the auto-detected verification command.
- **Budget** — configured caps and current spend.

`--json` prints the report as stable JSON (top-level keys `maestro`, `python`,
`system`, `state`, `daemon`, `git`, `agents`, `workspace`, `budget`, plus `ok`
and, when not ok, `problems`). Exit code: `0` when the environment is usable,
`1` when a genuinely blocking problem exists (unusable state directory, invalid
configuration, a configured storage backend that cannot be loaded, or an
explicitly passed workspace that does not exist). Missing
optional agents and a missing daemon never affect the exit code. Tokens are
never printed — only whether authentication applies.
