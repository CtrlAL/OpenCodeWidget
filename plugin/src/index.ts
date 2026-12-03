import { Plugin } from "@opencode/plugin"

import { TuiRegistry } from "./registry.ts"
import { AURORA_RPC, NavigationError, createNavigationService } from "./rpc.ts"
import type { SelectEvent } from "./rpc.ts"

/**
 * Server half of the Aurora navigation plugin.
 *
 * It keeps only live routing metadata (TUI id, pid, directory, current and
 * open session ids) and brokers a targeted selection event. It never reads or
 * stores prompts, messages, tool input/output or any other conversation
 * content.
 */
export default Plugin.define({
  id: "aurora-navigation",
  async setup(ctx) {
    const registry = new TuiRegistry({ now: () => Date.now() })
    let emitSelect: ((event: SelectEvent) => Promise<void>) | undefined

    const service = createNavigationService({
      registry,
      emitSelect: async (event) => {
        if (!emitSelect) throw new Error("select event emitter is not ready")
        await emitSelect(event)
      },
      // Validate against the requested session's own location, not the
      // service plugin instance's location: one service hosts many projects.
      sessionDirectory: async (sessionID) => {
        try {
          const session = await ctx.session.get({ sessionID })
          return session?.location?.directory ?? undefined
        } catch {
          return undefined
        }
      },
    })

    const registration = await ctx.rpc.register(AURORA_RPC, {
      registerTui: async (input) => service.registerTui(input),
      heartbeat: async (input) => service.heartbeat(input),
      listTuis: async () => service.listTuis(),
      selectSession: async (input, context) => {
        try {
          return await service.selectSession(input)
        } catch (error) {
          if (error instanceof NavigationError) {
            return context.error(error.type, error.message, {})
          }
          throw error
        }
      },
      ackSelection: async (input) => service.ackSelection(input),
    })

    emitSelect = async (event) => {
      await registration.events.emit("select", event)
    }

    return async () => {
      emitSelect = undefined
      await registration.dispose()
    }
  },
})
