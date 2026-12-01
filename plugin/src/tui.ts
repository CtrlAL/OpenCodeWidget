import { Plugin } from "@opencode/plugin/tui"

import { snapshotOpenSessionIDs } from "./open-sessions.ts"
import { AURORA_RPC, selectionMatchesRoute, shouldHandleSelect } from "./rpc.ts"
import type { SelectEvent } from "./rpc.ts"

const STORAGE_KEY = "aurora-navigation.tui"
const HEARTBEAT_MS = 3_000
const ROUTE_VERIFY_ATTEMPTS = 20
const ROUTE_VERIFY_INTERVAL_MS = 25

function createTuiInstanceID(): string {
  const randomUUID = globalThis.crypto?.randomUUID
  const suffix =
    typeof randomUUID === "function"
      ? randomUUID.call(globalThis.crypto)
      : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`
  return `tui_${suffix}`
}

function locationDirectory(context: {
  readonly location?: { readonly directory: string }
  readonly data: { readonly location: { default(): { readonly directory: string } } }
}): string {
  return context.location?.directory ?? context.data.location.default().directory
}

function currentSessionID(context: {
  readonly ui: { readonly router: { current(): { readonly type: string; readonly sessionID?: string } } }
}): string | undefined {
  const route = context.ui.router.current()
  return route.type === "session" ? route.sessionID : undefined
}

async function waitForSessionRoute(
  context: {
    readonly ui: { readonly router: { current(): { readonly type: string; readonly sessionID?: string } } }
  },
  sessionID: string,
): Promise<boolean> {
  for (let attempt = 0; attempt < ROUTE_VERIFY_ATTEMPTS; attempt++) {
    if (selectionMatchesRoute(context.ui.router.current(), sessionID)) return true
    await new Promise((resolve) => setTimeout(resolve, ROUTE_VERIFY_INTERVAL_MS))
  }
  return false
}

/**
 * TUI half of the Aurora navigation plugin.
 *
 * It registers this TUI's routing metadata, listens for the targeted select
 * event, routes to the exact session, verifies the route and acknowledges the
 * result. It never sends conversation content.
 */
export default Plugin.define({
  id: "aurora-navigation.tui",
  async setup(context) {
    // Durable storage is synchronized across every running TUI instance, so a
    // fixed key would give each terminal the same identity. Memory storage is
    // per TUI process, survives plugin hot reloads, and is exactly the scope
    // this instance id needs.
    const [stored] = context.storage.memory(STORAGE_KEY, {
      initial: { tuiInstanceID: createTuiInstanceID() },
    })
    const tuiInstanceID = stored.tuiInstanceID || createTuiInstanceID()
    const directory = locationDirectory(context)
    const identity = { tuiInstanceID, directory }
    const rpc = context.client.rpc(AURORA_RPC)

    const register = async () => {
      const sessionID = currentSessionID(context)
      await rpc.registerTui({
        tuiInstanceID,
        pid: process.pid,
        directory,
        ...(sessionID === undefined ? {} : { currentSessionID: sessionID }),
        openSessionIDs: snapshotOpenSessionIDs(context.ui.tabs, sessionID),
      })
    }

    // Subscribe before registering so a selection cannot race the subscription.
    const unsubscribe = rpc.events.on("select", async (event) => {
      const selection = event.data as SelectEvent
      if (!shouldHandleSelect(selection, identity)) return

      let ok = false
      try {
        context.ui.router.navigate({ type: "session", sessionID: selection.sessionID })
        ok = await waitForSessionRoute(context, selection.sessionID)
      } catch {
        ok = false
      }

      try {
        await rpc.ackSelection({
          targetTuiID: tuiInstanceID,
          sessionID: selection.sessionID,
          requestID: selection.requestID,
          ok,
        })
      } catch {
        // The server may have timed out or restarted. The next heartbeat
        // re-registers this TUI.
      }
    })

    try {
      await register()
    } catch {
      // The server half may still be starting. The heartbeat retries.
    }

    const heartbeat = setInterval(() => {
      const sessionID = currentSessionID(context)
      rpc
        .heartbeat({
          tuiInstanceID,
          currentSessionID: sessionID ?? "",
          openSessionIDs: snapshotOpenSessionIDs(context.ui.tabs, sessionID),
        })
        .catch(async () => {
          try {
            await register()
          } catch {
            // Server is unreachable; retry on the next heartbeat.
          }
        })
    }, HEARTBEAT_MS)

    return () => {
      clearInterval(heartbeat)
      unsubscribe()
    }
  },
})
