/**
 * In-memory registry of live TUI instances.
 *
 * Privacy boundary: entries contain routing metadata only (instance id, pid,
 * directory and the session currently routed). Prompts, messages, tools and
 * any other conversation content must never be stored here.
 */

export const TTL_MS = 10_000

export interface TuiRegistration {
  readonly tuiInstanceID: string
  readonly pid: number
  readonly directory: string
  readonly currentSessionID?: string
}

export interface Clock {
  now(): number
}

interface Entry {
  readonly tuiInstanceID: string
  readonly pid: number
  readonly directory: string
  currentSessionID?: string
  lastSeenAt: number
}

function copy(entry: Entry): TuiRegistration {
  const registration: {
    tuiInstanceID: string
    pid: number
    directory: string
    currentSessionID?: string
  } = {
    tuiInstanceID: entry.tuiInstanceID,
    pid: entry.pid,
    directory: entry.directory,
  }
  if (entry.currentSessionID !== undefined) registration.currentSessionID = entry.currentSessionID
  return registration
}

export class TuiRegistry {
  private readonly clock: Clock
  private readonly ttlMs: number
  private readonly entries: Map<string, Entry>

  constructor(clock: Clock, ttlMs: number = TTL_MS) {
    this.clock = clock
    this.ttlMs = ttlMs
    this.entries = new Map()
  }

  get ttl(): number {
    return this.ttlMs
  }

  register(registration: TuiRegistration): TuiRegistration {
    const entry: Entry = {
      tuiInstanceID: registration.tuiInstanceID,
      pid: registration.pid,
      directory: registration.directory,
      currentSessionID: registration.currentSessionID,
      lastSeenAt: this.clock.now(),
    }
    this.entries.set(entry.tuiInstanceID, entry)
    return copy(entry)
  }

  heartbeat(tuiInstanceID: string, currentSessionID?: string): TuiRegistration {
    const entry = this.entries.get(tuiInstanceID)
    if (!entry) throw new Error(`unknown TUI: ${tuiInstanceID}`)

    entry.lastSeenAt = this.clock.now()
    if (currentSessionID !== undefined) {
      if (currentSessionID === "") delete entry.currentSessionID
      else entry.currentSessionID = currentSessionID
    }
    return copy(entry)
  }

  get(tuiInstanceID: string): TuiRegistration | undefined {
    this.prune()
    const entry = this.entries.get(tuiInstanceID)
    return entry ? copy(entry) : undefined
  }

  list(): TuiRegistration[] {
    this.prune()
    return [...this.entries.values()]
      .map(copy)
      .sort((left, right) => left.tuiInstanceID.localeCompare(right.tuiInstanceID))
  }

  expiresAt(tuiInstanceID: string): number | undefined {
    this.prune()
    const entry = this.entries.get(tuiInstanceID)
    return entry ? entry.lastSeenAt + this.ttlMs : undefined
  }

  prune(): void {
    const now = this.clock.now()
    for (const [id, entry] of this.entries) {
      if (now - entry.lastSeenAt >= this.ttlMs) this.entries.delete(id)
    }
  }
}
