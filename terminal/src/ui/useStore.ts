import { useSyncExternalStore } from "react";

/** Re-renders when the store has changed, at most once per store flush. */
export function useStore(store: { subscribe: (listener: () => void) => () => void; getVersion: () => number }): void {
  useSyncExternalStore(store.subscribe, store.getVersion, store.getVersion);
}
