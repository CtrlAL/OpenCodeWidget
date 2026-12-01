import assert from "node:assert/strict"
import { test } from "node:test"

import { normalizeOpenSessionIDs, snapshotOpenSessionIDs } from "../src/open-sessions.ts"

test("tabs-enabled snapshots preserve tab order, remove empty duplicates, and include the current route", () => {
  const tabs = {
    enabled: () => true,
    list: () => [
      { sessionID: "ses_first" },
      { sessionID: "" },
      { sessionID: "ses_first" },
      { sessionID: "ses_second" },
    ],
  }

  assert.deepEqual(snapshotOpenSessionIDs(tabs, "ses_current"), [
    "ses_first",
    "ses_second",
    "ses_current",
  ])
})

test("tabs-disabled snapshots contain only the current route", () => {
  const tabs = {
    enabled: () => false,
    list: (): readonly { sessionID: string }[] => {
      throw new Error("disabled tabs must not be listed")
    },
  }

  assert.deepEqual(snapshotOpenSessionIDs(tabs, "ses_current"), ["ses_current"])
})

test("a snapshot without a current session route is empty even when tabs have entries", () => {
  const tabs = {
    enabled: () => true,
    list: () => [{ sessionID: "ses_other" }],
  }

  assert.deepEqual(snapshotOpenSessionIDs(tabs, undefined), [])
})

test("every snapshot reads the current tab list so a closed tab disappears immediately", () => {
  let openTabs = [{ sessionID: "ses_first" }, { sessionID: "ses_closed" }]
  const tabs = {
    enabled: () => true,
    list: () => openTabs,
  }

  assert.deepEqual(snapshotOpenSessionIDs(tabs, "ses_first"), ["ses_first", "ses_closed"])
  openTabs = [{ sessionID: "ses_first" }]
  assert.deepEqual(snapshotOpenSessionIDs(tabs, "ses_first"), ["ses_first"])
})

test("normalization is a pure stable-order operation", () => {
  const input = ["ses_first", "", "ses_first", "ses_second"]

  assert.deepEqual(normalizeOpenSessionIDs(input, "ses_second"), ["ses_first", "ses_second"])
  assert.deepEqual(input, ["ses_first", "", "ses_first", "ses_second"])
})
