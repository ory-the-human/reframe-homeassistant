// The reframe frame card: plays a reframe Home Assistant frame on a dashboard.
// Everything goes through the integration's views under /api/reframe/, never to reframe itself.

const CARD = "reframe-frame-card";
const EDITOR = "reframe-frame-card-editor";
const NEW_FRAME = "__new__";

const SIGN_SECONDS = 3600;
// A signed URL with less than this left is signed again.
const RESIGN_MS = 10 * 60 * 1000;
const SIGNED_MAX = 500;
const CHECK_IN_MS = 60 * 1000;
const SHOWING_MIN_MS = 10 * 1000;
const RETRY_MS = 30 * 1000;

const engines = new Map(); // entry id -> Promise of the engine module
const signed = new Map(); // path -> {url: Promise<string>, until: ms}

function hassUrl(hass, path) {
  return typeof hass.hassUrl === "function" ? hass.hassUrl(path) : path;
}

function enginePath(entryId) {
  return `/api/reframe/${encodeURIComponent(entryId)}/engine.js`;
}

function framePath(entryId, frameId, what) {
  return `/api/reframe/${encodeURIComponent(entryId)}/frames/${encodeURIComponent(frameId)}/${what}`;
}

// Home Assistant hands back the path decoded; keep ours (encoded) and take only its query.
async function sign(hass, path) {
  const result = await hass.callWS({ type: "auth/sign_path", path, expires: SIGN_SECONDS });
  return path + result.path.slice(result.path.lastIndexOf("?"));
}

/** A signed URL for path, reused until it's close to expiring. */
export function signPath(hass, path) {
  const now = Date.now();
  const hit = signed.get(path);
  if (hit && hit.until - now > RESIGN_MS) return hit.url;
  const entry = { url: sign(hass, path).then((p) => hassUrl(hass, p)), until: now + SIGN_SECONDS * 1000 };
  signed.set(path, entry);
  entry.url.catch(() => {
    if (signed.get(path) === entry) signed.delete(path);
  });
  if (signed.size > SIGNED_MAX) {
    for (const [key, value] of signed) {
      if (signed.size <= SIGNED_MAX / 2) break;
      if (value !== entry) signed.delete(key);
    }
  }
  return entry.url;
}

/** reframe's slideshow engine, imported once per server. */
export function loadEngine(hass, entryId, importModule) {
  let found = engines.get(entryId);
  if (!found) {
    found = sign(hass, enginePath(entryId))
      .then((path) => importModule(hassUrl(hass, path)))
      .then((module) => {
        if (typeof module.start !== "function") throw new Error("Not a slideshow engine");
        return module;
      });
    engines.set(entryId, found);
    found.catch(() => {
      if (engines.get(entryId) === found) engines.delete(entryId);
    });
  }
  return found;
}

function sessionStore() {
  try {
    return globalThis.sessionStorage || null;
  } catch (_err) {
    return null;
  }
}

function viewerId(storage, entryId, frameId) {
  const key = `reframe-viewer:${entryId}:${frameId}`;
  try {
    const kept = storage && storage.getItem(key);
    if (kept) return kept;
  } catch (_err) {
    // No storage: a new id per card is fine.
  }
  const bytes = new Uint8Array(12);
  if (globalThis.crypto && crypto.getRandomValues) crypto.getRandomValues(bytes);
  else for (let i = 0; i < bytes.length; i++) bytes[i] = Math.floor(Math.random() * 256);
  const id = "card-" + Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  try {
    if (storage) storage.setItem(key, id);
  } catch (_err) {
    // As above.
  }
  return id;
}

function problem(status) {
  if (status === 404) return "This frame isn't in reframe any more. Pick another in the card's editor.";
  if (status === 401 || status === 403) return "Home Assistant refused the request. Reload the page.";
  return "Can't reach reframe. Retrying…";
}

/**
 * One frame playing in root: the engine, its playlist and media, and the check-ins.
 * `onMessage(text | null)` shows a problem in the card, or clears it.
 */
export class FrameSession {
  constructor({ hass, entryId, frameId, root, onMessage, importModule, storage, doc }) {
    this.hass = hass;
    this.entryId = entryId;
    this.frameId = frameId;
    this.root = root;
    this.onMessage = onMessage || (() => {});
    this.importModule = importModule || ((url) => import(url));
    this.doc = doc || globalThis.document;
    this.viewer = viewerId(storage === undefined ? sessionStore() : storage, entryId, frameId);
    this.running = false;
    this.engine = null;
    this.showing = null;
    this.lastSent = 0;
    this.etag = null;
    this.playlistData = null;
    this.timers = {};
    this.onVisibility = () => this.visibilityChanged();
  }

  async start() {
    if (this.running) return;
    this.running = true;
    this.doc.addEventListener("visibilitychange", this.onVisibility);
    await this.startEngine();
  }

  async startEngine() {
    let module;
    try {
      module = await loadEngine(this.hass, this.entryId, this.importModule);
    } catch (_err) {
      if (!this.running) return;
      this.onMessage(await this.engineProblem());
      this.timers.retry = setTimeout(() => this.startEngine(), RETRY_MS);
      return;
    }
    if (!this.running) return;
    this.onMessage(null);
    this.engine = module.start(this.root, {
      playlist: () => this.playlist(),
      mediaUrl: (item) => signPath(this.hass, framePath(this.entryId, this.frameId, "media/" + encodeURIComponent(item.name))),
      onShowing: (showing) => this.showingChanged(showing),
      // Swipes move the frame's timeline, for every dashboard showing it.
      control: (action) =>
        this.hass.callWS({ type: "reframe/slideshow", entry_id: this.entryId, frame_id: this.frameId, action }),
    });
    if (this.hidden()) this.engine.sleep(true);
    this.scheduleCheckIn(CHECK_IN_MS);
    this.subscribe();
  }

  // Hear at once when the frame's timeline, settings or albums change (a pause from Home Assistant,
  // a swipe on another dashboard), instead of at the engine's next look.
  async subscribe() {
    const connection = this.hass.connection;
    if (!connection || typeof connection.subscribeMessage !== "function") return;
    try {
      const unsubscribe = await connection.subscribeMessage(
        () => {
          if (this.engine) this.engine.refresh();
        },
        { type: "reframe/subscribe_frame", entry_id: this.entryId, frame_id: this.frameId },
      );
      if (this.running) this.unsubscribe = unsubscribe;
      else unsubscribe();
    } catch (err) {
      console.debug("reframe: no updates pushed for this frame", err);
    }
  }

  // An import doesn't say why it failed; ask the view.
  async engineProblem() {
    try {
      const response = await this.hass.fetchWithAuth(enginePath(this.entryId));
      if (response.status === 404) return "This reframe server isn't set up in Home Assistant.";
      if (response.ok) return "reframe's slideshow didn't load. Retrying…";
      return problem(response.status);
    } catch (_err) {
      return "Can't reach Home Assistant. Retrying…";
    }
  }

  stop() {
    if (!this.running) return;
    this.running = false;
    this.doc.removeEventListener("visibilitychange", this.onVisibility);
    for (const timer of Object.values(this.timers)) clearTimeout(timer);
    this.timers = {};
    if (this.unsubscribe) {
      Promise.resolve()
        .then(this.unsubscribe)
        .catch(() => {});
      this.unsubscribe = null;
    }
    if (this.engine) {
      try {
        this.engine.stop();
      } catch (err) {
        console.error("reframe: stopping the slideshow", err);
      }
      this.engine = null;
    }
    if (this.root.replaceChildren) this.root.replaceChildren();
  }

  async playlist() {
    const headers = this.etag && this.playlistData ? { "If-None-Match": this.etag } : {};
    let response;
    try {
      response = await this.hass.fetchWithAuth(framePath(this.entryId, this.frameId, "playlist"), {
        headers,
        cache: "no-store",
      });
    } catch (err) {
      if (this.running) this.onMessage("Can't reach Home Assistant. Retrying…");
      throw err;
    }
    if (response.status === 304 && this.playlistData) {
      if (this.running) this.onMessage(null);
      return this.playlistData;
    }
    if (!response.ok) {
      if (this.running) this.onMessage(problem(response.status));
      throw new Error(`Playlist: ${response.status}`);
    }
    this.playlistData = await response.json();
    this.etag = response.headers.get("ETag");
    if (this.running) this.onMessage(null);
    return this.playlistData;
  }

  showingChanged(showing) {
    this.showing = showing || null;
    if (!this.running) return;
    const wait = this.lastSent + SHOWING_MIN_MS - Date.now();
    if (wait <= 0) this.checkIn();
    else if (!this.timers.showing) {
      this.timers.showing = setTimeout(() => {
        delete this.timers.showing;
        this.checkIn();
      }, wait);
    }
  }

  hidden() {
    return this.doc.visibilityState === "hidden";
  }

  visibilityChanged() {
    if (!this.running || !this.engine) return;
    // Hidden, the slideshow stops; back, it goes to where the frame's timeline is now.
    this.engine.sleep(this.hidden());
    if (this.hidden()) {
      clearTimeout(this.timers.checkIn);
      clearTimeout(this.timers.showing);
      delete this.timers.checkIn;
      delete this.timers.showing;
    } else {
      this.checkIn();
    }
  }

  scheduleCheckIn(ms) {
    clearTimeout(this.timers.checkIn);
    this.timers.checkIn = setTimeout(() => this.checkIn(), ms);
  }

  async checkIn() {
    if (!this.running || this.hidden()) return;
    clearTimeout(this.timers.showing);
    delete this.timers.showing;
    this.lastSent = Date.now();
    this.scheduleCheckIn(CHECK_IN_MS);
    try {
      await this.hass.fetchWithAuth(framePath(this.entryId, this.frameId, "viewers"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ viewer: this.viewer, showing: this.showing }),
      });
    } catch (err) {
      console.debug("reframe: check-in failed", err);
    }
  }
}

/** "16:9", "4x3" or "1.5" as width / height, or null. */
export function parseRatio(value) {
  if (value === undefined || value === null || value === "") return 16 / 9;
  const text = String(value).trim();
  const pair = /^(\d+(?:\.\d+)?)\s*[:x/]\s*(\d+(?:\.\d+)?)$/.exec(text);
  const ratio = pair ? Number(pair[1]) / Number(pair[2]) : /^\d+(?:\.\d+)?$/.test(text) ? Number(text) : NaN;
  return Number.isFinite(ratio) && ratio > 0 ? ratio : null;
}

const BaseElement = globalThis.HTMLElement || class {};

const CARD_STYLE = `
  :host { display: block; height: 100%; }
  ha-card { height: 100%; overflow: hidden; }
  .frame {
    position: relative; width: 100%; height: 100%; aspect-ratio: var(--reframe-ratio, 16 / 9);
    background: #000; overflow: hidden; border-radius: var(--ha-card-border-radius, 12px);
  }
  .stage { position: absolute; inset: 0; }
  .message {
    position: absolute; inset: 0; display: flex; align-items: center; justify-content: center;
    padding: 16px; text-align: center; color: #ddd; background: rgba(0, 0, 0, 0.8);
    font: 15px var(--ha-font-family-body, system-ui, sans-serif);
  }
  .message[hidden] { display: none; }
`;

class ReframeFrameCard extends BaseElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this.shadowRoot.innerHTML = `<style>${CARD_STYLE}</style>
      <ha-card><div class="frame"><div class="stage"></div><div class="message" hidden></div></div></ha-card>`;
    this._stage = this.shadowRoot.querySelector(".stage");
    this._message = this.shadowRoot.querySelector(".message");
    this._session = null;
    this._config = null;
    this._hass = null;
  }

  static getConfigElement() {
    return document.createElement(EDITOR);
  }

  static async getStubConfig(hass) {
    let frames = [];
    try {
      frames = await hass.callWS({ type: "reframe/frames" });
    } catch (_err) {
      // The editor says what's wrong.
    }
    const first = frames[0];
    const config = { type: `custom:${CARD}` };
    return first ? { ...config, entry_id: first.entry_id, frame_id: first.frame_id } : config;
  }

  setConfig(config) {
    if (!config) throw new Error("Invalid configuration");
    const ratio = parseRatio(config.aspect_ratio);
    if (ratio === null) throw new Error("aspect_ratio should look like 16:9");
    const changed =
      !this._config || this._config.entry_id !== config.entry_id || this._config.frame_id !== config.frame_id;
    this._config = { ...config };
    this.shadowRoot.querySelector(".frame").style.setProperty("--reframe-ratio", String(ratio));
    if (changed) {
      this._stop();
      this._start();
    }
  }

  set hass(hass) {
    this._hass = hass;
    if (this._session) this._session.hass = hass;
    else this._start();
  }

  get hass() {
    return this._hass;
  }

  connectedCallback() {
    this._start();
  }

  disconnectedCallback() {
    this._stop();
  }

  getCardSize() {
    return 5;
  }

  getGridOptions() {
    return { columns: 12, min_columns: 4, min_rows: 2 };
  }

  _show(text) {
    this._message.textContent = text || "";
    this._message.hidden = !text;
  }

  _start() {
    if (this._session || !this.isConnected || !this._hass || !this._config) return;
    const { entry_id: entryId, frame_id: frameId } = this._config;
    if (!entryId || !frameId) {
      this._show("Pick a frame in the card's editor.");
      return;
    }
    this._show(null);
    this._session = new FrameSession({
      hass: this._hass,
      entryId,
      frameId,
      root: this._stage,
      onMessage: (text) => this._show(text),
    });
    this._session.start();
  }

  _stop() {
    if (this._session) this._session.stop();
    this._session = null;
  }
}

const EDITOR_STYLE = `
  :host { display: block; }
  .row { display: flex; flex-direction: column; gap: 4px; margin-bottom: 16px; }
  label { font-weight: 500; color: var(--primary-text-color); }
  select, input {
    font: inherit; padding: 10px 8px; border-radius: 4px; color: var(--primary-text-color);
    background: var(--input-fill-color, var(--card-background-color, #fff));
    border: 1px solid var(--input-idle-line-color, var(--divider-color, #ccc));
  }
  ha-textfield { display: block; }
  .new { border-left: 3px solid var(--primary-color); padding-left: 12px; margin-bottom: 16px; }
  .buttons { display: flex; gap: 8px; }
  .error { color: var(--error-color, #db4437); margin-bottom: 12px; }
  .hint { color: var(--secondary-text-color); font-size: 0.9em; margin-bottom: 12px; }
`;

function el(tag, props = {}, children = []) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key === "text") node.textContent = value;
    else node[key] = value;
  }
  for (const child of children) if (child) node.appendChild(child);
  return node;
}

class ReframeFrameCardEditor extends BaseElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._config = {};
    this._hass = null;
    this._frames = null;
    this._servers = [];
    this._loadError = null;
    this._adding = false;
    this._server = null;
    this._name = "";
    this._albums = [];
    this._album = "";
    this._busy = false;
    this._error = null;
    this._sent = null;
  }

  setConfig(config) {
    this._config = { ...config };
    // Our own change coming back: rendering again would take the focus from the field being typed in.
    if (JSON.stringify(config) !== this._sent) this._render();
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    if (first) this._load();
  }

  async _load() {
    try {
      this._frames = await this._hass.callWS({ type: "reframe/frames" });
      this._loadError = null;
    } catch (err) {
      this._frames = [];
      this._loadError = `Can't list reframe's frames: ${(err && err.message) || err}`;
    }
    let entries = [];
    try {
      entries = await this._hass.callWS({ type: "config_entries/get", domain: "reframe" });
    } catch (_err) {
      // Names from the frames are enough.
    }
    const servers = new Map();
    for (const entry of entries) {
      if (entry.state === "loaded") servers.set(entry.entry_id, entry.title || entry.entry_id);
    }
    for (const frame of this._frames) {
      if (!servers.has(frame.entry_id)) servers.set(frame.entry_id, frame.entry_id);
    }
    this._servers = [...servers].map(([id, title]) => ({ id, title }));
    if (!this._server || !servers.has(this._server)) this._server = this._servers[0] ? this._servers[0].id : null;
    this._render();
  }

  _changed(config) {
    this._config = config;
    this._sent = JSON.stringify(config);
    this.dispatchEvent(new CustomEvent("config-changed", { detail: { config }, bubbles: true, composed: true }));
  }

  _pick(value) {
    if (value === NEW_FRAME) {
      this._adding = true;
      this._error = null;
      this._loadAlbums();
      this._render();
      return;
    }
    const [entryId, frameId] = JSON.parse(value);
    this._adding = false;
    this._error = null;
    this._changed({ ...this._config, entry_id: entryId, frame_id: frameId });
    this._render();
  }

  async _loadAlbums() {
    const server = this._server;
    this._albums = [];
    this._album = "";
    if (!server) return;
    try {
      const albums = await this._hass.callWS({ type: "reframe/albums", entry_id: server });
      if (server === this._server) {
        this._albums = albums;
        // A new frame usually shows one album; "Every album" stays a choice.
        if (albums.length) this._album = albums[0].id;
      }
    } catch (_err) {
      // Every album, then.
    }
    this._render();
  }

  async _add() {
    const name = this._name.trim();
    if (!name) {
      this._error = "Give the frame a name.";
      this._render();
      return;
    }
    this._busy = true;
    this._error = null;
    this._render();
    try {
      const message = { type: "reframe/add_frame", entry_id: this._server, name };
      if (this._album) message.album_id = this._album;
      const added = await this._hass.callWS(message);
      this._adding = false;
      this._name = "";
      this._changed({ ...this._config, entry_id: this._server, frame_id: added.frame_id });
      await this._load();
    } catch (err) {
      this._error =
        err && err.code === "unauthorized"
          ? "Only an administrator can add a frame."
          : `Couldn't add the frame: ${(err && err.message) || err}`;
    }
    this._busy = false;
    this._render();
  }

  // items: options ({value, label, disabled}) and groups ({label, options}), in order.
  _select(label, items, value, onChange) {
    const select = el("select", { onchange: (e) => onChange(e.target.value) });
    const option = (o) => el("option", { value: o.value, text: o.label, disabled: !!o.disabled });
    for (const item of items) {
      select.appendChild(item.options ? el("optgroup", { label: item.label }, item.options.map(option)) : option(item));
    }
    select.value = value;
    return el("div", { className: "row" }, [el("label", { text: label }), select]);
  }

  _textField(label, value, onInput, placeholder) {
    if (customElements.get("ha-textfield")) {
      const field = el("ha-textfield", { label, value, placeholder: placeholder || "", oninput: (e) => onInput(e.target.value) });
      return el("div", { className: "row" }, [field]);
    }
    return el("div", { className: "row" }, [
      el("label", { text: label }),
      el("input", { value, placeholder: placeholder || "", oninput: (e) => onInput(e.target.value) }),
    ]);
  }

  _button(text, onClick, disabled) {
    const tag = customElements.get("ha-button") ? "ha-button" : "button";
    return el(tag, { text, disabled: !!disabled, onclick: onClick });
  }

  _render() {
    if (!this.shadowRoot) return;
    const parts = [el("style", { text: EDITOR_STYLE })];
    if (this._frames === null) {
      parts.push(el("div", { className: "hint", text: "Loading frames…" }));
      this.shadowRoot.replaceChildren(...parts);
      return;
    }
    if (!this._servers.length) {
      parts.push(
        el("div", {
          className: "error",
          text: this._loadError || "Set up the reframe integration first, under Settings → Devices & services.",
        }),
      );
      this.shadowRoot.replaceChildren(...parts);
      return;
    }

    const { entry_id: entryId, frame_id: frameId } = this._config;
    const current = entryId && frameId ? JSON.stringify([entryId, frameId]) : "";
    const known = this._frames.some((f) => f.entry_id === entryId && f.frame_id === frameId);
    const option = (f) => ({ value: JSON.stringify([f.entry_id, f.frame_id]), label: f.name });
    const items = [];
    if (!current) {
      const text = this._frames.length ? "Pick a frame" : "No Home Assistant frames yet";
      items.push({ value: "", label: text, disabled: true });
    } else if (!known) {
      items.push({ value: current, label: "A frame that's gone from reframe", disabled: true });
    }
    if (this._servers.length > 1) {
      for (const server of this._servers) {
        const options = this._frames.filter((f) => f.entry_id === server.id).map(option);
        if (options.length) items.push({ label: server.title, options });
      }
    } else items.push(...this._frames.map(option));
    items.push({ value: NEW_FRAME, label: "New frame…" });
    const picker = this._select("Frame", items, this._adding ? NEW_FRAME : current, (value) => this._pick(value));
    parts.push(picker);

    if (this._adding) {
      const fields = [];
      if (this._servers.length > 1) {
        fields.push(
          this._select(
            "reframe server",
            this._servers.map((s) => ({ value: s.id, label: s.title })),
            this._server,
            (value) => {
              this._server = value;
              this._loadAlbums();
              this._render();
            },
          ),
        );
      }
      fields.push(this._textField("Name", this._name, (value) => (this._name = value), "Living room"));
      if (this._albums.length) {
        fields.push(
          this._select(
            "Album",
            [{ value: "", label: "Every album" }, ...this._albums.map((a) => ({ value: a.id, label: a.name }))],
            this._album,
            (value) => (this._album = value),
          ),
        );
      }
      fields.push(
        el("div", { className: "buttons" }, [
          this._button(this._busy ? "Adding…" : "Add frame", () => this._add(), this._busy),
          this._button(
            "Cancel",
            () => {
              this._adding = false;
              this._error = null;
              this._render();
            },
            this._busy,
          ),
        ]),
      );
      parts.push(el("div", { className: "new" }, fields));
    }
    if (this._error) parts.push(el("div", { className: "error", text: this._error }));
    parts.push(
      this._textField(
        "Aspect ratio",
        this._config.aspect_ratio || "",
        (value) => {
          const config = { ...this._config };
          if (value.trim()) config.aspect_ratio = value.trim();
          else delete config.aspect_ratio;
          if (parseRatio(config.aspect_ratio) !== null) this._changed(config);
        },
        "16:9",
      ),
    );
    parts.push(
      el("div", {
        className: "hint",
        text: "Only Home Assistant frames are listed. Every dashboard showing a frame shows the same photo at the same time. The frame's albums and slideshow settings are on its device, or in reframe.",
      }),
    );
    this.shadowRoot.replaceChildren(...parts);
  }
}

if (globalThis.customElements) {
  if (!customElements.get(CARD)) customElements.define(CARD, ReframeFrameCard);
  if (!customElements.get(EDITOR)) customElements.define(EDITOR, ReframeFrameCardEditor);
}

if (globalThis.window) {
  window.customCards = window.customCards || [];
  if (!window.customCards.some((card) => card.type === CARD)) {
    window.customCards.push({
      type: CARD,
      name: "reframe frame",
      description: "A reframe slideshow, played on this dashboard. Pick a Home Assistant frame or add one.",
      preview: false,
      documentationURL: "https://github.com/ory-the-human/reframe-homeassistant#the-reframe-frame-card",
    });
  }
}
