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
  type TeamState = { team: string; name: string; role: string } | null;
  let teamState: TeamState = null;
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
    } catch {}
  }

  function listen(ctx: ExtensionContext) {
    if (socketPath) {
      try {
        unlinkSync(socketPath);
      } catch {}
      server = createServer((socket) => {
        socket.on("data", () => {
          void refreshTeam(ctx);
          socket.end();
        });
        socket.on("error", () => {});
      });
      server.on("error", () => {});
      server.listen(socketPath);
    }
    poll = setInterval(() => void refreshTeam(ctx), 30_000);
    void refreshTeam(ctx);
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
    listen(ctx);
  });

  pi.on("session_shutdown", async (_event, ctx) => {
    stopListening();
    const id = sessionId(ctx);
    if (id) hook("hook_session_end", id);
  });

  pi.on("agent_start", async (_event, ctx) => {
    const id = sessionId(ctx);
    if (id) hook("hook_agent_start", id, ctx.cwd);
  });

  pi.on("agent_settled", async (_event, ctx) => {
    const id = sessionId(ctx);
    if (id) hook("hook_agent_settled", id, ctx.cwd);
  });

  pi.on("tool_call", async (event, ctx) => {
    const id = sessionId(ctx);
    if (id) hook("hook_tool_call", id, ctx.cwd, event.toolName);
  });

  pi.on("tool_result", async (event, ctx) => {
    const id = sessionId(ctx);
    if (id) hook("hook_tool_result", id, ctx.cwd, event.toolName);
  });

  pi.on("session_before_compact", async (_event, ctx) => {
    const id = sessionId(ctx);
    if (id) hook("hook_compact_start", id, ctx.cwd);
  });

  pi.on("session_compact", async (event, ctx) => {
    const id = sessionId(ctx);
    if (id) hook("hook_compact_end", id, ctx.cwd, event.reason);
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
