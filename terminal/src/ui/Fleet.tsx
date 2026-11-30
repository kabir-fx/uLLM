import type { FeedItem, FleetStore } from "../fleet";
import { poolCounts } from "../kv";
import { int, NONE, percent } from "./format";

/** T6: each replica as the router sees it, with its engine's newest step and KV use. A click selects it. */
export function Replicas({ fleet }: { fleet: FleetStore }) {
  return (
    <section className="panel replicas" aria-label="replicas">
      <h2>
        replicas <span className="dim">click one to show its engine</span>
      </h2>
      <div className="scroll">
        <table>
          <thead>
            <tr>
              <th>replica</th>
              <th>health</th>
              <th>breaker</th>
              <th className="num" title="requests the router has open on it">in flight</th>
              <th className="num" title="running / waiting in its newest step">engine</th>
              <th className="num">KV used</th>
            </tr>
          </thead>
          <tbody>
            {[...fleet.replicas.values()].map((r) => {
              const engine = fleet.engines.get(r.replica);
              const step = engine?.lastStep;
              const kv = engine?.kv ? poolCounts(engine.kv) : null;
              const used = kv && engine!.kv!.states.length > 0 ? (kv.owned + kv.shared) / engine!.kv!.states.length : null;
              const selected = r.replica === fleet.selected;
              return (
                <tr
                  key={r.replica}
                  data-replica={r.replica}
                  aria-selected={selected}
                  data-selected={selected || undefined}
                  onClick={() => fleet.select(r.replica)}
                >
                  <td>
                    <button type="button" className="link">
                      {r.replica}
                    </button>
                  </td>
                  <td>
                    <span className={`pill pill-${r.healthy ? "up" : "down"}`}>{r.healthy ? "up" : "down"}</span>
                  </td>
                  <td>
                    <span className={`breaker breaker-${r.breaker}`}>{r.breaker.replace("_", "-")}</span>
                  </td>
                  <td className="num">{int(r.inFlight)}</td>
                  <td className="num">{step ? `${int(step.running)} / ${int(step.waiting)}` : NONE}</td>
                  <td className="num">{percent(used)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}

/** T6: routing decisions and changes of health or breaker, newest first, on the router's clock. */
export function Routing({ fleet }: { fleet: FleetStore }) {
  const { routerMissedFrames: missed, routerDropped: dropped } = fleet;
  return (
    <section className="panel routing" aria-label="routing">
      <h2>
        routing <span className="dim">newest first</span>
        {missed > 0 && <span className="warn">{missed} frames missed</span>}
        {dropped > 0 && <span className="warn">{dropped} decisions dropped</span>}
      </h2>
      <div className="scroll">
        <table>
          <tbody>
            {[...fleet.feed.newestFirst()].map((item, i) => (
              <tr key={i} data-kind={item.kind}>
                <td className="num dim">{(item.t / 1000).toFixed(1)} s</td>
                <FeedCells item={item} />
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

const RULES = { prefix: "prefix", least_load: "least load", round_robin: "round robin" } as const;

function FeedCells({ item }: { item: FeedItem }) {
  switch (item.kind) {
    case "decision":
      return (
        <>
          <td>{item.rid}</td>
          <td>{item.replica}</td>
          <td>
            {RULES[item.rule]}
            {item.rule === "prefix" && ` · ${int(item.matched)} messages`}
            {item.retry && <span className="warn"> retry</span>}
          </td>
        </>
      );
    case "health":
      return (
        <>
          <td>health</td>
          <td>{item.replica}</td>
          <td>{item.healthy ? "up" : "down"}</td>
        </>
      );
    case "breaker":
      return (
        <>
          <td>breaker</td>
          <td>{item.replica}</td>
          <td>
            {item.from.replace("_", "-")} → {item.to.replace("_", "-")}
          </td>
        </>
      );
  }
}
