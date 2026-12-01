import type { Frame, RouterDecision, RouterReplica } from "./contracts/telemetry";
import { Ring } from "./ring";
import { TelemetryStore, type SourceStatus } from "./store";

/** `Frame.replica` on the router's own frames; replica frames carry the replica's address (decision 0050). */
export const ROUTER = "router";

/** Routing items kept in the feed. */
export const FEED_ITEMS = 200;

export type Breaker = RouterReplica["breaker"];

export interface ReplicaRow {
  replica: string;
  healthy: boolean;
  inFlight: number;
  breaker: Breaker;
}

export type FeedItem =
  | { kind: "decision"; t: number; rid: string; replica: string; rule: RouterDecision["kind"]; matched: number; retry: boolean }
  | { kind: "health"; t: number; replica: string; healthy: boolean }
  | { kind: "breaker"; t: number; replica: string; from: Breaker; to: Breaker };

/**
 * Every source on one stream: an engine store per replica, and the router's view of the
 * replicas with its feed of decisions (T6). A stream from one engine is a fleet of one.
 */
export class FleetStore {
  readonly engines = new Map<string, TelemetryStore>();
  readonly replicas = new Map<string, ReplicaRow>();
  readonly feed = new Ring<FeedItem>(FEED_ITEMS);
  /** A router frame has arrived, so the replicas and routing panels show. */
  routed = false;
  /** The replica the engine panels show: the first with a hello until one is selected. */
  selected: string | null = null;
  routerMissedFrames = 0;
  routerDropped = 0;
  version = 0;

  private status: SourceStatus = { kind: "connecting" };
  /** Every replica names its requests r1-0, r1-1, …, so a pick keeps its replica. */
  private pickedOn: { replica: string | null; rid: string } | null = null;
  private readonly idle: TelemetryStore;
  private routerSeq: number | null = null;
  private readonly listeners = new Set<() => void>();
  private notifyPending = false;

  constructor(private readonly schedule: (callback: () => void) => void) {
    this.idle = new TelemetryStore(schedule);
  }

  ingest(frame: Frame): void {
    if (frame.replica === ROUTER) this.applyRouter(frame);
    else this.applyEngine(frame);
    this.changed();
  }

  setStatus(status: SourceStatus): void {
    this.status = status;
    this.idle.setStatus(status);
    for (const store of this.engines.values()) store.setStatus(status);
    this.changed();
  }

  /** The selected replica's store, or an empty one before any replica says hello. */
  engine(): TelemetryStore {
    return (this.selected !== null && this.engines.get(this.selected)) || this.idle;
  }

  select(replica: string): void {
    this.selected = replica;
    this.changed();
  }

  /** The request the KV grid and the requests table highlight, on the shown replica only. */
  picked(): string | null {
    return this.pickedOn !== null && this.pickedOn.replica === this.selected ? this.pickedOn.rid : null;
  }

  pick(rid: string | null): void {
    this.pickedOn = rid === null ? null : { replica: this.selected, rid };
    this.changed();
  }

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  getVersion = (): number => this.version;

  private applyEngine(frame: Frame): void {
    let store = this.engines.get(frame.replica);
    if (store === undefined) {
      store = new TelemetryStore(this.schedule);
      store.setStatus(this.status);
      this.engines.set(frame.replica, store);
    }
    store.ingest(frame);
    if (this.selected === null && store.hello !== null) this.selected = frame.replica;
  }

  private applyRouter(frame: Frame): void {
    this.routed = true;
    if (this.routerSeq !== null && frame.seq > this.routerSeq + 1) this.routerMissedFrames += frame.seq - this.routerSeq - 1;
    this.routerSeq = frame.seq;
    this.routerDropped += frame.dropped;
    for (const event of frame.events) {
      if (event.type === "router.decision") {
        const { t, rid, replica, kind: rule, matched_messages: matched, retry } = event;
        this.feed.push({ kind: "decision", t, rid, replica, rule, matched, retry });
      } else if (event.type === "router.replica") {
        this.applyReplica(event);
      }
    }
  }

  private applyReplica(event: RouterReplica): void {
    const { t, replica } = event;
    const was = this.replicas.get(replica);
    if (was !== undefined && was.healthy !== event.healthy) this.feed.push({ kind: "health", t, replica, healthy: event.healthy });
    if (was !== undefined && was.breaker !== event.breaker) {
      this.feed.push({ kind: "breaker", t, replica, from: was.breaker, to: event.breaker });
    }
    this.replicas.set(replica, { replica, healthy: event.healthy, inFlight: event.in_flight, breaker: event.breaker });
  }

  private changed(): void {
    this.version++;
    if (this.notifyPending) return;
    this.notifyPending = true;
    this.schedule(() => {
      this.notifyPending = false;
      for (const listener of this.listeners) listener();
    });
  }
}
