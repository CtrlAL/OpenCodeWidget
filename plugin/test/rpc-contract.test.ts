import assert from "node:assert/strict"
import { test } from "node:test"

import {
  AURORA_RPC,
  NavigationError,
  createNavigationService,
  sameDirectory,
  selectionMatchesRoute,
  shouldHandleSelect,
} from "../src/rpc.ts"
import { TuiRegistry } from "../src/registry.ts"

function fakeScheduler() {
  let nextID = 1
  const tasks = new Map<number, () => void>()
  return {
    setTimeout(callback: () => void) {
      const id = nextID++
      tasks.set(id, callback)
      return id
    },
    clearTimeout(handle: unknown) {
      tasks.delete(handle as number)
    },
    runAll() {
      for (const [id, callback] of [...tasks]) {
        tasks.delete(id)
        callback()
      }
    },
    get pending() {
      return tasks.size
    },
  }
}

function harness(
  options: {
    sessionDirectory?: string
    timeoutMs?: number
    emitSelect?: (event: { targetTuiID: string; sessionID: string; requestID: string; directory: string }) => Promise<void> | void
  } = {},
) {
  const clock = { now: () => 1_000 }
  const registry = new TuiRegistry(clock)
  const scheduler = fakeScheduler()
  const emitted: Array<{ targetTuiID: string; sessionID: string; requestID: string; directory: string }> = []
  const service = createNavigationService({
    registry,
    sessionDirectory: (sessionID: string) =>
      sessionID.startsWith("ses_")
        ? (options.sessionDirectory ?? "C:\\work\\aurora")
        : undefined,
    emitSelect:
      options.emitSelect ??
      ((event) => {
        emitted.push(event)
      }),
    timeoutMs: options.timeoutMs ?? 5_000,
    scheduler,
  })
  return { clock, registry, scheduler, emitted, service }
}

const tui = {
  tuiInstanceID: "tui_alpha",
  pid: 4242,
  directory: "C:\\work\\aurora",
  currentSessionID: "ses_root",
  openSessionIDs: ["ses_root"],
}

test("contract exposes exactly the routing methods and a targeted select event", () => {
  assert.deepEqual(Object.keys(AURORA_RPC.methods).sort(), [
    "ackSelection",
    "heartbeat",
    "listTuis",
    "registerTui",
    "selectSession",
  ])
  assert.deepEqual(Object.keys(AURORA_RPC.events), ["select"])
  assert.equal(AURORA_RPC.id, "aurora-navigation")

  const select = AURORA_RPC.events.select.schema as { properties: Record<string, unknown> }
  assert.deepEqual(Object.keys(select.properties).sort(), [
    "directory",
    "requestID",
    "sessionID",
    "targetTuiID",
  ])

  const register = AURORA_RPC.methods.registerTui.input as { properties: Record<string, unknown> }
  assert.deepEqual(Object.keys(register.properties).sort(), [
    "currentSessionID",
    "directory",
    "openSessionIDs",
    "pid",
    "tuiInstanceID",
  ])
  assert.deepEqual((register as { required: string[] }).required, [
    "tuiInstanceID",
    "pid",
    "directory",
    "openSessionIDs",
  ])

  const openSessionIDs = register.properties.openSessionIDs as Record<string, unknown>
  assert.deepEqual(openSessionIDs, {
    type: "array",
    items: { type: "string", minLength: 1 },
  })

  const heartbeat = AURORA_RPC.methods.heartbeat.input as {
    properties: Record<string, unknown>
    required: string[]
  }
  assert.deepEqual(Object.keys(heartbeat.properties).sort(), [
    "currentSessionID",
    "openSessionIDs",
    "tuiInstanceID",
  ])
  assert.deepEqual(heartbeat.required, ["tuiInstanceID", "openSessionIDs"])
  assert.deepEqual(heartbeat.properties.openSessionIDs, openSessionIDs)
})

test("every object schema forbids unknown properties and carries no content fields", () => {
  const seen: string[] = []

  function walk(node: unknown, path: string) {
    if (!node || typeof node !== "object") return
    const schema = node as Record<string, unknown>
    if (schema.type === "object") {
      assert.equal(schema.additionalProperties, false, `${path} must set additionalProperties: false`)
      const properties = schema.properties as Record<string, unknown> | undefined
      if (properties) {
        for (const [key, child] of Object.entries(properties)) {
          assert.ok(!["prompt", "tool", "content", "message"].includes(key), `${path}.${key} must not expose content`)
          walk(child, `${path}.${key}`)
        }
      }
    }
    if (schema.items) walk(schema.items, `${path}.items`)
    if (schema.schema) walk(schema.schema, `${path}.schema`)
  }

  for (const [name, method] of Object.entries(AURORA_RPC.methods)) {
    seen.push(name)
    walk(method.input, `${name}.input`)
    walk(method.output, `${name}.output`)
    for (const [error, schema] of Object.entries(method.errors ?? {})) {
      walk(schema, `${name}.errors.${error}`)
    }
  }
  for (const [name, event] of Object.entries(AURORA_RPC.events)) {
    seen.push(name)
    walk(event.schema, `events.${name}`)
  }

  assert.ok(seen.includes("registerTui"))
  assert.ok(seen.includes("select"))
})

test("unique-target event filtering ignores other TUIs and other target directories", () => {
  const event = {
    targetTuiID: "tui_alpha",
    sessionID: "ses_child",
    requestID: "req_1",
    directory: "C:\\work\\aurora",
  }
  const identity = { tuiInstanceID: "tui_alpha", directory: "C:\\work\\aurora" }

  assert.equal(shouldHandleSelect(event, identity), true)
  assert.equal(shouldHandleSelect({ ...event, targetTuiID: "tui_beta" }, identity), false)
  assert.equal(shouldHandleSelect({ ...event, directory: "C:\\work\\elsewhere" }, identity), false)
  assert.equal(shouldHandleSelect({ ...event, directory: "" }, identity), false)
})

test("Windows location comparison is separator and case tolerant", () => {
  assert.equal(sameDirectory("C:\\work\\aurora", "c:/WORK/aurora/", "win32"), true)
  assert.equal(sameDirectory("/work/aurora", "/work/aurora/", "linux"), true)
  assert.equal(sameDirectory("/work/aurora", "/work/Aurora", "linux"), false)
})

test("selectSession accepts a target whose session directory matches even when the service location differs", async () => {
  const { registry, service } = harness({ sessionDirectory: "C:\\work\\project-alpha" })

  registry.register({ ...tui, directory: "C:/WORK/PROJECT-ALPHA" })

  const selection = service.selectSession({
    targetTuiID: "tui_alpha",
    sessionID: "ses_child",
    requestID: "req_1",
  })
  await Promise.resolve()
  assert.deepEqual(
    await service.ackSelection({
      targetTuiID: "tui_alpha",
      sessionID: "ses_child",
      requestID: "req_1",
      ok: true,
    }),
    { accepted: true },
  )
  await selection
})

test("selectSession rejects a session whose directory differs from the target TUI", async () => {
  const { registry, service } = harness({ sessionDirectory: "C:\\work\\elsewhere" })

  registry.register(tui)

  await assert.rejects(
    service.selectSession({ targetTuiID: "tui_alpha", sessionID: "ses_child", requestID: "req_1" }),
    (error: unknown) => error instanceof NavigationError && error.type === "location_mismatch",
  )
})

test("selectSession rejects an unknown or expired target", async () => {
  const { service } = harness()

  await assert.rejects(
    service.selectSession({ targetTuiID: "tui_missing", sessionID: "ses_child", requestID: "req_1" }),
    (error: unknown) => error instanceof NavigationError && error.type === "target_not_found",
  )
})

test("selectSession rejects a session that is not in the target location", async () => {
  const { registry, service } = harness()

  registry.register(tui)

  await assert.rejects(
    service.selectSession({ targetTuiID: "tui_alpha", sessionID: "unknown", requestID: "req_1" }),
    (error: unknown) => error instanceof NavigationError && error.type === "session_not_found",
  )
})

test("selectSession waits for an acknowledgement before returning success", async () => {
  const { registry, service, emitted } = harness()

  registry.register(tui)

  const selection = service.selectSession({
    targetTuiID: "tui_alpha",
    sessionID: "ses_child",
    requestID: "req_1",
  })

  await Promise.resolve()

  assert.deepEqual(emitted, [{
    targetTuiID: "tui_alpha",
    sessionID: "ses_child",
    requestID: "req_1",
    directory: "C:\\work\\aurora",
  }])

  const ack = await service.ackSelection({
    targetTuiID: "tui_alpha",
    sessionID: "ses_child",
    requestID: "req_1",
    ok: true,
  })

  assert.deepEqual(ack, { accepted: true })
  assert.deepEqual(await selection, {
    requestID: "req_1",
    tuiInstanceID: "tui_alpha",
    sessionID: "ses_child",
    acknowledged: true,
  })
})

test("selectSession times out when the TUI never acknowledges", async () => {
  const { registry, service, scheduler } = harness({ timeoutMs: 5_000 })

  registry.register(tui)

  const selection = service.selectSession({
    targetTuiID: "tui_alpha",
    sessionID: "ses_child",
    requestID: "req_1",
  })

  await Promise.resolve()
  scheduler.runAll()

  await assert.rejects(
    selection,
    (error: unknown) => error instanceof NavigationError && error.type === "timeout",
  )
  assert.equal(scheduler.pending, 0)
})

test("ackSelection ignores mismatched requests and rejects a failed route change", async () => {
  const { registry, service } = harness()

  registry.register(tui)

  const selection = service.selectSession({
    targetTuiID: "tui_alpha",
    sessionID: "ses_child",
    requestID: "req_1",
  })
  await Promise.resolve()

  assert.deepEqual(
    await service.ackSelection({
      targetTuiID: "tui_beta",
      sessionID: "ses_child",
      requestID: "req_1",
      ok: true,
    }),
    { accepted: false },
  )
  assert.deepEqual(
    await service.ackSelection({
      targetTuiID: "tui_alpha",
      sessionID: "ses_other",
      requestID: "req_1",
      ok: true,
    }),
    { accepted: false },
  )

  assert.deepEqual(
    await service.ackSelection({
      targetTuiID: "tui_alpha",
      sessionID: "ses_child",
      requestID: "req_1",
      ok: false,
    }),
    { accepted: true },
  )

  await assert.rejects(
    selection,
    (error: unknown) => error instanceof NavigationError && error.type === "selection_rejected",
  )
})

test("heartbeat of an expired TUI is a typed unknown_tui error", async () => {
  const { service } = harness()

  assert.throws(
    () => service.heartbeat({ tuiInstanceID: "tui_missing" }),
    (error: unknown) => error instanceof NavigationError && error.type === "unknown_tui",
  )
})

test("registration reports the ten-second expiry and lists live TUIs", () => {
  const { registry, service } = harness()

  const registered = service.registerTui(tui)

  assert.deepEqual(registered, { tuiInstanceID: "tui_alpha", expiresAt: 11_000 })
  assert.deepEqual(service.listTuis(), { tuis: [tui] })
  assert.equal(registry.get("tui_alpha")?.currentSessionID, "ses_root")
})

test("heartbeat replaces the listed open-session snapshot", () => {
  const { service } = harness()
  service.registerTui({ ...tui, openSessionIDs: ["ses_root", "ses_closed"] })

  service.heartbeat({
    tuiInstanceID: "tui_alpha",
    currentSessionID: "ses_root",
    openSessionIDs: ["ses_root"],
  })

  assert.deepEqual(service.listTuis().tuis[0].openSessionIDs, ["ses_root"])
})

test("selectSession fails fast when the select event cannot be delivered", async () => {
  const { registry, service } = harness({
    emitSelect: () => {
      throw new Error("event bus unavailable")
    },
  })
  registry.register(tui)

  await assert.rejects(
    service.selectSession({ targetTuiID: "tui_alpha", sessionID: "ses_child", requestID: "req_1" }),
    (error: unknown) => error instanceof NavigationError && error.type === "dispatch_failed",
  )
})

test("selectSession still times out when event delivery never settles", async () => {
  const { registry, service, scheduler } = harness({
    emitSelect: () => new Promise<void>(() => {}),
  })
  registry.register(tui)

  const selection = service.selectSession({
    targetTuiID: "tui_alpha",
    sessionID: "ses_child",
    requestID: "req_1",
  })
  await Promise.resolve()
  scheduler.runAll()

  await assert.rejects(
    selection,
    (error: unknown) => error instanceof NavigationError && error.type === "timeout",
  )
})

test("route verification only accepts the exact session route", () => {
  assert.equal(selectionMatchesRoute({ type: "session", sessionID: "ses_child" }, "ses_child"), true)
  assert.equal(selectionMatchesRoute({ type: "session", sessionID: "ses_other" }, "ses_child"), false)
  assert.equal(selectionMatchesRoute({ type: "home" }, "ses_child"), false)
  assert.equal(selectionMatchesRoute(undefined, "ses_child"), false)
})
