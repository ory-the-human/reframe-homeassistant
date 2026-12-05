// The card's slideshow session against a fake hass and a fake engine: node --test tests/js
import assert from "node:assert/strict";
import { afterEach, beforeEach, mock, test } from "node:test";

import { FrameSession, parseRatio, signPath } from "../../custom_components/reframe/frontend/reframe-frame-card.js";

const flush = async () => {
  for (let i = 0; i < 5; i++) await new Promise((resolve) => setImmediate(resolve));
};

let entryCount = 0;

const emptyPlaylist = () => new Response(JSON.stringify({ items: [] }), { headers: { ETag: '"p1"' } });

function setUp({ playlist = emptyPlaylist, engineFails = 0 } = {}) {
  const entryId = `entry${++entryCount}`;
  const ws = [];
  const fetches = [];
  const imports = [];
  let signatures = 0;
  let failures = engineFails;
  const pushed = { subscriptions: [], unsubscribed: 0 };
  const hass = {
    connection: {
      subscribeMessage: async (callback, msg) => {
        pushed.subscriptions.push({ callback, msg });
        return () => pushed.unsubscribed++;
      },
    },
    hassUrl: (path) => `http://ha.local${path}`,
    callWS: async (msg) => {
      ws.push(msg);
      if (msg.type === "reframe/slideshow") return null;
      assert.equal(msg.type, "auth/sign_path");
      // Home Assistant gives the path back decoded.
      return { path: `${decodeURIComponent(msg.path)}?authSig=s${++signatures}` };
    },
    fetchWithAuth: async (path, init = {}) => {
      fetches.push({ path, init });
      if (path.endsWith("/playlist")) return playlist(init);
      if (path.endsWith("/engine.js")) return new Response("", { status: 502 });
      return new Response(null, { status: 204 });
    },
  };
  const engine = { started: [], stopped: 0, sleeps: [], refreshes: 0 };
  const module = {
    start(root, options) {
      engine.started.push({ root, options });
      const handle = {
        stop: () => engine.stopped++,
        next() {},
        previous() {},
        pause() {},
        sleep: (off) => engine.sleeps.push(off),
        refresh: () => engine.refreshes++,
      };
      return handle;
    },
  };
  const importModule = async (url) => {
    imports.push(url);
    if (failures > 0) {
      failures--;
      throw new TypeError("Failed to fetch dynamically imported module");
    }
    return module;
  };
  const doc = new EventTarget();
  doc.visibilityState = "visible";
  const root = { cleared: 0, replaceChildren() { this.cleared++; } };
  const messages = [];
  const store = new Map();
  const storage = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, v) };
  const session = new FrameSession({
    hass, entryId, frameId: "f-1", root, importModule, doc, storage, onMessage: (m) => messages.push(m),
  });
  const checkIns = () => fetches.filter((f) => f.path.endsWith("/viewers")).map((f) => JSON.parse(f.init.body));
  return { session, hass, entryId, ws, fetches, imports, engine, doc, root, messages, storage, checkIns, pushed };
}

beforeEach(() => mock.timers.enable({ apis: ["setTimeout", "Date"], now: 1_000_000 }));
afterEach(() => mock.timers.reset());

test("loads the engine from a signed path and stops it", async () => {
  const t = setUp();
  await t.session.start();
  assert.deepEqual(t.ws[0], { type: "auth/sign_path", path: `/api/reframe/${t.entryId}/engine.js`, expires: 3600 });
  assert.deepEqual(t.imports, [`http://ha.local/api/reframe/${t.entryId}/engine.js?authSig=s1`]);
  assert.equal(t.engine.started.length, 1);
  assert.equal(t.engine.started[0].root, t.root);

  // The module is imported once per server.
  const other = new FrameSession({
    hass: t.hass, entryId: t.entryId, frameId: "f-2", root: t.root, doc: t.doc, storage: t.storage,
    importModule: t.session.importModule,
  });
  await other.start();
  assert.equal(t.imports.length, 1);
  other.stop();

  t.session.stop();
  assert.equal(t.engine.stopped, 2);
  assert.ok(t.root.cleared > 0);
});

test("media URLs are signed, encoded, kept, and signed again before they expire", async () => {
  const t = setUp();
  await t.session.start();
  const { mediaUrl } = t.engine.started[0].options;
  const url = await mediaUrl({ name: "my photo #1.jpg" });
  const path = `/api/reframe/${t.entryId}/frames/f-1/media/my%20photo%20%231.jpg`;
  assert.equal(url, `http://ha.local${path}?authSig=s2`);
  assert.deepEqual(t.ws.at(-1), { type: "auth/sign_path", path, expires: 3600 });

  assert.equal(await mediaUrl({ name: "my photo #1.jpg" }), url);
  assert.equal(t.ws.length, 2);

  mock.timers.tick(51 * 60 * 1000);
  assert.equal(await mediaUrl({ name: "my photo #1.jpg" }), `http://ha.local${path}?authSig=s3`);
  t.session.stop();
});

test("a failed signature isn't kept", async () => {
  let fail = true;
  const hass = {
    callWS: async () => {
      if (fail) throw new Error("nope");
      return { path: "/x?authSig=ok" };
    },
  };
  await assert.rejects(signPath(hass, "/x"));
  fail = false;
  assert.equal(await signPath(hass, "/x"), "/x?authSig=ok");
});

test("the playlist comes through fetchWithAuth, with its ETag", async () => {
  let reply = (init) =>
    init.headers["If-None-Match"] === '"p1"'
      ? new Response(null, { status: 304 })
      : new Response(JSON.stringify({ items: [{ name: "a.jpg" }] }), { headers: { ETag: '"p1"' } });
  const t = setUp({ playlist: (init) => reply(init) });
  await t.session.start();
  const { playlist } = t.engine.started[0].options;
  assert.deepEqual(await playlist(), { items: [{ name: "a.jpg" }] });
  assert.deepEqual(await playlist(), { items: [{ name: "a.jpg" }] });
  assert.equal(t.fetches.at(-1).init.headers["If-None-Match"], '"p1"');
  assert.equal(t.fetches.at(-1).path, `/api/reframe/${t.entryId}/frames/f-1/playlist`);

  reply = () => new Response("{}", { status: 404 });
  await assert.rejects(playlist());
  assert.match(t.messages.at(-1), /isn't in reframe any more/);

  reply = () => new Response("{}", { status: 502 });
  await assert.rejects(playlist());
  assert.match(t.messages.at(-1), /Can't reach reframe/);

  reply = () => new Response(JSON.stringify({ items: [] }), { headers: { ETag: '"p2"' } });
  await playlist();
  assert.equal(t.messages.at(-1), null);
  t.session.stop();
});

test("an engine that won't load is reported and tried again", async () => {
  const t = setUp({ engineFails: 1 });
  await t.session.start();
  assert.equal(t.engine.started.length, 0);
  assert.match(t.messages.at(-1), /Can't reach reframe/);

  mock.timers.tick(30 * 1000);
  await flush();
  assert.equal(t.engine.started.length, 1);
  assert.equal(t.messages.at(-1), null);
  t.session.stop();
});

test("check-ins: on each new photo at most every 10 s, every minute, not while hidden", async () => {
  const t = setUp();
  await t.session.start();
  const { onShowing } = t.engine.started[0].options;
  assert.equal(t.checkIns().length, 0);

  const a = { id: "a.jpg", kind: "photo", since: 1000 };
  onShowing(a);
  await flush();
  assert.equal(t.checkIns().length, 1);
  const viewer = t.checkIns()[0].viewer;
  assert.match(viewer, /^[A-Za-z0-9_-]{1,64}$/);
  assert.deepEqual(t.checkIns()[0], { viewer, showing: a });
  assert.equal(t.fetches.at(-1).init.method, "POST");
  assert.equal(t.fetches.at(-1).path, `/api/reframe/${t.entryId}/frames/f-1/viewers`);

  const b = { id: "b.jpg", kind: "photo", since: 1004 };
  mock.timers.tick(4000);
  onShowing(b);
  await flush();
  assert.equal(t.checkIns().length, 1);
  mock.timers.tick(6000);
  await flush();
  assert.deepEqual(t.checkIns().at(-1), { viewer, showing: b });

  mock.timers.tick(60 * 1000);
  await flush();
  assert.equal(t.checkIns().length, 3);

  t.doc.visibilityState = "hidden";
  t.doc.dispatchEvent(new Event("visibilitychange"));
  onShowing(a);
  mock.timers.tick(5 * 60 * 1000);
  await flush();
  assert.equal(t.checkIns().length, 3);

  t.doc.visibilityState = "visible";
  t.doc.dispatchEvent(new Event("visibilitychange"));
  await flush();
  assert.deepEqual(t.checkIns().at(-1), { viewer, showing: a });
  assert.equal(t.checkIns().length, 4);

  t.session.stop();
  mock.timers.tick(5 * 60 * 1000);
  t.doc.dispatchEvent(new Event("visibilitychange"));
  await flush();
  assert.equal(t.checkIns().length, 4);
});

test("the viewer id is kept per frame for the browser session", () => {
  const t = setUp();
  const session = (frameId) =>
    new FrameSession({ hass: t.hass, entryId: t.entryId, frameId, root: t.root, doc: t.doc, storage: t.storage });
  const again = session("f-1");
  const otherFrame = session("f-2");
  assert.equal(again.viewer, t.session.viewer);
  assert.notEqual(otherFrame.viewer, t.session.viewer);
});

test("aspect ratios", () => {
  assert.equal(parseRatio(undefined), 16 / 9);
  assert.equal(parseRatio("4:3"), 4 / 3);
  assert.equal(parseRatio("3x2"), 1.5);
  assert.equal(parseRatio("1.25"), 1.25);
  assert.equal(parseRatio("wide"), null);
  assert.equal(parseRatio("1:0"), null);
});

test("swipes go through Home Assistant, pushes refresh, and a hidden card sleeps", async () => {
  const t = setUp();
  await t.session.start();
  await flush();
  const { control } = t.engine.started[0].options;
  await control("next");
  assert.deepEqual(t.ws.at(-1), { type: "reframe/slideshow", entry_id: t.entryId, frame_id: "f-1", action: "next" });

  assert.equal(t.pushed.subscriptions.length, 1);
  const sub = t.pushed.subscriptions[0];
  assert.deepEqual(sub.msg, { type: "reframe/subscribe_frame", entry_id: t.entryId, frame_id: "f-1" });
  sub.callback({ changed: true });
  assert.equal(t.engine.refreshes, 1);

  t.doc.visibilityState = "hidden";
  t.doc.dispatchEvent(new Event("visibilitychange"));
  t.doc.visibilityState = "visible";
  t.doc.dispatchEvent(new Event("visibilitychange"));
  assert.deepEqual(t.engine.sleeps, [true, false]);

  t.session.stop();
  await flush();
  assert.equal(t.pushed.unsubscribed, 1);
  sub.callback({ changed: true });
  assert.equal(t.engine.refreshes, 1);
});

test("a card that starts hidden starts asleep", async () => {
  const t = setUp();
  t.doc.visibilityState = "hidden";
  await t.session.start();
  assert.deepEqual(t.engine.sleeps, [true]);
});
