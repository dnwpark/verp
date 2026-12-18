/**
 * Verp lifecycle tracking extension for pi.
 *
 * Fires `verp _pi hook_*` subcommands on session and agent lifecycle events,
 * keeping the verp agents table up to date for the monitor.
 *
 * Deployed to DATA_DIR/pi-extension.ts by verp's init_pi_dir().
 * Loaded via `pi --extension DATA_DIR/pi-extension.ts` by `verp pi`.
 */

import type {
  ExtensionAPI,
  ExtensionContext,
} from "@earendil-works/pi-coding-agent";
import { Box, matchesKey, Text, truncateToWidth, wrapTextWithAnsi } from "@earendil-works/pi-tui";
import { Type } from "typebox";
import { execFileSync } from "node:child_process";
import { existsSync, unlinkSync } from "node:fs";
import { createServer, type Server } from "node:net";
import { basename, join } from "node:path";

export default function (pi: ExtensionAPI) {
  const verpPid = process.env.VERP_PID ?? "";

  function hook(subcommand: string, ...args: string[]) {
    try {
      execFileSync("verp", ["_pi", subcommand, ...args, String(Date.now())], {
        env: { ...process.env, VERP_PID: verpPid },
        stdio: "ignore",
      });
    } catch {}
  }

  // pi's context usage, as its footer shows it, passed along with hooks
  // that already run so team_status can report it.
  function contextFlags(ctx: ExtensionContext): string[] {
    const usage = ctx.getContextUsage();
    if (!usage) return [];
    const flags = ["--context-window", String(usage.contextWindow)];
    if (usage.tokens !== null) flags.push("--context-tokens", String(Math.round(usage.tokens)));
    return flags;
  }

  function sessionId(ctx: {
    sessionManager: { getSessionId(): string };
  }): string {
    return ctx.sessionManager.getSessionId();
  }

  // Session files are named <timestamp>_<id>.jsonl.
  function sessionIdFromFile(file: string): string {
    return basename(file, ".jsonl").split("_").slice(1).join("_");
  }

  // Team membership of this session. verp writes to this socket when the
  // membership changes; a slow poll catches missed nudges.
  type TeamState = {
    team: string;
    name: string;
    role: string;
    prompt: string;
    tools: string[];
    confirm_spawn: boolean;
  } | null;
  let teamState: TeamState = null;
  let teamFetched = false;
  const socketPath = verpPid ? `/tmp/verp-agent-${verpPid}.sock` : "";
  let server: Server | undefined;
  let poll: ReturnType<typeof setInterval> | undefined;

  async function refreshTeam(ctx: ExtensionContext) {
    const id = sessionId(ctx);
    if (!id) return;
    const result = await pi.exec("verp", ["_pi", "team_state", id], {
      timeout: 10_000,
    });
    if (result.code !== 0) return;
    try {
      teamState = JSON.parse(result.stdout) as TeamState;
      teamFetched = true;
    } catch {
      return;
    }
    applyTeamTools();
    announceMembership(ctx);
  }

  // Joining or leaving a team is announced in the conversation, since the
  // conversation before it happened under different rules. The last
  // announced membership is kept in the notice's details, so a resumed
  // session isn't told again and a session added while stopped is told
  // when it next starts.
  let announced: string | null | undefined;

  function membershipKey(state: TeamState): string | null {
    return state ? `${state.role}:${state.team}/${state.name}` : null;
  }

  function announceMembership(ctx: ExtensionContext) {
    if (announced === undefined) {
      announced = null;
      const entries = ctx.sessionManager.getBranch();
      for (let i = entries.length - 1; i >= 0; i--) {
        const entry = entries[i] as {
          type: string;
          customType?: string;
          details?: { membership?: string | null };
        };
        // A handoff's opening message says who the member is, so it counts
        // as an announcement too.
        if (
          entry.type === "custom_message" &&
          (entry.customType === "verp-team-notice" || entry.customType === "verp-handoff")
        ) {
          announced = entry.details?.membership ?? null;
          break;
        }
      }
    }
    const key = membershipKey(teamState);
    if (key === announced) return;
    let content: string;
    if (teamState) {
      content =
        teamState.role === "lead"
          ? `You're now the lead of the verp team \`${teamState.team}\`. Your system prompt has the lead's rules, and you have the team tools.`
          : `You've joined the verp team \`${teamState.team}\` as \`${teamState.name}\`. Your lead is \`${teamState.team}/lead\`. Your system prompt has the team's rules, and they replace any rules you followed before.`;
    } else {
      content =
        "You've left your verp team. The team's rules and tools no longer apply, and the rules in your system prompt do.";
    }
    announced = key;
    pi.sendMessage(
      {
        customType: "verp-team-notice",
        content,
        display: true,
        details: { membership: key },
      },
      { triggerTurn: false },
    );
  }

  pi.registerMessageRenderer("verp-team-notice", (message, { outputPad }, theme) => {
    const box = new Box(outputPad, 1, (t) => theme.bg("customMessageBg", t));
    box.addChild(new Text(theme.fg("accent", String(message.content)), 0, 0));
    return box;
  });

  // Team tools are registered inactive. Each refresh activates the ones
  // verp lists for the session's role and deactivates the rest.
  const teamToolNames = [
    "team_list",
    "team_status",
    "team_peek",
    "team_send",
    "team_ask",
    "team_history",
    "task_add",
    "task_list",
    "task_close",
    "task_link",
    "task_assign",
    "task_get",
    "team_notes_get",
    "team_notes_set",
    "team_resume",
    "team_stop",
    "team_spawn",
    "team_create_subteam",
    "team_retire",
    "team_compact",
    "team_handoff",
  ];

  function applyTeamTools() {
    const wanted = new Set(teamState?.tools ?? []);
    const active = pi.getActiveTools();
    const next = active.filter(
      (name) => !teamToolNames.includes(name) || wanted.has(name),
    );
    for (const name of teamToolNames) {
      if (wanted.has(name) && !next.includes(name)) next.push(name);
    }
    const changed =
      next.length !== active.length ||
      next.some((name) => !active.includes(name));
    if (changed) pi.setActiveTools(next);
  }

  // Rules that depend on team membership, added on every run so joining or
  // leaving a team takes effect without restarting. If the membership can't
  // be fetched, the session gets the default rules.
  const defaultPrompt =
    "Do not run state modifying git commands without my explicit permission.";

  pi.on("before_agent_start", async (event, ctx) => {
    if (!teamFetched) await refreshTeam(ctx);
    const prompt = teamState ? teamState.prompt : defaultPrompt;
    return { systemPrompt: `${event.systemPrompt}\n\n${prompt}` };
  });

  // Team messages. verp holds them until this session is idle, then the
  // extension delivers them all as one custom message that starts a run.
  // When a lead's message starts the run, the run's final assistant text
  // goes back to the lead as the reply.
  type InboxMessage = {
    id: number;
    kind: "send" | "ask" | "reply";
    from: string;
    body: string;
    outcome: string | null;
    re: string | null;
  };
  let replyTo: number | null = null;
  let lastAssistantText = "";
  let lastError: string | null = null;
  let compacting = false;
  let delivering = false;

  // What started the current run, shown in the monitor: you ("user"), a
  // lead's message ("lead") or members' replies ("reply"). A delivery sets
  // the source for the run it starts; anything else is the user. It holds
  // until the agent settles, so typing into a run a lead started keeps the
  // lead as its source.
  type RunSource = { source: "user" | "lead" | "reply"; peer?: string };
  let deliveredSource: RunSource | null = null;
  let runSource: RunSource | null = null;

  function formatMessage(message: InboxMessage): string {
    if (message.kind !== "reply") {
      return `Message from your lead ${message.from}:\n\n${message.body}\n\nYour final message in this run goes back to ${message.from} as your reply.`;
    }
    const note =
      message.outcome === "interrupted"
        ? " Its run was interrupted, so this may be partial."
        : message.outcome === "error"
          ? " Its run ended with an error."
          : message.outcome === "stopped"
          ? " It stopped before finishing your message, so this may be partial or empty."
          : "";
    const re = message.re ? ` to "${message.re}"` : "";
    return `Reply from ${message.from}${re}:${note}\n\n${message.body}`;
  }

  async function deliver(ctx: ExtensionContext) {
    if (!teamState || delivering || compacting || !ctx.isIdle()) return;
    if (replyTo !== null) return;
    delivering = true;
    try {
      const result = await pi.exec("verp", ["_pi", "inbox", sessionId(ctx)], {
        timeout: 10_000,
      });
      if (result.code !== 0) return;
      const messages = JSON.parse(result.stdout) as InboxMessage[];
      if (messages.length === 0) return;
      const send = messages.find((m) => m.kind !== "reply");
      replyTo = send ? send.id : null;
      deliveredSource = send
        ? { source: "lead", peer: send.from }
        : {
            source: "reply",
            peer: messages.length > 1 ? `${messages[0].from} +${messages.length - 1}` : messages[0].from,
          };
      lastAssistantText = "";
      lastError = null;
      pi.sendMessage(
        {
          customType: "verp-message",
          content: messages.map(formatMessage).join("\n\n"),
          display: true,
          details: { messages },
        },
        { deliverAs: "followUp", triggerTurn: true },
      );
    } catch {
    } finally {
      delivering = false;
    }
  }

  pi.on("message_end", async (event) => {
    const message = event.message as {
      role: string;
      content?: Array<{ type: string; text?: string }>;
      stopReason?: string;
      errorMessage?: string;
    };
    if (replyTo === null || message.role !== "assistant") return;
    // pi retries some errors, so only the last assistant message counts.
    lastError =
      message.stopReason === "error" ? message.errorMessage || "unknown error" : null;
    const text = (message.content ?? [])
      .filter((block) => block.type === "text" && block.text)
      .map((block) => block.text)
      .join("\n")
      .trim();
    if (text) lastAssistantText = text;
  });

  pi.registerMessageRenderer("verp-message", (message, { expanded, outputPad }, theme) => {
    const messages =
      (message.details as { messages?: InboxMessage[] } | undefined)?.messages ?? [];
    const lines = messages.map((m) => {
      const label =
        m.kind !== "reply"
          ? `from ${m.from}`
          : m.outcome === "completed"
            ? `reply from ${m.from}`
            : `reply from ${m.from} (${m.outcome})`;
      const body = expanded ? m.body : (m.body.split("\n")[0] ?? "");
      return `${theme.fg("accent", label)}${body ? `\n${body}` : ""}`;
    });
    const box = new Box(outputPad, 1, (t) => theme.bg("customMessageBg", t));
    box.addChild(new Text(lines.join("\n\n"), 0, 0));
    return box;
  });

  // When a lead's session starts, it gets the team's brief, notes, open
  // tasks and members, so it can rebuild its picture after a restart or a
  // new session. The digest of what was last added is kept in the message,
  // so an unchanged context isn't added again on every restart.
  async function addLeadContext(ctx: ExtensionContext) {
    const result = await pi.exec("verp", ["_pi", "lead_context", sessionId(ctx)], {
      timeout: 10_000,
    });
    if (result.code !== 0) return;
    let context: { text: string; digest: string } | null;
    try {
      context = JSON.parse(result.stdout);
    } catch {
      return;
    }
    if (!context) return;
    const entries = ctx.sessionManager.getBranch();
    for (let i = entries.length - 1; i >= 0; i--) {
      const entry = entries[i] as {
        type: string;
        customType?: string;
        details?: { digest?: string };
      };
      if (entry.type === "custom_message" && entry.customType === "verp-lead-context") {
        if (entry.details?.digest === context.digest) return;
        break;
      }
    }
    pi.sendMessage(
      {
        customType: "verp-lead-context",
        content: context.text,
        display: true,
        details: { digest: context.digest },
      },
      { triggerTurn: false },
    );
  }

  pi.registerMessageRenderer("verp-lead-context", (message, { expanded, outputPad }, theme) => {
    const text = String(message.content);
    const shown = expanded ? text : text.split("\n")[0];
    const box = new Box(outputPad, 1, (t) => theme.bg("customMessageBg", t));
    box.addChild(new Text(theme.fg("accent", "team context") + `\n${shown}`, 0, 0));
    return box;
  });

  // A lead's team_handoff moves this member to a fresh session, which
  // starts from this text.
  let pendingHandoff: string | null = null;

  pi.registerCommand("verp-handoff", {
    description: "Internal: move this team member to a fresh session for a handoff",
    handler: async (_args, ctx) => {
      const text = pendingHandoff;
      pendingHandoff = null;
      if (!text) {
        ctx.ui.notify("no handoff is pending", "warning");
        return;
      }
      const membership = membershipKey(teamState);
      await ctx.newSession({
        parentSession: ctx.sessionManager.getSessionFile(),
        withSession: async (next) => {
          await next.sendMessage(
            { customType: "verp-handoff", content: text, display: true, details: { membership } },
            { triggerTurn: false },
          );
        },
      });
    },
  });

  pi.registerMessageRenderer("verp-handoff", (message, { expanded, outputPad }, theme) => {
    const text = String(message.content);
    const shown = expanded ? text : text.split("\n")[0];
    const box = new Box(outputPad, 1, (t) => theme.bg("customMessageBg", t));
    box.addChild(new Text(theme.fg("accent", "handoff") + `\n${shown}`, 0, 0));
    return box;
  });

  // A lead's team_compact: compact this session if it's idle, and answer
  // once compaction finishes or fails.
  function handleRequest(
    ctx: ExtensionContext,
    line: string,
    answer: (result: Record<string, unknown>) => void,
  ) {
    let request: { compact?: string; handoff?: string };
    try {
      request = JSON.parse(line);
    } catch {
      answer({ error: "unreadable request" });
      return;
    }
    if (request.compact === undefined && request.handoff === undefined) {
      answer({ error: "unknown request" });
      return;
    }
    if (!ctx.isIdle() || compacting) {
      answer({ error: "busy" });
      return;
    }
    if (request.handoff !== undefined) {
      // Only commands can start a new session, so this goes through
      // /verp-handoff.
      pendingHandoff = request.handoff;
      pi.sendUserMessage("/verp-handoff", { expandPromptTemplates: true });
      answer({ ok: true });
      return;
    }
    ctx.compact({
      customInstructions: request.compact || undefined,
      onComplete: (result) =>
        answer({
          tokensBefore: result.tokensBefore,
          tokensAfter: result.estimatedTokensAfter ?? null,
        }),
      onError: (error) => answer({ error: error.message }),
    });
  }

  function listen(ctx: ExtensionContext, starting = false) {
    if (socketPath) {
      try {
        unlinkSync(socketPath);
      } catch {}
      // verp writes one line: `check` after a change, or a JSON request
      // that's answered on the same connection.
      server = createServer((socket) => {
        let received = "";
        socket.on("data", (chunk) => {
          received += chunk.toString();
          const newline = received.indexOf("\n");
          if (newline < 0) return;
          const line = received.slice(0, newline).trim();
          if (line.startsWith("{")) {
            handleRequest(ctx, line, (answer) => socket.end(`${JSON.stringify(answer)}\n`));
            return;
          }
          for (const wake of replyWaiters) wake();
          void refreshTeam(ctx).then(() => deliver(ctx));
          socket.end();
        });
        socket.on("error", () => {});
      });
      server.on("error", () => {});
      server.listen(socketPath);
    }
    poll = setInterval(
      () => void refreshTeam(ctx).then(() => deliver(ctx)),
      30_000,
    );
    void refreshTeam(ctx)
      .then(() => (starting ? addLeadContext(ctx) : undefined))
      .then(() => deliver(ctx));
  }

  function stopListening() {
    if (poll) clearInterval(poll);
    poll = undefined;
    server?.close();
    server = undefined;
    if (socketPath) {
      try {
        unlinkSync(socketPath);
      } catch {}
    }
  }

  // Registers the agent as soon as pi starts, so an idle session shows as
  // running. `/new`, `/resume` and forks replace the session in the same
  // process; verp moves a team member on the previous session to the new one.
  pi.on("session_start", async (event, ctx) => {
    const id = sessionId(ctx);
    const previous = event.previousSessionFile
      ? sessionIdFromFile(event.previousSessionFile)
      : "";
    const flags = ctx.sessionManager.getSessionFile() ? [] : ["--ephemeral"];
    if (id) {
      hook("hook_session_start", ...flags, id, ctx.cwd, previous, event.reason);
    }
    listen(ctx, event.reason !== "reload");
  });

  pi.on("session_shutdown", async (_event, ctx) => {
    stopListening();
    const id = sessionId(ctx);
    if (id && replyTo !== null) {
      await pi.exec(
        "verp",
        ["_pi", "reply", "--", id, String(replyTo), "stopped", lastAssistantText],
        { timeout: 10_000 },
      );
      replyTo = null;
    }
    if (id) hook("hook_session_end", id);
  });

  pi.on("agent_start", async (_event, ctx) => {
    if (runSource === null) {
      runSource = deliveredSource ?? { source: "user" };
      deliveredSource = null;
    }
    const id = sessionId(ctx);
    const flags = ["--source", runSource.source];
    if (runSource.peer) flags.push("--peer", runSource.peer);
    if (id) hook("hook_agent_start", ...flags, id, ctx.cwd);
  });

  pi.on("agent_settled", async (event, ctx) => {
    runSource = null;
    const id = sessionId(ctx);
    if (id) hook("hook_agent_settled", ...contextFlags(ctx), id, ctx.cwd);
    if (replyTo !== null) {
      const outcome = event.aborted ? "interrupted" : lastError ? "error" : "completed";
      const body =
        outcome === "error"
          ? [lastAssistantText, `Error: ${lastError}`].filter(Boolean).join("\n\n")
          : lastAssistantText;
      await pi.exec(
        "verp",
        ["_pi", "reply", "--", id, String(replyTo), outcome, body],
        { timeout: 10_000 },
      );
      replyTo = null;
      lastAssistantText = "";
    }
    await deliver(ctx);
  });

  pi.on("tool_call", async (event, ctx) => {
    const id = sessionId(ctx);
    if (id) hook("hook_tool_call", ...contextFlags(ctx), id, ctx.cwd, event.toolName);
  });

  pi.on("tool_result", async (event, ctx) => {
    const id = sessionId(ctx);
    if (id) hook("hook_tool_result", id, ctx.cwd, event.toolName);
  });

  // While an extension dialog waits for the user, eg. team_spawn's
  // confirmation, the monitor shows that the agent is waiting on you.
  pi.on("ui_prompt_start", async (_event, ctx) => {
    const id = sessionId(ctx);
    if (id) hook("hook_ui_prompt", id, ctx.cwd, "start");
  });

  pi.on("ui_prompt_end", async (_event, ctx) => {
    const id = sessionId(ctx);
    if (id) hook("hook_ui_prompt", id, ctx.cwd, ctx.isIdle() ? "end-idle" : "end");
  });

  pi.on("session_before_compact", async (_event, ctx) => {
    compacting = true;
    const id = sessionId(ctx);
    if (id) hook("hook_compact_start", id, ctx.cwd);
  });

  // A failed or cancelled compaction would otherwise leave the agent
  // showing `compacting`.
  pi.on("session_compact_failed", async (event, ctx) => {
    compacting = false;
    const id = sessionId(ctx);
    const reason = event.reason === "manual" ? "manual" : "threshold";
    if (id) hook("hook_compact_end", ...contextFlags(ctx), id, ctx.cwd, reason);
    await deliver(ctx);
  });

  pi.on("session_compact", async (event, ctx) => {
    compacting = false;
    const id = sessionId(ctx);
    if (id) hook("hook_compact_end", ...contextFlags(ctx), id, ctx.cwd, event.reason);
    await deliver(ctx);
  });

  // Managed skills directory: DATA_DIR/pi_dir/skills/
  // DATA_DIR matches verp's paths.py: $VERP_DATA_DIR or ~/.local/share/verp
  const dataDir =
    process.env.VERP_DATA_DIR ??
    join(process.env.HOME ?? "", ".local", "share", "verp");
  const piManagedDir = join(dataDir, "pi_dir");

  pi.on("resources_discover", async (_event, _ctx) => {
    const skillsPath = join(piManagedDir, "skills");
    if (existsSync(skillsPath)) {
      return { skillPaths: [skillsPath] };
    }
    return {};
  });

  pi.registerCommand("team", {
    description: "Join a verp team: /team join <team>/<name>",
    getArgumentCompletions: async (prefix: string) => {
      if (!"join ".startsWith(prefix) && !prefix.startsWith("join ")) {
        return null;
      }
      if (!prefix.startsWith("join ")) {
        return [{ value: "join ", label: "join" }];
      }
      const result = await pi.exec("verp", ["_pi", "team_paths"]);
      if (result.code !== 0) return null;
      const typed = prefix.slice("join ".length);
      const items = (JSON.parse(result.stdout) as string[])
        .filter((path) => path.startsWith(typed))
        .map((path) => ({ value: `join ${path}/`, label: path }));
      return items.length > 0 ? items : null;
    },
    handler: async (args, ctx) => {
      const [subcommand, address, ...rest] = args.trim().split(/\s+/);
      if (subcommand !== "join" || !address || rest.length > 0) {
        ctx.ui.notify("usage: /team join <team>/<name>", "warning");
        return;
      }
      const result = await pi.exec("verp", [
        "_pi",
        "team_join",
        sessionId(ctx),
        address,
      ]);
      if (result.code === 0) {
        ctx.ui.notify(result.stdout.trim(), "info");
      } else {
        ctx.ui.notify(result.stderr.trim() || "couldn't join the team", "error");
      }
      await refreshTeam(ctx);
    },
  });

  // Adding already-cloned repos to the current project as worktrees.
  async function verpAdd(repos: string[], cwd: string, signal?: AbortSignal) {
    const result = await pi.exec("verp", ["add", ...repos], {
      cwd,
      signal,
      timeout: 300_000,
    });
    const output = [result.stdout.trim(), result.stderr.trim()]
      .filter(Boolean)
      .join("\n");
    return { ok: result.code === 0, output };
  }

  async function repoNames(): Promise<string[]> {
    const result = await pi.exec("verp", ["_pi", "repos"]);
    if (result.code !== 0) return [];
    try {
      return JSON.parse(result.stdout) as string[];
    } catch {
      return [];
    }
  }

  pi.registerCommand("verp-add", {
    description: "Add cloned repos to the current verp project",
    getArgumentCompletions: async (prefix: string) => {
      const words = prefix.split(/\s+/);
      const typed = words.pop() ?? "";
      const before = words.length > 0 ? `${words.join(" ")} ` : "";
      const items = (await repoNames())
        .filter((repo) => repo.startsWith(typed))
        .map((repo) => ({ value: `${before}${repo}`, label: repo }));
      return items.length > 0 ? items : null;
    },
    handler: async (args, ctx) => {
      const repos = args.trim().split(/\s+/).filter(Boolean);
      if (repos.length === 0) {
        ctx.ui.notify("usage: /verp-add <repo>...", "warning");
        return;
      }
      const { ok, output } = await verpAdd(repos, ctx.cwd);
      ctx.ui.notify(output || (ok ? "added" : "verp add failed"), ok ? "info" : "error");
    },
  });

  pi.registerTool({
    name: "project_add_repo",
    label: "Add repo",
    description:
      "Add an already-cloned repo to the current verp project as a git worktree on the project's branch. It doesn't clone repos.",
    promptSnippet: "Add an already-cloned repo to the current verp project",
    promptGuidelines: [
      "Use project_add_repo to add a repo to the current verp project, instead of running `verp add` or `git worktree` yourself.",
    ],
    parameters: Type.Object({
      repo: Type.String({ description: "Repo name, as in `verp repo list`" }),
    }),
    async execute(_toolCallId, params, signal, _onUpdate, ctx) {
      const { ok, output } = await verpAdd([params.repo], ctx.cwd, signal);
      if (!ok) throw new Error(output || "verp add failed");
      return { content: [{ type: "text", text: output }], details: {} };
    },
  });

  pi.registerTool({
    name: "team_list",
    label: "Team list",
    description:
      "List your team's members and your subteams' leads. Each line has the member's address, its state (stopped, working, waiting_prompt and so on), how long ago it was last active, and its working directory.",
    promptSnippet: "List your team's members and their state",
    defaultActive: false,
    parameters: Type.Object({}),
    async execute(_toolCallId, _params, signal, _onUpdate, ctx) {
      const result = await pi.exec("verp", ["_pi", "team_list", sessionId(ctx)], {
        signal,
        timeout: 10_000,
      });
      if (result.code !== 0) {
        throw new Error(result.stderr.trim() || "verp _pi team_list failed");
      }
      return { content: [{ type: "text", text: result.stdout.trim() }], details: {} };
    },
  });

  // team_ask waits for the reply, waking on each nudge to check for it, with
  // a slow fallback check in case a nudge is missed.
  const replyWaiters = new Set<() => void>();

  function sleepUntilNudge(ms: number, signal?: AbortSignal): Promise<void> {
    return new Promise((resolve) => {
      const done = () => {
        clearTimeout(timer);
        replyWaiters.delete(done);
        signal?.removeEventListener("abort", done);
        resolve();
      };
      const timer = setTimeout(done, ms);
      replyWaiters.add(done);
      signal?.addEventListener("abort", done);
    });
  }

  async function sendToMember(
    sessionId: string,
    member: string,
    message: string,
    ask: boolean,
    signal?: AbortSignal,
  ): Promise<{ to: string; id: number }> {
    const flags = ask ? ["--ask"] : [];
    const result = await pi.exec(
      "verp",
      ["_pi", "team_send", ...flags, "--", sessionId, member, message],
      { signal, timeout: 10_000 },
    );
    if (result.code !== 0) {
      throw new Error(result.stderr.trim() || "verp _pi team_send failed");
    }
    return JSON.parse(result.stdout) as { to: string; id: number };
  }

  pi.registerTool({
    name: "team_ask",
    label: "Team ask",
    description:
      "Send a message to one of your members or subteam leads and wait for its reply, which this tool returns. Use it when you need the answer before you can continue.",
    promptSnippet: "Ask a team member something and wait for the reply",
    promptGuidelines: [
      "Use team_ask when you need a member's answer before you can continue, and team_send when you don't.",
      "To ask several members at once, call team_ask for each of them in parallel.",
    ],
    defaultActive: false,
    parameters: Type.Object({
      member: Type.String({
        description: "The member's name, eg. docs, or its address, eg. platform/docs",
      }),
      message: Type.String({ description: "The message. It must stand on its own." }),
      timeout_seconds: Type.Optional(
        Type.Number({
          description:
            "Stop waiting after this many seconds. The reply then arrives later as a message. Waits indefinitely by default.",
        }),
      ),
    }),
    async execute(_toolCallId, params, signal, _onUpdate, ctx) {
      const id = sessionId(ctx);
      const sent = await sendToMember(id, params.member, params.message, true, signal);
      const deadline =
        params.timeout_seconds === undefined
          ? Infinity
          : Date.now() + params.timeout_seconds * 1000;
      while (true) {
        const result = await pi.exec(
          "verp",
          ["_pi", "take_reply", "--", id, String(sent.id)],
          { timeout: 10_000 },
        );
        if (result.code === 0) {
          const reply = JSON.parse(result.stdout) as InboxMessage | null;
          if (reply) {
            return {
              content: [{ type: "text", text: formatMessage(reply) }],
              details: { reply },
            };
          }
        }
        if (signal?.aborted) {
          throw new Error(
            `Stopped waiting for ${sent.to}. Its reply will arrive later as a message.`,
          );
        }
        const left = deadline - Date.now();
        if (left <= 0) {
          return {
            content: [
              {
                type: "text",
                text: `${sent.to} hasn't replied after ${params.timeout_seconds} seconds. Its reply will arrive later as a message.`,
              },
            ],
            details: {},
          };
        }
        await sleepUntilNudge(Math.min(left, 10_000), signal);
      }
    },
  });

  pi.registerTool({
    name: "team_status",
    label: "Team status",
    description:
      "Check on one of your members or subteam leads without asking it: its live state, whether it's on your message, its project's git state against the primary branch, each branch's pull request, its context size and its last message. It doesn't interrupt the member and costs no tokens on its side.",
    promptSnippet: "Check a team member's state, git status and last message",
    promptGuidelines: [
      "To check on a member, use team_status first. It's free and doesn't interrupt. Use team_ask only when you need the member's own answer or want it to act.",
    ],
    defaultActive: false,
    parameters: Type.Object({
      member: Type.String({
        description: "The member's name, eg. docs, or its address, eg. platform/docs",
      }),
    }),
    async execute(_toolCallId, params, signal, _onUpdate, ctx) {
      const result = await pi.exec(
        "verp",
        ["_pi", "team_status", "--", sessionId(ctx), params.member],
        { signal, timeout: 60_000 },
      );
      if (result.code !== 0) {
        throw new Error(result.stderr.trim() || "verp _pi team_status failed");
      }
      return { content: [{ type: "text", text: result.stdout.trim() }], details: {} };
    },
  });

  pi.registerTool({
    name: "team_peek",
    label: "Team peek",
    description:
      "Ask a question of a read-only copy of a member's conversation, without interrupting the member. The copy knows everything the member knew as of its last saved message, can read its files, and can't act. The member never sees the question or the answer. Works on stopped members too. It costs as much as one turn over the member's whole conversation.",
    promptSnippet: "Ask a read-only copy of a member's conversation a question",
    promptGuidelines: [
      "Use team_peek for questions that need the member's understanding, like what's blocking it or how it approached something, when team_status isn't enough.",
      "team_peek only answers questions. The member never learns what its copy said, so if the member should change course, tell it with team_send or team_ask.",
    ],
    defaultActive: false,
    parameters: Type.Object({
      member: Type.String({
        description: "The member's name, eg. docs, or its address, eg. platform/docs",
      }),
      question: Type.String({ description: "The question for the member's copy" }),
    }),
    async execute(_toolCallId, params, signal, _onUpdate, ctx) {
      const result = await pi.exec(
        "verp",
        ["_pi", "team_peek", "--", sessionId(ctx), params.member, params.question],
        { signal, timeout: 16 * 60_000 },
      );
      if (result.code !== 0) {
        throw new Error(result.stderr.trim() || "verp _pi team_peek failed");
      }
      return { content: [{ type: "text", text: result.stdout.trim() }], details: {} };
    },
  });

  // Task tools all run `verp _pi <tool> -- <session id> ...args` and return
  // its output.
  async function taskCommand(
    tool: string,
    flags: string[],
    args: string[],
    sessionId: string,
    signal?: AbortSignal,
  ) {
    const result = await pi.exec("verp", ["_pi", tool, ...flags, "--", sessionId, ...args], {
      signal,
      timeout: 10_000,
    });
    if (result.code !== 0) {
      throw new Error(result.stderr.trim() || `verp _pi ${tool} failed`);
    }
    return { content: [{ type: "text" as const, text: result.stdout.trim() }], details: {} };
  }

  pi.registerTool({
    name: "task_add",
    label: "Task add",
    description:
      "Add a task to your team: a piece of work with a title and a body. The body is the brief its assignee gets, so write it with the Goal, Context, Scope, Acceptance and Interfaces headings. Optionally link an external issue, eg. a Linear issue ID and URL.",
    promptSnippet: "Add a task to your team",
    defaultActive: false,
    parameters: Type.Object({
      title: Type.String({ description: "A short title" }),
      body: Type.String({ description: "The brief, which must stand on its own" }),
      external_ref: Type.Optional(Type.String({ description: "An external issue ID, eg. ENG-123" })),
      external_url: Type.Optional(Type.String({ description: "The external issue's URL" })),
    }),
    async execute(_toolCallId, params, signal, _onUpdate, ctx) {
      const flags: string[] = [];
      if (params.external_ref) flags.push("--ref", params.external_ref);
      if (params.external_url) flags.push("--url", params.external_url);
      return taskCommand("task_add", flags, [params.title, params.body], sessionId(ctx), signal);
    },
  });

  pi.registerTool({
    name: "task_list",
    label: "Task list",
    description:
      "List your team's tasks, one per line: ID, open or closed, title, assignee and external issue.",
    promptSnippet: "List your team's tasks",
    defaultActive: false,
    parameters: Type.Object({
      include_closed: Type.Optional(
        Type.Boolean({ description: "Also list closed tasks. Defaults to false." }),
      ),
    }),
    async execute(_toolCallId, params, signal, _onUpdate, ctx) {
      const flags = params.include_closed ? ["--all"] : [];
      return taskCommand("task_list", flags, [], sessionId(ctx), signal);
    },
  });

  pi.registerTool({
    name: "task_link",
    label: "Task link",
    description:
      "Link one of your team's tasks to its issue, eg. a Linear issue, by its ID and optionally its URL. Replaces any link the task already has.",
    promptSnippet: "Link a team task to its issue",
    defaultActive: false,
    parameters: Type.Object({
      task: Type.Number({ description: "The task ID, eg. 3 for #3" }),
      external_ref: Type.String({ description: "The issue's ID, eg. ENG-123" }),
      external_url: Type.Optional(Type.String({ description: "The issue's URL" })),
    }),
    async execute(_toolCallId, params, signal, _onUpdate, ctx) {
      const flags = params.external_url ? ["--external-url", params.external_url] : [];
      return taskCommand(
        "task_link",
        flags,
        [String(params.task), params.external_ref],
        sessionId(ctx),
        signal,
      );
    },
  });

  pi.registerTool({
    name: "task_close",
    label: "Task close",
    description: "Close one of your team's tasks once its work is done or no longer needed.",
    promptSnippet: "Close a team task",
    defaultActive: false,
    parameters: Type.Object({
      task: Type.Number({ description: "The task ID, eg. 3 for #3" }),
    }),
    async execute(_toolCallId, params, signal, _onUpdate, ctx) {
      return taskCommand("task_close", [], [String(params.task)], sessionId(ctx), signal);
    },
  });

  pi.registerTool({
    name: "task_assign",
    label: "Task assign",
    description:
      "Assign one of your team's open tasks to a member or subteam lead, and send it the task's body as its brief. Like team_send, it returns right away and the member's reply arrives later as a message. It fails, and assigns nothing, if the member is stopped or still working on your previous message.",
    promptSnippet: "Assign a task to a member and send it the brief",
    promptGuidelines: [
      "Hand out work with task_assign rather than team_send, so the task records who's doing it and the member can reread its brief with task_get.",
    ],
    defaultActive: false,
    parameters: Type.Object({
      task: Type.Number({ description: "The task ID, eg. 3 for #3" }),
      member: Type.String({
        description: "The member's name, eg. docs, or its address, eg. platform/docs",
      }),
    }),
    async execute(_toolCallId, params, signal, _onUpdate, ctx) {
      return taskCommand(
        "task_assign",
        [],
        [String(params.task), params.member],
        sessionId(ctx),
        signal,
      );
    },
  });

  pi.registerTool({
    name: "task_get",
    label: "Task get",
    description:
      "Read the tasks assigned to you, with their full briefs and any external issue. Use it to recall your task, eg. after your conversation was compacted.",
    promptSnippet: "Read your assigned task",
    defaultActive: false,
    parameters: Type.Object({}),
    async execute(_toolCallId, _params, signal, _onUpdate, ctx) {
      return taskCommand("task_get", [], [], sessionId(ctx), signal);
    },
  });

  // Creating members and subteams waits for the user's confirmation in the
  // lead's terminal. Returns the tool result to give the lead if the user
  // declines, with their reason.
  // A confirmation whose text scrolls, since a brief can be longer than the
  // screen and pi's confirm dialog can't scroll. Falls back to confirm
  // outside the TUI.
  async function confirmScrollable(ctx: ExtensionContext, title: string, text: string) {
    if (ctx.mode !== "tui") return ctx.ui.confirm(title, text);
    return ctx.ui.custom<boolean>((tui, theme, _keybindings, done) => {
      let top = 0;
      return {
        render(width: number): string[] {
          const inner = Math.max(width - 2, 10);
          const body = text.split("\n").flatMap((line) => wrapTextWithAnsi(line, inner));
          // Leave room for the rest of pi's screen and the dialog's own lines.
          const height = Math.max(5, tui.terminal.rows - 10);
          const maxTop = Math.max(0, body.length - height);
          top = Math.min(Math.max(top, 0), maxTop);
          const shown = body.slice(top, top + height);
          const position =
            body.length > height
              ? `lines ${top + 1}-${top + shown.length} of ${body.length} · ↑↓ scroll · space/b page · `
              : "";
          return [
            theme.fg("accent", theme.bold(title)),
            "",
            ...shown.map((line) => ` ${line}`),
            "",
            theme.fg("dim", `${position}y/enter approve · n/esc decline`),
          ].map((line) => truncateToWidth(line, width));
        },
        handleInput(data: string): void {
          const page = Math.max(5, tui.terminal.rows - 10) - 1;
          // pi keeps PageUp and PageDown, so pages use less's keys.
          if (matchesKey(data, "up") || data === "k") top -= 1;
          else if (matchesKey(data, "down") || data === "j") top += 1;
          else if (data === "b") top -= page;
          else if (matchesKey(data, "space")) top += page;
          else if (data === "y" || data === "Y" || matchesKey(data, "enter")) return done(true);
          else if (data === "n" || data === "N" || matchesKey(data, "escape")) return done(false);
          else return;
          tui.requestRender();
        },
        invalidate(): void {},
      };
    });
  }

  async function askUser(
    ctx: ExtensionContext,
    title: string,
    summary: string,
    what: string,
  ) {
    // `verp config team.confirm_spawn false` turns the confirmation off.
    if (!ctx.hasUI || teamState?.confirm_spawn === false) return null;
    if (await confirmScrollable(ctx, title, summary)) return null;
    const reason = await ctx.ui.input("Why not? This goes back to the lead.", "optional");
    const why = reason?.trim() ? ` Their reason: ${reason.trim()}` : "";
    return {
      content: [{ type: "text" as const, text: `The user declined to ${what}.${why}` }],
      details: {},
    };
  }

  pi.registerTool({
    name: "team_create_subteam",
    label: "Team create subteam",
    description:
      "Create a subteam under your team for a large piece of work that needs several members: its lead project, named <team>/<name>/_, with worktrees for the given repos, and its lead, which is started in tmux and sent the brief. The subteam's lead plans its own work and members, and reports back to you. The user confirms first and may decline with a reason.",
    promptSnippet: "Create a subteam with its own lead",
    promptGuidelines: [
      "Create a subteam only for work big enough to need several members coordinating, eg. a whole project. Smaller work needs a member, made with team_spawn.",
      "If the user declines, follow their reason. Don't try again with the same request.",
    ],
    defaultActive: false,
    parameters: Type.Object({
      name: Type.String({ description: "The subteam's name, eg. user-auth" }),
      repos: Type.Array(Type.String(), {
        description: "Already-cloned repos for the subteam lead's project, as in `verp repo list`",
      }),
      brief: Type.String({
        description: "The subteam's brief. It's kept as the subteam's brief and sent to its lead.",
      }),
    }),
    async execute(_toolCallId, params, signal, _onUpdate, ctx) {
      const team = teamState?.team ?? "the team";
      const summary = [
        `Subteam: ${team}/${params.name}, led by ${team}/${params.name}/lead`,
        `Repos: ${params.repos.length ? params.repos.join(", ") : "none"}`,
        "",
        params.brief,
      ].join("\n");
      const declined = await askUser(
        ctx,
        `Create subteam ${team}/${params.name}?`,
        summary,
        `create the subteam ${params.name}`,
      );
      if (declined) return declined;
      const flags = params.repos.flatMap((repo) => ["--repo", repo]);
      const result = await pi.exec(
        "verp",
        ["_pi", "team_create_subteam", ...flags, "--", sessionId(ctx), params.name, params.brief],
        { signal, timeout: 5 * 60_000 },
      );
      if (result.code !== 0) {
        throw new Error(result.stderr.trim() || "verp _pi team_create_subteam failed");
      }
      return { content: [{ type: "text", text: result.stdout.trim() }], details: {} };
    },
  });

  pi.registerTool({
    name: "team_spawn",
    label: "Team spawn",
    description:
      "Add a new member to your team: create its project, named <team>/<name>, with worktrees for the given repos, start it in tmux, and give it either one of your team's open tasks (like task_assign) or a brief (like team_send). The user confirms first and may decline with a reason.",
    promptSnippet: "Create and start a new team member",
    promptGuidelines: [
      "Spawn a member for each piece of work that needs its own project. Give it a task with task, so the task records who's doing it, or a brief for work that isn't a task.",
      "If the user declines a spawn, follow their reason. Don't try again with the same request.",
    ],
    defaultActive: false,
    parameters: Type.Object({
      name: Type.String({ description: "The member's name, which is also its project's last segment, eg. docs" }),
      repos: Type.Array(Type.String(), { description: "Already-cloned repos for the project, as in `verp repo list`" }),
      task: Type.Optional(Type.Number({ description: "An open task to assign, eg. 3 for #3" })),
      brief: Type.Optional(Type.String({ description: "A brief to send instead of a task" })),
    }),
    async execute(_toolCallId, params, signal, _onUpdate, ctx) {
      const work =
        params.task !== undefined
          ? `Task #${params.task}`
          : (params.brief ?? "");
      const team = teamState?.team ?? "the team";
      const summary = [
        `Project: ${team}/${params.name}`,
        `Repos: ${params.repos.length ? params.repos.join(", ") : "none"}`,
        "",
        work,
      ].join("\n");
      const declined = await askUser(
        ctx,
        `Spawn ${team}/${params.name}?`,
        summary,
        `spawn ${params.name}`,
      );
      if (declined) return declined;
      const flags = params.repos.flatMap((repo) => ["--repo", repo]);
      if (params.task !== undefined) flags.push("--task", String(params.task));
      if (params.brief) flags.push("--brief", params.brief);
      const result = await pi.exec(
        "verp",
        ["_pi", "team_spawn", ...flags, "--", sessionId(ctx), params.name],
        { signal, timeout: 5 * 60_000 },
      );
      if (result.code !== 0) {
        throw new Error(result.stderr.trim() || "verp _pi team_spawn failed");
      }
      return { content: [{ type: "text", text: result.stdout.trim() }], details: {} };
    },
  });

  pi.registerTool({
    name: "team_handoff",
    label: "Team handoff",
    description:
      "Move one of your members to a fresh session when its context is full or cluttered. The member first writes a handoff summary, then continues as the same member in a new session that starts from that summary plus your brief, or its open tasks if you give none. Optionally send it a message to carry on, like team_send. The member must be running and not working on your message. Waits until the handoff is done.",
    promptSnippet: "Move a team member to a fresh session with a handoff summary",
    promptGuidelines: [
      "Prefer team_compact while a member's context is merely getting full. Use team_handoff when it's full again after compacting, or cluttered with work that no longer matters.",
    ],
    defaultActive: false,
    parameters: Type.Object({
      member: Type.String({
        description: "The member's name, eg. docs, or its address, eg. platform/docs",
      }),
      brief: Type.Optional(
        Type.String({ description: "What the new session should work on, instead of its open tasks" }),
      ),
      message: Type.Optional(
        Type.String({ description: "A message to send once the new session runs" }),
      ),
    }),
    async execute(_toolCallId, params, signal, _onUpdate, ctx) {
      const flags: string[] = [];
      if (params.brief) flags.push("--brief", params.brief);
      if (params.message) flags.push("--message", params.message);
      const result = await pi.exec(
        "verp",
        ["_pi", "team_handoff", ...flags, "--", sessionId(ctx), params.member],
        { signal, timeout: 12 * 60_000 },
      );
      if (result.code !== 0) {
        throw new Error(result.stderr.trim() || "verp _pi team_handoff failed");
      }
      return { content: [{ type: "text", text: result.stdout.trim() }], details: {} };
    },
  });

  pi.registerTool({
    name: "team_compact",
    label: "Team compact",
    description:
      "Compact one of your members' conversation, summarizing older parts to free context, optionally with what to focus the summary on. The member must be idle. Waits until compaction finishes.",
    promptSnippet: "Compact a team member's conversation",
    promptGuidelines: [
      "Compact a member when team_status shows its context getting full and it's between pieces of work. Say what to keep in focus, eg. its task and open decisions.",
    ],
    defaultActive: false,
    parameters: Type.Object({
      member: Type.String({
        description: "The member's name, eg. docs, or its address, eg. platform/docs",
      }),
      focus: Type.Optional(
        Type.String({ description: "What the summary should focus on" }),
      ),
    }),
    async execute(_toolCallId, params, signal, _onUpdate, ctx) {
      const flags = params.focus ? ["--focus", params.focus] : [];
      const result = await pi.exec(
        "verp",
        ["_pi", "team_compact", ...flags, "--", sessionId(ctx), params.member],
        { signal, timeout: 10 * 60_000 },
      );
      if (result.code !== 0) {
        throw new Error(result.stderr.trim() || "verp _pi team_compact failed");
      }
      return { content: [{ type: "text", text: result.stdout.trim() }], details: {} };
    },
  });

  pi.registerTool({
    name: "team_retire",
    label: "Team retire",
    description:
      "Finish with one of your members: stop it if it's running and remove it from the team. Its project, branch and pull requests stay, for review or merge. Its conversation stays in history, and team_history still shows your messages with it. Given a subteam's lead, it retires the whole subteam, with its members and any subteams below it.",
    promptSnippet: "Retire a team member whose work is done",
    promptGuidelines: [
      "Retire a member once its work is done, eg. its pull requests are merged, or when it's no longer needed. Reassign or close its open tasks first.",
    ],
    defaultActive: false,
    parameters: Type.Object({
      member: Type.String({
        description: "The member's name, eg. docs, or its address, eg. platform/docs",
      }),
    }),
    async execute(_toolCallId, params, signal, _onUpdate, ctx) {
      return taskCommand("team_retire", [], [params.member], sessionId(ctx), signal);
    },
  });

  pi.registerTool({
    name: "team_resume",
    label: "Team resume",
    description:
      "Start one of your stopped members or subteam leads, in a window of the team's tmux session, with its conversation as it was. Optionally give it a message, sent once it's running, like team_send.",
    promptSnippet: "Start a stopped team member",
    promptGuidelines: [
      "Before resuming a member, check with team_status or team_peek whether it's needed. Both work on stopped members.",
    ],
    defaultActive: false,
    parameters: Type.Object({
      member: Type.String({
        description: "The member's name, eg. docs, or its address, eg. platform/docs",
      }),
      message: Type.Optional(
        Type.String({ description: "A message to send once it's running" }),
      ),
    }),
    async execute(_toolCallId, params, signal, _onUpdate, ctx) {
      const flags = params.message ? ["--message", params.message] : [];
      const result = await pi.exec(
        "verp",
        ["_pi", "team_resume", ...flags, "--", sessionId(ctx), params.member],
        { signal, timeout: 60_000 },
      );
      if (result.code !== 0) {
        throw new Error(result.stderr.trim() || "verp _pi team_resume failed");
      }
      return { content: [{ type: "text", text: result.stdout.trim() }], details: {} };
    },
  });

  pi.registerTool({
    name: "team_stop",
    label: "Team stop",
    description:
      "Stop one of your members or subteam leads. Its conversation is kept, so team_resume can start it again. Any run is interrupted.",
    promptSnippet: "Stop a team member",
    promptGuidelines: [
      "Only use team_stop on a member that's stuck, eg. a run that never ends, or when the user asks. Check with team_peek first.",
    ],
    defaultActive: false,
    parameters: Type.Object({
      member: Type.String({
        description: "The member's name, eg. docs, or its address, eg. platform/docs",
      }),
    }),
    async execute(_toolCallId, params, signal, _onUpdate, ctx) {
      return taskCommand("team_stop", [], [params.member], sessionId(ctx), signal);
    },
  });

  pi.registerTool({
    name: "team_notes_get",
    label: "Team notes get",
    description:
      "Read your team's notes: the plan and decisions you keep there. They survive compaction and new sessions.",
    promptSnippet: "Read your team's notes",
    defaultActive: false,
    parameters: Type.Object({}),
    async execute(_toolCallId, _params, signal, _onUpdate, ctx) {
      return taskCommand("team_notes_get", [], [], sessionId(ctx), signal);
    },
  });

  pi.registerTool({
    name: "team_notes_set",
    label: "Team notes set",
    description:
      "Replace your team's notes with new text, at most 6000 characters. Keep the current plan, key decisions and anything you'd need to pick the work up again after a new session. Read them first with team_notes_get so you don't drop anything.",
    promptSnippet: "Replace your team's notes",
    defaultActive: false,
    parameters: Type.Object({
      notes: Type.String({ description: "The full new notes, in markdown" }),
    }),
    async execute(_toolCallId, params, signal, _onUpdate, ctx) {
      return taskCommand("team_notes_set", [], [params.notes], sessionId(ctx), signal);
    },
  });

  pi.registerTool({
    name: "team_history",
    label: "Team history",
    description:
      "Re-read the messages between you and one of your members or subteam leads, oldest first. Each has its time, direction, kind and outcome. Very long bodies are cut.",
    promptSnippet: "Re-read past messages with a team member",
    defaultActive: false,
    parameters: Type.Object({
      member: Type.String({
        description: "The member's name, eg. docs, or its address, eg. platform/docs",
      }),
      limit: Type.Optional(
        Type.Number({ description: "How many of the latest messages to show. Defaults to 10." }),
      ),
    }),
    async execute(_toolCallId, params, signal, _onUpdate, ctx) {
      const limit = String(Math.max(1, Math.floor(params.limit ?? 10)));
      const result = await pi.exec(
        "verp",
        ["_pi", "team_history", "--", sessionId(ctx), params.member, limit],
        { signal, timeout: 10_000 },
      );
      if (result.code !== 0) {
        throw new Error(result.stderr.trim() || "verp _pi team_history failed");
      }
      return { content: [{ type: "text", text: result.stdout.trim() }], details: {} };
    },
  });

  pi.registerTool({
    name: "team_send",
    label: "Team send",
    description:
      "Send a message to one of your members or subteam leads, such as a brief or a question. It returns right away. The member works on it when it's idle, and its final message arrives later as a reply.",
    promptSnippet: "Send a brief or question to a team member",
    promptGuidelines: [
      "Use team_send to give a member work or ask it something. Its reply arrives later as a message, so don't wait or poll for it.",
      "A member handles one of your messages at a time. Wait for its reply before you send it another.",
    ],
    defaultActive: false,
    parameters: Type.Object({
      member: Type.String({
        description: "The member's name, eg. docs, or its address, eg. platform/docs",
      }),
      message: Type.String({ description: "The message. It must stand on its own." }),
    }),
    async execute(_toolCallId, params, signal, _onUpdate, ctx) {
      const sent = await sendToMember(
        sessionId(ctx),
        params.member,
        params.message,
        false,
        signal,
      );
      return {
        content: [
          {
            type: "text",
            text: `Sent to ${sent.to}. Its reply will arrive as a message when it finishes.`,
          },
        ],
        details: {},
      };
    },
  });

  pi.registerShortcut("ctrl+\\", {
    description: "Jump to verp monitor",
    handler: async (ctx) => {
      try {
        // Only registers the agent as waiting_prompt if not already present;
        // leaves status unchanged if already registered.
        const id = sessionId(ctx);
        if (id) hook("hook_jump", id, ctx.cwd);
        execFileSync("verp", ["agent", "monitor"], {
          stdio: "ignore",
        });
      } catch {}
    },
  });
}
