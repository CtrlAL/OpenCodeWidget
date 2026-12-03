export interface SessionTabs {
  enabled(): boolean
  list(): readonly { readonly sessionID: string }[]
}

export function normalizeOpenSessionIDs(
  tabSessionIDs: readonly string[],
  currentSessionID: string | undefined,
): readonly string[] {
  if (currentSessionID === undefined || currentSessionID.length === 0) return []
  const sessionIDs = [...tabSessionIDs, currentSessionID]
  return [...new Set(sessionIDs.filter((sessionID) => sessionID.length > 0))]
}

export function snapshotOpenSessionIDs(
  tabs: SessionTabs,
  currentSessionID: string | undefined,
): readonly string[] {
  const tabSessionIDs = tabs.enabled()
    ? tabs.list().map((tab) => tab.sessionID)
    : []
  return normalizeOpenSessionIDs(tabSessionIDs, currentSessionID)
}
