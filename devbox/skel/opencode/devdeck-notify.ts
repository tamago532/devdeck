// devdeck - SPDX-License-Identifier: GPL-3.0-or-later
// devdeck-notify: phone notification when opencode finishes a turn or waits for you.
// Calls /opt/devdeck/bin/agent-notify opencode <idle|input> <project dir> [session title],
// like the Claude Code and Codex hooks. (opencode 2.4 emits session.execution.*, not session.idle.)
// Installed by opencode-setup into ~/.config/opencode/plugins/.
import { spawn } from "node:child_process"
import { homedir } from "node:os"

const NOTIFY = "/opt/devdeck/bin/agent-notify"
const DONE = new Set(["session.execution.succeeded", "session.execution.failed"])

function notify(kind: "idle" | "input", directory: string, title: string) {
  try {
    const child = spawn(NOTIFY, ["opencode", kind, directory, title], { stdio: "ignore", detached: true })
    child.on("error", () => {})
    child.unref()
  } catch {
    // never let a notification break a session
  }
}

export default {
  id: "devdeck-notify",
  setup(ctx: any) {
    const controller = new AbortController()
    const types = ["session.execution.succeeded", "session.execution.failed", "permission.asked", "form.created"]
    void (async () => {
      for await (const event of ctx.event.subscribe({ types, signal: controller.signal })) {
        let info: any = {}
        try {
          const got = await ctx.session.get({ sessionID: event.data?.sessionID })
          info = got?.data ?? got ?? {}
        } catch {}
        if (info.parentID || info.parent_id) continue  // subagents finish too; only the session you talk to counts
        const directory = info.location?.directory || event.location?.directory || homedir()
        notify(DONE.has(event.type) ? "idle" : "input", directory, String(info.title || ""))
      }
    })().catch(() => {})
    return () => controller.abort()
  },
}
