/**
 * Portable Aurora navigation RPC contract and its server-side service.
 *
 * The contract carries routing metadata only: TUI instance ids, pids,
 * directories, session ids and request ids. It never carries prompts,
 * messages, tool input/output or any other conversation content.
 */

import type { TuiRegistration, TuiRegistry } from "./registry.ts"

export const RPC_ID = "aurora-navigation"
export const SELECT_EVENT = "select"

type JsonSchema = Record<string, unknown>

const stringValue: JsonSchema = { type: "string", minLength: 1 }
const sessionIDList: JsonSchema = { type: "array", items: stringValue }
const positiveInteger: JsonSchema = { type: "integer", minimum: 1 }
const booleanValue: JsonSchema = { type: "boolean" }

function objectSchema(properties: Record<string, JsonSchema>, required: string[] = []): JsonSchema {
  const schema: JsonSchema = {
    type: "object",
    additionalProperties: false,
    properties,
  }
  if (required.length > 0) schema.required = required
  return schema
}

const registrationSchema = objectSchema(
  {
    tuiInstanceID: stringValue,
    pid: positiveInteger,
    directory: stringValue,
    currentSessionID: stringValue,
    openSessionIDs: sessionIDList,
  },
  ["tuiInstanceID", "pid", "directory", "openSessionIDs"],
)

const registerOutputSchema = objectSchema(
  {
    tuiInstanceID: stringValue,
    expiresAt: { type: "integer", minimum: 0 },
  },
  ["tuiInstanceID", "expiresAt"],
)

const heartbeatInputSchema = objectSchema(
  {
    tuiInstanceID: stringValue,
    // An empty string clears the current session when the TUI is on home.
    currentSessionID: { type: "string" },
    openSessionIDs: sessionIDList,
  },
  ["tuiInstanceID", "openSessionIDs"],
)

const emptyInputSchema = objectSchema({})

const listOutputSchema = objectSchema(
  {
    tuis: {
      type: "array",
      items: registrationSchema,
    },
  },
  ["tuis"],
)

const selectInputSchema = objectSchema(
  {
    targetTuiID: stringValue,
    sessionID: stringValue,
    requestID: stringValue,
  },
  ["targetTuiID", "sessionID", "requestID"],
)

const selectOutputSchema = objectSchema(
  {
    requestID: stringValue,
    tuiInstanceID: stringValue,
    sessionID: stringValue,
    acknowledged: booleanValue,
  },
  ["requestID", "tuiInstanceID", "sessionID", "acknowledged"],
)

const ackInputSchema = objectSchema(
  {
    targetTuiID: stringValue,
    sessionID: stringValue,
    requestID: stringValue,
    ok: booleanValue,
  },
  ["targetTuiID", "sessionID", "requestID", "ok"],
)

const ackOutputSchema = objectSchema({ accepted: booleanValue }, ["accepted"])

const selectEventSchema = objectSchema(
  {
    targetTuiID: stringValue,
    sessionID: stringValue,
    requestID: stringValue,
    directory: stringValue,
  },
  ["targetTuiID", "sessionID", "requestID", "directory"],
)

const emptyErrorSchema = objectSchema({})

const errors = {
  target_not_found: emptyErrorSchema,
  location_mismatch: emptyErrorSchema,
  session_not_found: emptyErrorSchema,
  unknown_tui: emptyErrorSchema,
  duplicate_request: emptyErrorSchema,
  dispatch_failed: emptyErrorSchema,
  timeout: emptyErrorSchema,
  selection_rejected: emptyErrorSchema,
}

function defineRpc<const Definition>(definition: Definition): Definition {
  const methods = (definition as { methods: Record<string, { errors?: Record<string, unknown> }> }).methods
  const reserved = Object.values(methods)
    .flatMap((method) => Object.keys(method.errors ?? {}))
    .find((name) => name.startsWith("rpc."))
  if (reserved) throw new Error(`RPC error names starting with "rpc." are reserved: ${reserved}`)
  return definition
}

export const AURORA_RPC = defineRpc({
  id: RPC_ID,
  methods: {
    registerTui: {
      input: registrationSchema,
      output: registerOutputSchema,
      errors,
    },
    heartbeat: {
      input: heartbeatInputSchema,
      output: registerOutputSchema,
      errors,
    },
    listTuis: {
      input: emptyInputSchema,
      output: listOutputSchema,
    },
    selectSession: {
      input: selectInputSchema,
      output: selectOutputSchema,
      errors,
    },
    ackSelection: {
      input: ackInputSchema,
      output: ackOutputSchema,
    },
  },
  events: {
    [SELECT_EVENT]: {
      schema: selectEventSchema,
    },
  },
})

export type NavigationErrorType =
  | "target_not_found"
  | "location_mismatch"
  | "session_not_found"
  | "unknown_tui"
  | "duplicate_request"
  | "dispatch_failed"
  | "timeout"
  | "selection_rejected"

export class NavigationError extends Error {
  readonly type: NavigationErrorType

  constructor(type: NavigationErrorType, message: string) {
    super(message)
    this.name = "NavigationError"
    this.type = type
  }
}

export interface RegisterTuiInput {
  readonly tuiInstanceID: string
  readonly pid: number
  readonly directory: string
  readonly currentSessionID?: string
  readonly openSessionIDs: readonly string[]
}

export interface HeartbeatInput {
  readonly tuiInstanceID: string
  readonly currentSessionID?: string
  readonly openSessionIDs: readonly string[]
}

export interface SelectSessionInput {
  readonly targetTuiID: string
  readonly sessionID: string
  readonly requestID: string
}

export interface SelectEvent {
  readonly targetTuiID: string
  readonly sessionID: string
  readonly requestID: string
  /** Registered target TUI directory; routing metadata, never conversation data. */
  readonly directory: string
}

export interface AckSelectionInput {
  readonly targetTuiID: string
  readonly sessionID: string
  readonly requestID: string
  readonly ok: boolean
}

export interface SelectSessionOutput {
  readonly requestID: string
  readonly tuiInstanceID: string
  readonly sessionID: string
  readonly acknowledged: true
}

export interface Scheduler {
  setTimeout(callback: () => void, ms: number): unknown
  clearTimeout(handle: unknown): void
}

export interface NavigationServiceOptions {
  readonly registry: TuiRegistry
  readonly sessionDirectory?: (
    sessionID: string,
  ) => string | undefined | null | Promise<string | undefined | null>
  readonly emitSelect: (event: SelectEvent) => Promise<void> | void
  readonly timeoutMs?: number
  readonly scheduler?: Scheduler
}

const defaultScheduler: Scheduler = {
  setTimeout(callback, ms) {
    return setTimeout(callback, ms)
  },
  clearTimeout(handle) {
    clearTimeout(handle as ReturnType<typeof setTimeout>)
  },
}

interface PendingSelection {
  readonly targetTuiID: string
  readonly sessionID: string
  readonly requestID: string
  readonly timer: unknown
  readonly resolve: (value: SelectSessionOutput) => void
  readonly reject: (error: NavigationError) => void
}

export function sameDirectory(left: string, right: string, platform: string = process.platform): boolean {
  const normalize = (value: string) => {
    const slashed = value.replace(/\\/g, "/").replace(/\/+$/, "")
    return slashed === "" ? "/" : slashed
  }
  const a = normalize(left)
  const b = normalize(right)
  return platform === "win32" ? a.toLowerCase() === b.toLowerCase() : a === b
}

export function shouldHandleSelect(
  event: SelectEvent,
  identity: { readonly tuiInstanceID: string; readonly directory: string },
): boolean {
  if (event.targetTuiID !== identity.tuiInstanceID) return false
  if (!event.directory) return false
  return sameDirectory(event.directory, identity.directory)
}

export function selectionMatchesRoute(
  route: { readonly type: string; readonly sessionID?: string } | undefined,
  sessionID: string,
): boolean {
  return route?.type === "session" && route.sessionID === sessionID
}

export interface NavigationService {
  registerTui(input: RegisterTuiInput): { tuiInstanceID: string; expiresAt: number }
  heartbeat(input: HeartbeatInput): { tuiInstanceID: string; expiresAt: number }
  listTuis(): { tuis: TuiRegistration[] }
  selectSession(input: SelectSessionInput): Promise<SelectSessionOutput>
  ackSelection(input: AckSelectionInput): { accepted: boolean }
}

export function createNavigationService(options: NavigationServiceOptions): NavigationService {
  const registry = options.registry
  const timeoutMs = options.timeoutMs ?? 5_000
  const scheduler = options.scheduler ?? defaultScheduler
  const pending = new Map<string, PendingSelection>()

  const expiresFor = (tuiInstanceID: string) => {
    const expiresAt = registry.expiresAt(tuiInstanceID)
    if (expiresAt === undefined) throw new Error(`TUI expired before registration completed: ${tuiInstanceID}`)
    return expiresAt
  }

  return {
    registerTui(input) {
      const registered = registry.register(input)
      return { tuiInstanceID: registered.tuiInstanceID, expiresAt: expiresFor(registered.tuiInstanceID) }
    },

    heartbeat(input) {
      let registered: TuiRegistration
      try {
        registered = registry.heartbeat(
          input.tuiInstanceID,
          input.currentSessionID,
          input.openSessionIDs,
        )
      } catch {
        throw new NavigationError("unknown_tui", `TUI ${input.tuiInstanceID} is not registered or has expired`)
      }
      return { tuiInstanceID: registered.tuiInstanceID, expiresAt: expiresFor(registered.tuiInstanceID) }
    },

    listTuis() {
      return { tuis: registry.list() }
    },

    async selectSession(input) {
      const target = registry.get(input.targetTuiID)
      if (!target) {
        throw new NavigationError("target_not_found", `TUI ${input.targetTuiID} is not registered or has expired`)
      }
      if (options.sessionDirectory) {
        let sessionDirectory: string | undefined | null
        try {
          sessionDirectory = await options.sessionDirectory(input.sessionID)
        } catch {
          sessionDirectory = undefined
        }
        if (!sessionDirectory) {
          throw new NavigationError(
            "session_not_found",
            `Session ${input.sessionID} is not available`,
          )
        }
        if (!sameDirectory(target.directory, sessionDirectory)) {
          throw new NavigationError(
            "location_mismatch",
            `Session ${input.sessionID} belongs to another location than TUI ${input.targetTuiID}`,
          )
        }
      }
      if (pending.has(input.requestID)) {
        throw new NavigationError("duplicate_request", `Request ${input.requestID} is already pending`)
      }

      let resolveSelection: (value: SelectSessionOutput) => void = () => {}
      let rejectSelection: (error: NavigationError) => void = () => {}
      const selection = new Promise<SelectSessionOutput>((resolve, reject) => {
        resolveSelection = resolve
        rejectSelection = reject
      })

      const timer = scheduler.setTimeout(() => {
        pending.delete(input.requestID)
        rejectSelection(new NavigationError("timeout", `TUI ${input.targetTuiID} did not acknowledge the selection`))
      }, timeoutMs)

      const pendingSelection: PendingSelection = {
        targetTuiID: input.targetTuiID,
        sessionID: input.sessionID,
        requestID: input.requestID,
        timer,
        resolve: resolveSelection,
        reject: rejectSelection,
      }
      pending.set(input.requestID, pendingSelection)

      const failDispatch = () => {
        if (pending.get(input.requestID) !== pendingSelection) return
        pending.delete(input.requestID)
        scheduler.clearTimeout(timer)
        rejectSelection(new NavigationError("dispatch_failed", `Could not deliver selection request ${input.requestID}`))
      }

      try {
        const emission = options.emitSelect({
          targetTuiID: input.targetTuiID,
          sessionID: input.sessionID,
          requestID: input.requestID,
          directory: target.directory,
        })
        if (emission && typeof (emission as Promise<void>).then === "function") {
          ;(emission as Promise<void>).catch(failDispatch)
        }
      } catch {
        failDispatch()
      }

      return await selection
    },

    ackSelection(input) {
      const selection = pending.get(input.requestID)
      if (!selection) return { accepted: false }
      if (selection.targetTuiID !== input.targetTuiID || selection.sessionID !== input.sessionID) {
        return { accepted: false }
      }

      pending.delete(input.requestID)
      scheduler.clearTimeout(selection.timer)

      if (input.ok) {
        selection.resolve({
          requestID: input.requestID,
          tuiInstanceID: input.targetTuiID,
          sessionID: input.sessionID,
          acknowledged: true,
        })
      } else {
        selection.reject(
          new NavigationError("selection_rejected", `TUI ${input.targetTuiID} could not route to ${input.sessionID}`),
        )
      }

      return { accepted: true }
    },
  }
}
