import { describe, expect, it } from "vitest";
import { FleetStore, ROUTER } from "./fleet";
import * as ev from "./testing/events";

const A = "127.0.0.1:8001";
const B = "127.0.0.1:8002";

function fleet(): FleetStore {
  return new FleetStore(() => {});
}

describe("FleetStore", () => {
  it("keeps one engine store per replica, apart even when their rids collide", () => {
    const f = fleet();
    f.ingest(ev.tagged(A, 0, [ev.hello(), ev.arrived(1, "r1-0")]));
    f.ingest(ev.tagged(B, 0, [ev.hello(), ev.arrived(2, "r1-0"), ev.arrived(3, "r1-1")]));
    expect([...f.engines.keys()]).toEqual([A, B]);
    expect([...f.engines.get(A)!.rows()].length).toBe(1);
    expect([...f.engines.get(B)!.rows()].length).toBe(2);
  });

  it("shows the first replica with a hello until another is selected", () => {
    const f = fleet();
    expect(f.engine().hello).toBeNull();
    f.ingest(ev.tagged(B, 0, [ev.arrived(1, "x")]));
    f.ingest(ev.tagged(A, 0, [ev.hello()]));
    expect(f.selected).toBe(A);
    f.select(B);
    expect(f.engine()).toBe(f.engines.get(B));
  });

  it("highlights a picked request only on the replica it was picked on", () => {
    const f = fleet();
    f.ingest(ev.tagged(A, 0, [ev.hello(), ev.arrived(1, "r1-0")]));
    f.ingest(ev.tagged(B, 0, [ev.hello(), ev.arrived(1, "r1-0")]));
    f.pick("r1-0");
    expect(f.picked()).toBe("r1-0");
    f.select(B);
    expect(f.picked()).toBeNull();
    f.select(A);
    expect(f.picked()).toBe("r1-0");
    f.pick(null);
    expect(f.picked()).toBeNull();
  });

  it("resets only the replica that says hello again", () => {
    const f = fleet();
    f.ingest(ev.tagged(A, 0, [ev.hello(), ev.arrived(1, "r1-0")]));
    f.ingest(ev.tagged(B, 0, [ev.hello(), ev.arrived(1, "r1-0")]));
    f.ingest(ev.tagged(B, 1, [ev.hello()]));
    expect([...f.engines.get(A)!.rows()].length).toBe(1);
    expect([...f.engines.get(B)!.rows()].length).toBe(0);
  });

  it("is a single engine when no router frame arrives", () => {
    const f = fleet();
    ev.frames([[ev.hello()], [ev.arrived(1, "r1-0")]]).forEach((frame) => f.ingest(frame));
    expect(f.routed).toBe(false);
    expect(f.selected).toBe("r1");
    expect([...f.engine().rows()].length).toBe(1);
  });

  it("keeps the router's view of each replica and never makes an engine store for it", () => {
    const f = fleet();
    f.ingest(ev.tagged(ROUTER, 0, [ev.replicaState(1, A, { healthy: false }), ev.replicaState(1, B, { in_flight: 3 })]));
    expect(f.routed).toBe(true);
    expect(f.engines.size).toBe(0);
    expect(f.replicas.get(A)).toMatchObject({ healthy: false, inFlight: 0, breaker: "closed" });
    expect(f.replicas.get(B)).toMatchObject({ healthy: true, inFlight: 3 });
  });

  it("feeds decisions and each change of health or breaker, not a first sighting or a repeat", () => {
    const f = fleet();
    f.ingest(ev.tagged(ROUTER, 0, [ev.replicaState(1, A), ev.replicaState(1, B)]));
    f.ingest(
      ev.tagged(ROUTER, 1, [
        ev.decision(2, "q0", A, { kind: "prefix", matched_messages: 2, retry: true }),
        ev.replicaState(3, A, { healthy: false }),
        ev.replicaState(3, B, { breaker: "open", in_flight: 5 }),
      ]),
    );
    f.ingest(ev.tagged(ROUTER, 2, [ev.replicaState(4, A, { healthy: false }), ev.replicaState(4, B, { breaker: "open" })]));
    expect([...f.feed.newestFirst()]).toEqual([
      { kind: "breaker", t: 3, replica: B, from: "closed", to: "open" },
      { kind: "health", t: 3, replica: A, healthy: false },
      { kind: "decision", t: 2, rid: "q0", replica: A, rule: "prefix", matched: 2, retry: true },
    ]);
  });

  it("counts router frames missed and decisions dropped", () => {
    const f = fleet();
    f.ingest(ev.tagged(ROUTER, 0, []));
    f.ingest(ev.tagged(ROUTER, 3, [], 4));
    expect(f.routerMissedFrames).toBe(2);
    expect(f.routerDropped).toBe(4);
  });

  it("passes the source's status to every replica's store", () => {
    const f = fleet();
    f.ingest(ev.tagged(A, 0, [ev.hello()]));
    f.setStatus({ kind: "ended" });
    f.ingest(ev.tagged(B, 0, [ev.hello()]));
    expect(f.engines.get(A)!.status).toEqual({ kind: "ended" });
    expect(f.engines.get(B)!.status).toEqual({ kind: "ended" });
    expect(f.engine().status).toEqual({ kind: "ended" });
  });

  it("notifies its subscribers once per schedule, for any replica", () => {
    const pending: (() => void)[] = [];
    const f = new FleetStore((callback) => pending.push(callback));
    let heard = 0;
    f.subscribe(() => heard++);
    f.ingest(ev.tagged(A, 0, [ev.hello()]));
    f.ingest(ev.tagged(ROUTER, 0, [ev.replicaState(1, A)]));
    const before = f.getVersion();
    pending.splice(0).forEach((callback) => callback());
    expect(heard).toBe(1);
    expect(before).toBeGreaterThan(0);
  });
});
