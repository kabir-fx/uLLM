import { useState } from "react";
import type { Mode } from "../config";
import type { FleetStore } from "../fleet";
import { Feed } from "./Feed";
import { Replicas, Routing } from "./Fleet";
import { Header } from "./Header";
import { KvGrid } from "./KvGrid";
import { Launcher } from "./Launcher";
import { BatchStrip, StepChart } from "./Panels";
import { Playground } from "./Playground";
import { ReplayPanel } from "./ReplayPanel";
import { RequestsTable } from "./RequestsTable";
import { Ticker } from "./Ticker";
import { useStore } from "./useStore";

/** Live mode has the launcher and the playground; replay mode has the replay panel (decision 0026). */
export function App({ store: fleet, mode = null }: { store: FleetStore; mode?: Mode | null }) {
  useStore(fleet);
  const store = fleet.engine();
  const [selected, setSelected] = useState<string | null>(null);
  return (
    <div className={["shell", mode && "with-side", fleet.routed && "routed"].filter(Boolean).join(" ")}>
      <Header store={store} mode={mode} />
      <Ticker store={store} />
      {fleet.routed && <Replicas fleet={fleet} />}
      {fleet.routed && <Routing fleet={fleet} />}
      <StepChart store={store} />
      <BatchStrip store={store} />
      <KvGrid store={store} selected={selected} onSelect={setSelected} />
      <Feed store={store} />
      <RequestsTable store={store} selected={selected} onSelect={setSelected} />
      {mode && (
        <aside className="side">
          {mode.kind === "live" ? (
            <>
              <Launcher control={mode.controls.control} />
              <Playground api={mode.controls.api} />
            </>
          ) : (
            <ReplayPanel source={mode.source} run={mode.run} />
          )}
        </aside>
      )}
    </div>
  );
}
