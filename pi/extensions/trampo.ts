import { execFile } from "node:child_process";
import { createHash } from "node:crypto";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { fileURLToPath } from "node:url";
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(HERE, "..", "..");
const CORE_ROOT = path.join(REPO_ROOT, "core");
const HOOKS_PY = path.join(CORE_ROOT, "scripts", "hooks.py");
const DOCTOR_PY = path.join(CORE_ROOT, "scripts", "doctor.py");

const CLAUDE_SLASH_RE = /^\/trampo-([a-z0-9-]+):([a-z0-9-]+)(\s+[\s\S]*)?$/;
const TYPED_ENTRY = "trampo-typed";

interface HookOutput {
  code: number;
  stdout: string;
  stderr: string;
}

function trampoConfigDir(): string {
  const xdg = process.env.XDG_CONFIG_HOME ?? "";
  const base = path.isAbsolute(xdg) ? xdg : path.join(os.homedir(), ".config");
  return path.join(base, "trampo");
}

function findWorkspace(startDir: string, sessionId?: string): string | null {
  let cur = path.resolve(startDir);
  while (true) {
    if (fs.existsSync(path.join(cur, "workspace.yaml"))) {
      return cur;
    }
    const parent = path.dirname(cur);
    if (parent === cur) break;
    cur = parent;
  }

  const cfgDir = trampoConfigDir();
  const boundDir = path.join(cfgDir, "bound");
  if (fs.existsSync(boundDir)) {
    try {
      const realStart = fs.realpathSync(startDir);
      for (const name of fs.readdirSync(boundDir).sort()) {
        try {
          const b = JSON.parse(fs.readFileSync(path.join(boundDir, name), "utf8"));
          if (b && typeof b.worktree === "string" && typeof b.workspace === "string") {
            const tree = fs.existsSync(b.worktree) ? fs.realpathSync(b.worktree) : path.resolve(b.worktree);
            if (
              (realStart === tree || realStart.startsWith(tree + path.sep)) &&
              fs.existsSync(path.join(b.workspace, "workspace.yaml"))
            ) {
              return b.workspace;
            }
          }
        } catch {
          // ignore unreadable binding entry
        }
      }
    } catch {
      // ignore missing realpath
    }
  }

  if (sessionId) {
    const safe = sessionId.replace(/[^\w-]/g, "");
    if (safe) {
      const sittingFile = path.join(cfgDir, "sittings", safe);
      if (fs.existsSync(sittingFile)) {
        try {
          const known = fs.readFileSync(sittingFile, "utf8").trim();
          if (known && fs.existsSync(path.join(known, "workspace.yaml"))) {
            return known;
          }
        } catch {
          // ignore
        }
      }
    }
  }

  return null;
}

function pluginRootForPath(filePath: string): string | null {
  const resolved = path.resolve(filePath);
  const corePrefix = CORE_ROOT + path.sep;
  if (resolved === CORE_ROOT || resolved.startsWith(corePrefix)) {
    return CORE_ROOT;
  }
  const modulesRoot = path.join(REPO_ROOT, "modules") + path.sep;
  if (resolved.startsWith(modulesRoot)) {
    const rel = resolved.slice(modulesRoot.length);
    const mod = rel.split(path.sep)[0];
    if (mod) return path.join(REPO_ROOT, "modules", mod);
  }
  return null;
}

function expandPluginVars(text: string, pluginRoot: string): string {
  if (!text.includes("CLAUDE_PLUGIN_ROOT") && !text.includes("/trampo-")) {
    return text;
  }
  return text
    .replace(/\$\{CLAUDE_PLUGIN_ROOT\}/g, pluginRoot)
    .replace(/\$CLAUDE_PLUGIN_ROOT\b/g, pluginRoot)
    .replace(/\/trampo-[a-z0-9-]+:([a-z0-9-]+)/g, "/skill:$1");
}

function runPython(script: string, args: string[], stdinPayload: unknown, timeoutMs = 15000): Promise<HookOutput> {
  return new Promise((resolve) => {
    const child = execFile(
      "python3",
      ["-B", script, ...args],
      { timeout: timeoutMs, maxBuffer: 2 * 1024 * 1024, env: process.env },
      (err, stdout, stderr) => {
        let code = 0;
        if (err) {
          const rawCode = (err as { code?: number | string }).code;
          code = typeof rawCode === "number" ? rawCode : 1;
        }
        resolve({ code, stdout: stdout ?? "", stderr: stderr ?? "" });
      },
    );
    if (child.stdin) {
      if (stdinPayload !== undefined) {
        child.stdin.write(JSON.stringify(stdinPayload));
      }
      child.stdin.end();
    }
  });
}

function syncSessionEnv(ctx: ExtensionContext): { sessionId: string; transcriptPath: string } {
  const sessionId = ctx.sessionManager.getSessionId();
  const transcriptPath = ctx.sessionManager.getSessionFile() ?? "";
  process.env.TRAMPO_HOME = REPO_ROOT;
  process.env.PI_SESSION_ID = sessionId;
  process.env.TRAMPO_SESSION_ID = sessionId;
  return { sessionId, transcriptPath };
}

function extractLastAssistantText(contextEntries: readonly unknown[]): string {
  for (let i = contextEntries.length - 1; i >= 0; i--) {
    const m = contextEntries[i] as { role?: string; content?: unknown };
    if (m?.role !== "assistant" || !Array.isArray(m.content)) continue;
    const hasToolCall = m.content.some(
      (b) => typeof b === "object" && b !== null && (b as { type?: string }).type === "toolCall",
    );
    if (hasToolCall) continue;
    const text = m.content
      .filter((b): b is { type: "text"; text: string } => typeof b === "object" && b !== null && (b as { type?: string }).type === "text")
      .map((b) => b.text)
      .join("");
    if (text.trim()) return text;
  }
  return "";
}

async function evaluateGate(
  toolName: string,
  input: Record<string, unknown>,
  cwd: string,
  sessionId: string,
  transcriptPath: string,
): Promise<{ block: true; reason: string } | undefined> {
  const res = await runPython(
    HOOKS_PY,
    ["gate"],
    {
      hook_event_name: "PreToolUse",
      tool_name: toolName,
      tool_input: input,
      cwd,
      session_id: sessionId,
      transcript_path: transcriptPath,
    },
    15000,
  );

  if (res.code === 2) {
    return {
      block: true,
      reason: res.stderr.trim() || "Blocked by Trampo gate hook.",
    };
  }
  return undefined;
}

function skillPart(part: string): string {
  return part === "core" ? path.join(CORE_ROOT, "skills") : path.join(REPO_ROOT, "modules", part, "skills");
}

function insidePackage(file: string, top: string): boolean {
  try {
    const real = fs.realpathSync(file);
    const root = fs.realpathSync(top) + path.sep;
    return real.startsWith(root);
  } catch {
    return false;
  }
}

function packageSkillRefusal(commands: readonly { name: string; sourceInfo?: { path?: string } }[], part: string, skill: string): string | null {
  const named = commands.filter((c) => c.name === `skill:${skill}`);
  const file = named.length === 1 ? named[0].sourceInfo?.path : undefined;
  if (file && insidePackage(file, skillPart(part))) return null;
  return `/skill:${skill} is not the skill the ${part} part of the Trampo package ships (${
    named.length === 0 ? "no skill of that name is loaded" : "a skill of that name comes from outside the package, or more than one is loaded"
  }), so it was not run. Remove the other skill of that name, or run the one you mean by its path.`;
}

function rewriteReadSkillResult<T extends { type: string; text?: string }>(
  blocks: T[],
  cwd: string,
  input: Record<string, unknown>,
): T[] | undefined {
  const rawPath = typeof input.path === "string" ? input.path : "";
  if (!rawPath || !rawPath.endsWith(".md")) return undefined;
  const pluginRoot = pluginRootForPath(path.resolve(cwd, rawPath));
  if (!pluginRoot) return undefined;

  let changed = false;
  const patched = blocks.map((block) => {
    if (block.type !== "text" || typeof block.text !== "string") return block;
    const updated = expandPluginVars(block.text, pluginRoot);
    if (updated === block.text) return block;
    changed = true;
    return { ...block, text: updated };
  });
  return changed ? patched : undefined;
}

export default function trampoExtension(pi: ExtensionAPI) {
  let cachedIndexWorkspace: string | null = null;
  let cachedIndexText = "";
  let pendingIndexPromise: Promise<void> | null = null;
  let pendingStart: Promise<void> | null = null;
  let stopHookRetried = false;

  async function refreshIndex(cwd: string, sessionId: string, transcriptPath: string): Promise<void> {
    const ws = findWorkspace(cwd, sessionId);
    if (!ws) {
      cachedIndexWorkspace = null;
      cachedIndexText = "";
      return;
    }
    const res = await runPython(
      HOOKS_PY,
      ["index"],
      { cwd, session_id: sessionId, transcript_path: transcriptPath },
      5000,
    );
    if (res.code === 0 && res.stdout.trim()) {
      cachedIndexWorkspace = ws;
      cachedIndexText = res.stdout.trim();
    }
  }

  pi.on("input", async (event, ctx) => {
    if (event.source === "interactive" && event.text) {
      pi.appendEntry(TYPED_ENTRY, { sha: createHash("sha256").update(event.text, "utf8").digest("hex") });
    }
    if (event.source === "extension") return { action: "continue" };
    const m = CLAUDE_SLASH_RE.exec(event.text.trim());
    if (!m) return { action: "continue" };
    const refusal = packageSkillRefusal(pi.getCommands(), m[1], m[2]);
    if (refusal) {
      if (ctx.hasUI) ctx.ui.notify(refusal, "error");
      return { action: "handled" };
    }
    return { action: "transform", text: `/skill:${m[2]}${m[3] ?? ""}` };
  });

  pi.on("session_start", async (event, ctx) => {
    stopHookRetried = false;
    const { sessionId, transcriptPath } = syncSessionEnv(ctx);

    if (event.reason === "startup" || event.reason === "new" || event.reason === "resume") {
      pendingStart = runPython(
        HOOKS_PY,
        ["start"],
        { cwd: ctx.cwd, session_id: sessionId, transcript_path: transcriptPath },
        20000,
      ).then((res) => {
        if (res.stdout.trim() && ctx.hasUI) {
          ctx.ui.notify(res.stdout.trim(), "warning");
        }
      });
    }

    const ws = findWorkspace(ctx.cwd, sessionId);
    if (!ws) {
      cachedIndexWorkspace = null;
      cachedIndexText = "";
      pendingIndexPromise = null;
      return;
    }
    pendingIndexPromise = refreshIndex(ctx.cwd, sessionId, transcriptPath).finally(() => {
      pendingIndexPromise = null;
    });
  });

  pi.on("session_shutdown", async () => {
    pendingIndexPromise = null;
  });

  pi.on("session_compact", async (_event, ctx) => {
    const { sessionId, transcriptPath } = syncSessionEnv(ctx);
    pendingIndexPromise = refreshIndex(ctx.cwd, sessionId, transcriptPath).finally(() => {
      pendingIndexPromise = null;
    });
  });

  pi.on("before_agent_start", async (event, ctx) => {
    const { sessionId, transcriptPath } = syncSessionEnv(ctx);
    if (pendingStart) await pendingStart;

    if (event.messageType === "user") {
      stopHookRetried = false;
    }

    const ws = findWorkspace(ctx.cwd, sessionId);
    if (!ws) return;

    if (pendingIndexPromise) {
      await pendingIndexPromise;
    }
    if (cachedIndexWorkspace !== ws || !cachedIndexText) {
      await refreshIndex(ctx.cwd, sessionId, transcriptPath);
    }
    if (cachedIndexText) {
      event.systemPromptOptions.sections["trampo_memory_index"] = cachedIndexText;
    }

    if (event.messageType === "user") {
      const res = await runPython(
        HOOKS_PY,
        ["touch"],
        { cwd: ctx.cwd, session_id: sessionId, transcript_path: transcriptPath },
        5000,
      );
      const note = res.stdout.trim();
      if (note) {
        return {
          message: {
            customType: "trampo-touch",
            content: note,
            display: false,
          },
        };
      }
    }
  });

  pi.on("tool_call", async (event, ctx) => {
    if (pendingStart) await pendingStart;
    const { sessionId, transcriptPath } = syncSessionEnv(ctx);
    return evaluateGate(event.toolName, (event.input ?? {}) as Record<string, unknown>, ctx.cwd, sessionId, transcriptPath);
  });

  pi.on("tool_result", async (event, ctx) => {
    if (event.toolName !== "read" || event.isError) return;
    const patched = rewriteReadSkillResult(event.content, ctx.cwd, (event.input ?? {}) as Record<string, unknown>);
    if (patched) return { content: patched };
  });

  pi.on("agent_before_settle", async (event, ctx) => {
    const { sessionId, transcriptPath } = syncSessionEnv(ctx);
    const res = await runPython(
      HOOKS_PY,
      ["sync-gate", "--with-needs-you"],
      {
        cwd: ctx.cwd,
        session_id: sessionId,
        transcript_path: transcriptPath,
        last_assistant_message: extractLastAssistantText(event.context),
        stop_hook_active: stopHookRetried,
      },
      20000,
    );

    const out = res.stdout.trim();
    if (!out) return;
    try {
      const parsed = JSON.parse(out) as { decision?: string; reason?: string };
      if (parsed.decision === "block" && parsed.reason) {
        stopHookRetried = true;
        return {
          entries: [
            ...event.entries,
            {
              type: "custom_message",
              customType: "trampo-stop-gate",
              content: parsed.reason,
              display: true,
            },
          ],
          continue: true,
        };
      }
    } catch {
      // ignore non-json stdout
    }
  });

  pi.registerCommand("trampo-doctor", {
    description: "Run Trampo workspace health check (doctor.py)",
    handler: async (args, ctx) => {
      const ws = findWorkspace(ctx.cwd, ctx.sessionManager.getSessionId());
      if (!ws) {
        ctx.ui.notify("No Trampo workspace (workspace.yaml) found in or above current directory.", "warning");
        return;
      }
      const extra = args.trim() === "--rebuild" ? ["--rebuild"] : [];
      const res = await runPython(DOCTOR_PY, [ws, ...extra], undefined, 30000);
      const summary = (res.stdout + "\n" + res.stderr).trim();
      ctx.ui.notify(summary || "doctor completed.", res.code === 0 ? "info" : "error");
    },
  });
}
