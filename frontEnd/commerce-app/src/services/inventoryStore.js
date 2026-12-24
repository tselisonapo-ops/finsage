/**
 * inventoryStore.js — inventory write-signal for live data.
 *
 * Previously a writable in-memory demo store mirroring the FinSage
 * inventory tables. In this build every inventory read/write goes to the
 * Commerce blueprint (inventory_items / inventory_tx / inventory_layers
 * on the backend), so all that remains is the version counter the pages
 * use to refresh joined views after a write.
 */

import { useEffect, useState } from "react";

let _version = 0;
const _listeners = new Set();

/** Bump after any inventory write — overview, items, movements reload. */
export function bumpInventoryVersion() {
  _version += 1;
  for (const fn of _listeners) fn();
}

/** React hook — returns the current version (re-renders on bump). */
export function useInventoryVersion() {
  const [version, setVersion] = useState(_version);
  useEffect(() => {
    const fn = () => setVersion(_version);
    _listeners.add(fn);
    return () => _listeners.delete(fn);
  }, []);
  return version;
}
