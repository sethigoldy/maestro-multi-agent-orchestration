// Pure pieces of the "new task" form: title derivation and the handoff
// document sent to the daemon's tasks/delegate method. Kept free of React
// so they are tested without a browser (see tests/test_console_js.py).

const MAX_TITLE_CHARS = 72;

// A task title from a free-form request: its first line, shortened. Mirrors
// maestro.onboard.derive_title so the console and `maestro run` agree.
export function deriveTitle(prompt) {
  const first = String(prompt || "").trim().split(/\r?\n/)[0].replace(/\s+/g, " ").trim();
  if (!first) return "Untitled task";
  if (first.length <= MAX_TITLE_CHARS) return first;
  return `${first.slice(0, MAX_TITLE_CHARS - 3).trimEnd()}...`;
}

// The handoff document for tasks/delegate. An explicit agent choice is
// marked explicit_target so a work-mode preset cannot silently override it;
// with no agent chosen the routing section is omitted, so the daemon
// resolves from [defaults] or parks the task with a question, exactly as
// `maestro delegate` does without --target/--mode.
export function buildHandoff({ request, title, agent }) {
  const handoff = {
    handoff: {
      title: String(title || "").trim() || deriveTitle(request),
      request: String(request || "").trim(),
    },
  };
  if (agent) {
    handoff.routing = { target_agent: agent, explicit_target: true };
  }
  return handoff;
}
