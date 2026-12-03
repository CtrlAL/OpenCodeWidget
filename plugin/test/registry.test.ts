import assert from "node:assert/strict"
import { test } from "node:test"

import { TTL_MS, TuiRegistry } from "../src/registry.ts"

function manualClock(start = 1_000) {
  let now = start
  return {
    now: () => now,
    advance(ms: number) {
      now += ms
    },
  }
}

const base = {
  tuiInstanceID: "tui_alpha",
  pid: 4242,
  directory: "C:\\work\\aurora",
  openSessionIDs: [] as string[],
}

test("registers a TUI and exposes only routing metadata", () => {
  const registry = new TuiRegistry(manualClock())

  const registered = registry.register(base)

  assert.deepEqual(registered, base)
  assert.deepEqual(registry.list(), [base])
  assert.deepEqual(registry.get("tui_alpha"), base)
  assert.equal(TTL_MS, 10_000)
})

test("registering the same TUI id replaces it instead of duplicating", () => {
  const clock = manualClock()
  const registry = new TuiRegistry(clock)

  registry.register(base)
  clock.advance(2_000)
  registry.register({ ...base, pid: 5151, currentSessionID: "ses_root" })

  assert.equal(registry.list().length, 1)
  assert.equal(registry.get("tui_alpha")?.pid, 5151)
  assert.equal(registry.get("tui_alpha")?.currentSessionID, "ses_root")
})

test("heartbeat refreshes the TTL and updates the current and open sessions", () => {
  const clock = manualClock()
  const registry = new TuiRegistry(clock)

  registry.register(base)
  clock.advance(9_000)
  registry.heartbeat("tui_alpha", "ses_child", ["ses_child", "ses_second"])
  clock.advance(9_000)

  assert.equal(registry.list().length, 1)
  assert.equal(registry.get("tui_alpha")?.currentSessionID, "ses_child")
  assert.deepEqual(registry.get("tui_alpha")?.openSessionIDs, ["ses_child", "ses_second"])
})

test("an empty heartbeat session clears the current session", () => {
  const registry = new TuiRegistry(manualClock())

  registry.register({ ...base, currentSessionID: "ses_child" })
  registry.heartbeat("tui_alpha", "", [])

  assert.equal(registry.get("tui_alpha")?.currentSessionID, undefined)
})

test("expires a TUI after ten seconds without a heartbeat", () => {
  const clock = manualClock()
  const registry = new TuiRegistry(clock)

  registry.register(base)

  clock.advance(TTL_MS - 1)
  assert.equal(registry.list().length, 1)

  clock.advance(1)
  assert.equal(registry.list().length, 0)
  assert.equal(registry.get("tui_alpha"), undefined)
})

test("heartbeat for an unknown TUI is rejected", () => {
  const registry = new TuiRegistry(manualClock())

  assert.throws(() => registry.heartbeat("tui_missing", undefined, []), /unknown TUI/i)
})

test("registry deduplicates session ids and copies arrays on input and output", () => {
  const registry = new TuiRegistry(manualClock())
  const input = ["ses_first", "", "ses_first", "ses_second"]
  const registered = registry.register({
    ...base,
    currentSessionID: "ses_first",
    openSessionIDs: input,
  })

  ;(registered as { pid: number }).pid = 9999
  input.push("ses_injected")
  ;(registered.openSessionIDs as string[]).push("ses_mutated")
  const listed = registry.list()
  ;(listed[0].openSessionIDs as string[]).push("ses_list_mutated")

  assert.equal(registry.get("tui_alpha")?.pid, 4242)
  assert.deepEqual(registry.get("tui_alpha")?.openSessionIDs, ["ses_first", "ses_second"])
})

test("a heartbeat replaces the open-session snapshot so closed tabs are not cached", () => {
  const registry = new TuiRegistry(manualClock())
  registry.register({
    ...base,
    currentSessionID: "ses_first",
    openSessionIDs: ["ses_first", "ses_closed"],
  })

  const heartbeatInput = ["ses_first"]
  const heartbeat = registry.heartbeat("tui_alpha", "ses_first", heartbeatInput)
  heartbeatInput.push("ses_injected")
  ;(heartbeat.openSessionIDs as string[]).push("ses_mutated")

  assert.deepEqual(registry.get("tui_alpha")?.openSessionIDs, ["ses_first"])
})
