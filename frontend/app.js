"use strict";

const CONFIRM_HOLD_MS = 600;
const CONFIRM_DOUBLE_MS = 2000;
const ERROR_FLASH_MS = 1500;
const RECONNECT_DELAY_MS = 1500;
const MIN_PRESS_VISIBLE_MS = 110;
const CLICK_SUPPRESS_MS = 1000;
const POST_RELEASE_GUARD_MS = 150;
const DOUBLE_CONFIRM_MIN_GAP_MS = 300;
const PAGE_SETTLE_MS = 250;
const NAV_FLASH_MS = 180;
const PRESS_REQUEST_TIMEOUT_MS = 30000;
const OPTIMISTIC_TTL_MS = 5000;

const STORAGE_PAGE_KEY = "pokadot.page";
const UNPAIRED_MESSAGE = "Not paired: run `pokadot pair`";

const THEME_PROPERTIES = {
  chassis: "--chassis",
  chassis_shade: "--chassis-shade",
  accent_live: "--accent-live",
  accent_focus: "--accent-focus",
  accent_readout: "--accent-readout",
  underglow: "--underglow",
  underglow_core: "--underglow-core",
  keycap: "--keycap",
  keycap_pressed: "--keycap-pressed",
  on: "--on",
  error: "--error",
};

/* Last pointer press anywhere on the deck. A browser fires the synthetic
   `click` for a touch at the element under the finger when it lifts, which
   after a page swap is a button that never saw the pointerdown. So the
   suppression window is global, not per element. */
let lastPointerPressAt = -Infinity;

const state = {
  layout: null,
  version: null,
  pageId: null,
  backStack: [],
  buttonStates: {},
  optimistic: new Map(),
  optimisticTimers: new Map(),
  pressSequence: new Map(),
  pageSettledUntil: 0,
  settings: null,
  unpaired: false,
  keypressAudio: null,
  keypressSoundSignature: null,
};

const dom = {
  deck: document.getElementById("deck"),
  overlay: document.getElementById("overlay"),
  overlayMessage: document.getElementById("overlay-message"),
  bootError: document.getElementById("boot-error"),
  bootErrorMessage: document.getElementById("boot-error-message"),
  notice: document.getElementById("notice"),
  noticeTitle: document.getElementById("notice-title"),
  noticeMessage: document.getElementById("notice-message"),
  noticeClose: document.getElementById("notice-close"),
  flavorPet: document.getElementById("flavor-pet"),
  themeColor: document.querySelector('meta[name="theme-color"]'),
};

const DEFAULT_THEME_COLOR = dom.themeColor ? dom.themeColor.content : "";

const FLAVOR_CROSSFADE_MS = 600;
let flavorCycleTimer = null;
let flavorCycleSeconds = 0;
let eventSource = null;
/* Last `[flavor] enabled` value the pet element was loaded for; null until
   the first settings payload says otherwise. */
let flavorPetWanted = null;

/* The Flavor Pet key flips `[flavor] enabled` in config.toml; the server
   confirms with a settings event. The pet only loads at boot, so re-fetch it
   when the flag changes (a disabled flavor answers 404 and hides it). */
function syncFlavorPet() {
  if (!state.settings) {
    return;
  }
  const wanted = Boolean(state.settings.flavor);
  if (flavorPetWanted === wanted) {
    return;
  }
  flavorPetWanted = wanted;
  loadFlavorPet();
}

async function loadFlavorPet() {
  if (!dom.flavorPet) {
    return;
  }
  try {
    const picked = await fetchJson("api/flavor/png", { cache: "no-store" });
    if (!picked || !picked.url) {
      dom.flavorPet.hidden = true;
      return;
    }
    dom.flavorPet.src = picked.url;
    dom.flavorPet.dataset.flavor = picked.url;
    dom.flavorPet.hidden = false;
    flavorCycleSeconds = Number(picked.cycle_seconds) || 0;
    scheduleFlavorCycle();
  } catch (error) {
    dom.flavorPet.hidden = true;
  }
}

function scheduleFlavorCycle() {
  if (flavorCycleTimer) {
    clearTimeout(flavorCycleTimer);
    flavorCycleTimer = null;
  }
  if (!(flavorCycleSeconds > 0)) {
    return;
  }
  flavorCycleTimer = setTimeout(cycleFlavorPet, flavorCycleSeconds * 1000);
}

async function cycleFlavorPet() {
  flavorCycleTimer = null;
  const pet = dom.flavorPet;
  if (!pet || pet.hidden) {
    return;
  }
  const exclude = (pet.dataset.flavor || "").split("/").pop();
  try {
    const picked = await fetchJson(
      `api/flavor/png?exclude=${encodeURIComponent(exclude)}`,
      { cache: "no-store" }
    );
    if (!picked || !picked.url) {
      pet.hidden = true;
      return;
    }
    pet.classList.add("flavor-pet-fading");
    setTimeout(() => {
      pet.src = picked.url;
      pet.dataset.flavor = picked.url;
      pet.classList.remove("flavor-pet-fading");
    }, FLAVOR_CROSSFADE_MS);
  } catch (error) {
    pet.classList.remove("flavor-pet-fading");
  }
  scheduleFlavorCycle();
}

/* The applied theme arrives as one payload: the palette colours. Only the keys
   the theme sets reach the DOM; everything else falls back to theme.css. The
   flavor-pet placement is a separate top-level layout payload, not theme data. */
function applyThemeSettings() {
  const theme = (state.layout && state.layout.theme) || {};
  const root = document.documentElement;
  Object.entries(THEME_PROPERTIES).forEach(([key, property]) => {
    if (theme[key]) {
      root.style.setProperty(property, theme[key]);
    } else {
      root.style.removeProperty(property);
    }
  });
  if (dom.themeColor) {
    dom.themeColor.content = theme.chassis || DEFAULT_THEME_COLOR;
  }
}

function flavorForViewport() {
  const flavor = (state.layout && state.layout.flavor) || {};
  const portrait = flavor.portrait || {};
  const landscape = flavor.landscape || {};
  const settings = isLandscapeViewport() ? landscape : portrait;
  return {
    heightPercent: Number(settings.height_percent),
    align: settings.align || portrait.align || "right",
  };
}

function applyFlavorSettings() {
  if (!dom.flavorPet || !state.layout) {
    return;
  }
  const { heightPercent, align } = flavorForViewport();
  if (Number.isFinite(heightPercent) && heightPercent > 0) {
    dom.flavorPet.style.setProperty("--flavor-pet-height", `${heightPercent}vh`);
  }
  dom.flavorPet.classList.toggle("align-left", align === "left");

  const flavorSettings = (state.layout && state.layout.flavor) || {};
  const opacity = Number(flavorSettings.opacity || 0);
  if (opacity > 0) {
    dom.flavorPet.style.setProperty("--flavor-pet-opacity", `${opacity}%`);
  } else {
    dom.flavorPet.style.removeProperty("--flavor-pet-opacity");
  }
}

/* Haptics are independent of the keypress sound: `[haptics] enabled` is the
   only switch (AGENTS.md §6). Chrome Android honours it here; Firefox has no
   Vibration API, so the server buzzes over adb instead. */
function hapticsEnabled() {
  const layout = state.layout || {};
  return Boolean(layout.haptics && layout.haptics.enabled);
}

function vibrate(pattern) {
  if (!hapticsEnabled() || !navigator.vibrate) {
    return;
  }
  try {
    navigator.vibrate(pattern);
  } catch (error) {
    /* haptics are best-effort */
  }
}

/* The keypress clips play here, on the phone: the server only ships the bytes.
   Each clip is fetched once at layout load and decoded into an in-memory
   AudioBuffer, so a press starts playback from decoded samples: no per-press
   network wait, no media-element startup cost, and overlapping taps simply get
   more one-shot sources. The shared AudioContext is created and resumed inside
   the pointer/click handler because the browser's autoplay policy only allows
   starting audio during a user gesture. The buffers are rebuilt only when the
   sound config really changes: a layout reload keeps the decoded clips. */
let keypressContext = null;

function keypressAudioContext() {
  if (!keypressContext) {
    const AudioContextClass = window.AudioContext || window.webkitAudioContext;
    if (!AudioContextClass) {
      return null;
    }
    keypressContext = new AudioContextClass();
  }
  if (keypressContext.state !== "running") {
    keypressContext.resume().catch(() => {});
  }
  return keypressContext;
}

async function applyKeypressSound() {
  const settings = (state.layout && state.layout.keypress_sound) || {};
  const urls = settings.enabled && Array.isArray(settings.urls) ? settings.urls : [];
  const volume = Number.isFinite(settings.volume) ? settings.volume : 1;
  const signature = `${volume}|${urls.join(",")}`;
  if (signature === state.keypressSoundSignature) {
    return;
  }
  state.keypressSoundSignature = signature;
  const context = keypressAudioContext();
  if (!context) {
    state.keypressAudio = null;
    return;
  }
  const decoded = await Promise.all(
    urls.map(async (url) => {
      try {
        const response = await fetch(url);
        if (!response.ok) {
          return null;
        }
        return await context.decodeAudioData(await response.arrayBuffer());
      } catch (error) {
        /* a broken or missing clip just drops out of the rotation */
        return null;
      }
    })
  );
  const buffers = decoded.filter(Boolean);
  state.keypressAudio = buffers.length === 0 ? null : { buffers, volume };
}

function playKeypressSound() {
  const audio = state.keypressAudio;
  if (!audio) {
    return;
  }
  const context = keypressAudioContext();
  if (!context) {
    return;
  }
  const buffer = audio.buffers[Math.floor(Math.random() * audio.buffers.length)];
  const source = context.createBufferSource();
  source.buffer = buffer;
  const gain = context.createGain();
  gain.gain.value = audio.volume;
  source.connect(gain);
  gain.connect(context.destination);
  source.start();
}

async function fetchJson(path, options) {
  const response = await fetch(path, options);
  if (response.status === 401) {
    showUnpaired();
    throw new Error(`${path} -> 401`);
  }
  if (state.unpaired) {
    state.unpaired = false;
    showOverlay(false);
  }
  if (!response.ok) {
    throw new Error(`${path} -> ${response.status}`);
  }
  return response.json();
}

async function loadLayout() {
  const layout = await fetchJson("api/layout");
  const changed = layout.version !== state.version;
  state.layout = layout;
  state.version = layout.version;
  applyThemeSettings();
  applyFlavorSettings();
  applyKeypressSound();
  const knownIds = new Set(layout.pages.map((page) => page.id));
  if (!state.pageId || !knownIds.has(state.pageId)) {
    state.pageId = resolveInitialPage(layout);
    state.backStack = [];
  }
  renderPage();
  return changed;
}

function resolveInitialPage(layout) {
  let stored;
  try {
    stored = localStorage.getItem(STORAGE_PAGE_KEY);
  } catch (error) {
    stored = null;
  }
  if (stored && layout.pages.some((page) => page.id === stored)) {
    return stored;
  }
  return layout.pages[0].id;
}

function currentPage() {
  return state.layout.pages.find((page) => page.id === state.pageId) || state.layout.pages[0];
}

function isLandscapeViewport() {
  return window.innerWidth > window.innerHeight;
}

function renderPage() {
  const page = currentPage();
  const useLandscape = isLandscapeViewport() && page.landscape;
  const columns = useLandscape ? page.landscape.columns : page.columns;
  const rows = useLandscape ? page.landscape.rows : page.rows;

  dom.deck.classList.toggle("landscape", Boolean(useLandscape));
  dom.deck.style.gridTemplateColumns = `repeat(${columns}, minmax(0, 1fr))`;
  dom.deck.style.gridTemplateRows = `repeat(${rows}, minmax(0, 1fr))`;
  dom.deck.replaceChildren(...page.buttons.map((button) => buildButton(page, button)));
  refreshControlLabels();
  /* Control keys state their cap colour in CSS, which only resolves once a
     key is attached to the document; rebuild their cap ink after the append. */
  dom.deck.querySelectorAll(".control-key").forEach((element) => {
    applyCapInk(element, effectiveCapColour(element, ""));
  });
  document.body.dataset.renderedAt = String(Math.ceil(performance.now()));

  try {
    localStorage.setItem(STORAGE_PAGE_KEY, page.id);
  } catch {
    // a denied storage area must not block rendering
  }
}

/* A freshly drawn page sits under the finger that caused the swap. Action keys
   stay deaf for a moment so the lift-off cannot fire the wrong one. The
   deadline is mirrored on <body>, beside the render time, so a test can wait
   for the real render instead of guessing at a fixed delay. */
function armPageSettle() {
  state.pageSettledUntil = performance.now() + PAGE_SETTLE_MS;
  document.body.dataset.pageSettledUntil = String(Math.ceil(state.pageSettledUntil));
}

function effectiveAppearance(button, buttonState) {
  const base = {
    label: button.label,
    icon: button.icon || "",
    color: button.color || "",
    sublabel: "",
  };
  const override = (button.appearance && button.appearance[buttonState]) || null;
  if (!override) {
    return base;
  }
  return {
    label: override.label || base.label,
    icon: override.icon || base.icon,
    color: override.color || base.color,
    sublabel: override.sublabel || "",
  };
}

/* The cap colour a themed button falls back to, read back from the stylesheet
   so a theme change needs no extra bookkeeping here. */
function keycapColour() {
  return getComputedStyle(document.documentElement).getPropertyValue("--keycap").trim();
}

function parseHexColour(value) {
  if (typeof value !== "string") {
    return null;
  }
  const match = value.trim().match(/^#([0-9a-f]{3}|[0-9a-f]{6})$/i);
  if (!match) {
    return null;
  }
  const digits = match[1].length === 3 ? match[1].split("").map((c) => c + c).join("") : match[1];
  return [0, 2, 4].map((offset) => parseInt(digits.slice(offset, offset + 2), 16));
}

/* Relative luminance of a CSS colour, so lettering can follow the cap. Falls
   back to "dark cap" when the browser cannot resolve the colour. */
function isLightColour(value, fallbackDark) {
  const hex = resolveColour(value);
  if (!hex) {
    return fallbackDark;
  }
  const [red, green, blue] = parseHexColour(hex);
  return (0.2126 * red + 0.7152 * green + 0.0722 * blue) / 255 > 0.62;
}

function isIconPath(icon) {
  return Boolean(icon) && icon.includes("/") && !/\s/.test(icon);
}

function iconNode(icon) {
  const wrapper = document.createElement("span");
  wrapper.className = "button-icon";
  if (!icon) {
    wrapper.hidden = true;
    return wrapper;
  }
  if (isIconPath(icon)) {
    const image = document.createElement("img");
    image.src = `assets/${icon.replace(/^\/+/, "")}`;
    image.alt = "";
    image.draggable = false;
    image.addEventListener("error", () => {
      wrapper.hidden = true;
    });
    wrapper.append(image);
  } else {
    wrapper.textContent = icon;
  }
  return wrapper;
}

function applyGridPlacement(element, button) {
  if (button.pos) {
    element.style.gridRow = `${button.pos[0]} / span ${button.span ? button.span[0] : 1}`;
    element.style.gridColumn = `${button.pos[1]} / span ${button.span ? button.span[1] : 1}`;
  } else if (button.span) {
    element.style.gridRow = `span ${button.span[0]}`;
    element.style.gridColumn = `span ${button.span[1]}`;
  }
}

function buildButton(page, button) {
  const element = document.createElement("button");
  element.type = "button";
  element.className = "deck-button";
  element.dataset.buttonId = button.id;
  element.dataset.pageId = page.id;
  applyGridPlacement(element, button);

  const label = document.createElement("span");
  label.className = "button-label";
  const sublabel = document.createElement("span");
  sublabel.className = "button-sublabel";
  sublabel.hidden = true;
  element._iconSlot = iconNode("");
  element._labelSlot = label;
  element._sublabelSlot = sublabel;
  element.append(element._iconSlot, label, sublabel);
  if (button.confirm) {
    const badge = document.createElement("span");
    badge.className = "confirm-badge";
    badge.textContent = button.confirm === "hold" ? "hold" : "2×";
    element.append(badge);
  }

  if (button.control) {
    element.classList.add("control-key");
  }
  applyButtonVisuals(element, button, state.buttonStates[button.id]);

  if (button.control) {
    applyControlState(element, button);
  }
  attachPressHandlers(element, button);
  return element;
}



function isStateful(button, buttonState) {
  return Boolean(button.event_driven) || buttonState !== undefined;
}

function isControlKey(element) {
  return element.classList.contains("control-key");
}

/* Resolve any CSS colour (hex, color-mix(), var() chains) to hex by letting
   the browser compute it on a throwaway probe that inherits the root vars.
   Chromium serializes some computed colours as `rgb(r, g, b)` and others as
   `color(srgb r g b)` with 0..1 channels; both are handled. Control keys
   state their cap as a color-mix() bezel, so their ink choice needs the
   resolved value, not the token stream. */
function resolveColour(value) {
  if (!value) {
    return null;
  }
  const probe = document.createElement("span");
  probe.style.color = value;
  probe.style.display = "none";
  document.body.append(probe);
  const resolved = getComputedStyle(probe).color;
  probe.remove();
  const rgb = resolved.match(/^rgba?\(([-\d.]+)[ ,]+([-\d.]+)[ ,]+([-\d.]+)/);
  const srgb = resolved.match(/^color\(srgb ([-\d.]+) ([-\d.]+) ([-\d.]+)/);
  const channels = rgb
    ? rgb.slice(1).map(Number)
    : srgb
      ? srgb.slice(1).map((channel) => Math.round(Number(channel) * 255))
      : null;
  if (!channels || channels.some((channel) => Number.isNaN(channel))) {
    return null;
  }
  return `#${channels.map((c) => Math.round(c).toString(16).padStart(2, "0")).join("")}`;
}

/* The colour the ink switch must follow: an explicitly configured colour
   wins; a control key resolves its computed cap (the bezel blend while on),
   so the blend is measured rather than assumed; everything else falls back
   to the theme keycap. */
function effectiveCapColour(element, visualColor) {
  if (visualColor) {
    return visualColor;
  }
  if (isControlKey(element)) {
    return (
      resolveColour(getComputedStyle(element).getPropertyValue("--button-color")) || keycapColour()
    );
  }
  return keycapColour();
}

/* Cap ink follows the cap colour; factored out so renderPage can re-run it
   once control keys are attached and their CSS cap resolves. */
function applyCapInk(element, capColour) {
  element.classList.toggle("light-cap", isLightColour(capColour, false));
}

/* A cap colour may name a theme role so the key follows the palette; the
   stylesheet owns the value. Anything else is a literal hex. */
function buttonColorValue(color) {
  const property = THEME_PROPERTIES[color];
  return property ? `var(${property})` : color;
}

function applyButtonVisuals(element, button, buttonState) {
  const stateful = isStateful(button, buttonState);
  const visualState = stateful ? buttonState || "unknown" : "stateless";
  const visual = effectiveAppearance(button, visualState);
  const capColor = visual.color ? buttonColorValue(visual.color) : "";
  const capColour = effectiveCapColour(element, capColor);
  if (capColor) {
    element.style.setProperty("--button-color", capColor);
  } else {
    element.style.removeProperty("--button-color");
  }
  applyCapInk(element, capColour);
  element.classList.remove("state-on", "state-off", "state-unknown");
  if (stateful) {
    element.classList.add(`state-${visualState}`);
  }
  if (stateful) {
    element.setAttribute("aria-pressed", visualState === "on" ? "true" : visualState === "off" ? "false" : "mixed");
  } else {
    element.removeAttribute("aria-pressed");
  }
  element.dataset.state = visualState;
  element._labelSlot.textContent = visual.label;
  element._sublabelSlot.textContent = visual.sublabel;
  element._sublabelSlot.hidden = !visual.sublabel;
  if (element._iconSlot.dataset.icon !== visual.icon) {
    element._iconSlot.dataset.icon = visual.icon;
    const replacement = iconNode(visual.icon);
    element._iconSlot.replaceWith(replacement);
    element._iconSlot = replacement;
  }
  element.classList.toggle("has-icon", !isControlKey(element) && Boolean(visual.icon));
  element._iconSlot.hidden = isControlKey(element) || !visual.icon;
}

const PREFERENCE_VERBS = new Set(["next", "prev", "reset"]);

/* Live read-out for a control key. A preference key shows the value it
   controls, so the deck reports the truth instead of a static label. The same
   rule covers a user's own `preference` key and the generated theme picker,
   because both carry the `preference` payload. */
function controlLabel(button) {
  const settings = state.settings || {};
  const preference = button.preference;
  if (!preference) {
    return button.label;
  }
  if (preference.set === "theme.name") {
    const target = preference.to;
    if (target === "next") {
      return settings.theme ? `theme: ${settings.theme} ›` : button.label;
    }
    if (target === "prev") {
      return settings.theme ? `‹ theme: ${settings.theme}` : button.label;
    }
    if (target === "reset") {
      return "reset theme";
    }
    if (typeof target === "string") {
      // Theme names are file stems (lowercase); the key reads them capitalized.
      return target.charAt(0).toUpperCase() + target.slice(1);
    }
    return button.label;
  }
  return button.label;
}

/* Toggle preference keys map to a boolean in the /api/preferences payload;
   the key lights and prints its state when that boolean is true. */
const TOGGLE_PREFERENCES = {
  "keypress-sound.enabled": "keypress_sound",
  "haptics.enabled": "haptics",
  "flavor.enabled": "flavor",
};

/* null when the key is not a toggle or settings have not arrived yet;
   otherwise its live on/off state. */
function togglePreferenceOn(button) {
  const preference = button.preference;
  const settingKey = preference && TOGGLE_PREFERENCES[preference.set];
  if (!settingKey || !state.settings) {
    return null;
  }
  return Boolean(state.settings[settingKey]);
}

/* A control is lit when the thing it reports is on: the active theme, or a
   toggle key whose config.toml flag is true. A cycle/next/reset key reports
   the current theme but is never lit. */
function controlOn(button) {
  const settings = state.settings || {};
  const preference = button.preference;
  if (!preference) {
    return false;
  }
  if (preference.set === "theme.name") {
    return (
      typeof preference.to === "string" &&
      !PREFERENCE_VERBS.has(preference.to) &&
      preference.to === settings.theme
    );
  }
  const toggleOn = togglePreferenceOn(button);
  return toggleOn === null ? false : toggleOn;
}

function applyControlState(element, button) {
  element._labelSlot.textContent = controlLabel(button);
  element.classList.toggle("is-on", controlOn(button));
  const toggleOn = togglePreferenceOn(button);
  if (toggleOn !== null) {
    const sublabel = toggleOn ? "STATE: ON" : "STATE: OFF";
    element._sublabelSlot.textContent = sublabel;
    element._sublabelSlot.hidden = false;
  }
  /* The on cap is a bezel blend, so the ink switch must follow the class
     flip, not just the page render. */
  applyCapInk(element, effectiveCapColour(element, ""));
}

function refreshControlLabels() {
  if (!state.layout) {
    return;
  }
  const page = currentPage();
  for (const element of dom.deck.querySelectorAll(".control-key")) {
    const button = page.buttons.find((candidate) => candidate.id === element.dataset.buttonId);
    if (button) {
      applyControlState(element, button);
    }
  }
}

async function loadSettings() {
  try {
    state.settings = await fetchJson("api/preferences", { cache: "no-store" });
    refreshControlLabels();
  } catch (error) {
    state.settings = null;
  }
}

/* A page with controls carries live facts, so opening it refreshes first.
   This covers a user page with its own `preference` key and the Themes picker. */
async function refreshPageFacts() {
  const page = currentPage();
  const hasPreferences = page.buttons.some((button) => button.control === "preference");
  if (hasPreferences) {
    await loadSettings();
  }
}

function attachPressHandlers(element, button) {
  if (button.nav) {
    bindPointerPress(element, () => navPress(element, button.nav), { isNavigation: true });
    return;
  }
  if (button.confirm === "hold") {
    attachHoldHandler(element, button);
    return;
  }
  if (button.confirm === "double") {
    attachDoubleHandler(element, button);
    return;
  }
  attachTapHandler(element, button);
}

function attachTapHandler(element, button) {
  bindPointerPress(element, () => press(button.id));
}

/* A nav key swaps the page, which throws the key away before its pressed
   colour can be read. So the cap blinks toward --keycap-pressed and the
   navigation waits out the blink, which is the only feedback a tap that never
   reaches the server can give. The delay is the CSS duration in theme.css. */
function navPress(element, target) {
  playKeypressSound();
  element.classList.add("press-flash");
  setTimeout(() => {
    element.classList.remove("press-flash");
    navigate(target);
  }, NAV_FLASH_MS);
}

/* Keycap travel is driven here, not by :active, so the depression lands on
   pointerdown (before any request) and stays visible even for a flick. */
function createPressFeedback(element) {
  let releaseTimer = null;
  let downAt = 0;
  let down = false;
  const press = () => {
    if (releaseTimer !== null) {
      clearTimeout(releaseTimer);
      releaseTimer = null;
    }
    down = true;
    downAt = performance.now();
    element.classList.add("pressed");
  };
  const release = () => {
    if (!down) {
      return;
    }
    down = false;
    const remaining = MIN_PRESS_VISIBLE_MS - (performance.now() - downAt);
    if (releaseTimer !== null) {
      clearTimeout(releaseTimer);
    }
    releaseTimer = setTimeout(() => {
      releaseTimer = null;
      element.classList.remove("pressed");
    }, Math.max(0, remaining));
  };
  return { press, release };
}

/* A press is registered on pointerdown: a tap that is released off the key,
   cancelled by a gesture, or arrives while the network is busy still counts.
   Each pointer can press once, so multi-touch works and nothing double-fires.

   Two guards keep a screen swap from firing the wrong key. After a page
   render, action keys ignore presses for PAGE_SETTLE_MS (navigation keys are
   exempt so back-and-forth stays instant), and each key ignores its own
   re-press for POST_RELEASE_GUARD_MS after it was released. */
function bindPointerPress(element, activate, options = {}) {
  const feedback = createPressFeedback(element);
  const activePointers = new Set();
  let releasedAt = -Infinity;

  const blocked = () => {
    if (performance.now() - releasedAt < POST_RELEASE_GUARD_MS) {
      return true;
    }
    return !options.isNavigation && performance.now() < state.pageSettledUntil;
  };

  const release = (event) => {
    if (activePointers.delete(event.pointerId)) {
      releasedAt = performance.now();
      feedback.release();
    }
  };

  element.addEventListener("pointerdown", (event) => {
    if (event.button !== undefined && event.button !== 0) {
      return;
    }
    if (activePointers.has(event.pointerId)) {
      return;
    }
    activePointers.add(event.pointerId);
    lastPointerPressAt = performance.now();
    if (blocked()) {
      return;
    }
    feedback.press();
    activate();
  });
  element.addEventListener("pointerup", release);
  element.addEventListener("pointercancel", release);
  element.addEventListener("pointerleave", release);

  // Keyboard activation and scripted clicks arrive without a pointerdown.
  element.addEventListener("click", (event) => {
    event.preventDefault();
    if (event.detail !== 0 && performance.now() - lastPointerPressAt < CLICK_SUPPRESS_MS) {
      return;
    }
    if (blocked()) {
      return;
    }
    releasedAt = performance.now();
    feedback.press();
    feedback.release();
    activate();
  });
}

function attachHoldHandler(element, button) {
  const feedback = createPressFeedback(element);
  const activePointers = new Set();
  let holdTimer = null;
  let releasedAt = -Infinity;

  const blocked = () =>
    performance.now() - releasedAt < POST_RELEASE_GUARD_MS || performance.now() < state.pageSettledUntil;

  const disarm = () => {
    if (holdTimer !== null) {
      clearTimeout(holdTimer);
      holdTimer = null;
    }
    element.classList.remove("armed");
  };

  element.addEventListener("pointerdown", (event) => {
    if (event.button !== undefined && event.button !== 0) {
      return;
    }
    if (activePointers.has(event.pointerId)) {
      return;
    }
    activePointers.add(event.pointerId);
    lastPointerPressAt = performance.now();
    disarm();
    if (blocked()) {
      return;
    }
    feedback.press();
    element.classList.add("armed");
    holdTimer = setTimeout(() => {
      holdTimer = null;
      element.classList.remove("armed");
      vibrate(20);
      press(button.id);
    }, CONFIRM_HOLD_MS);
  });

  const release = (event) => {
    if (!activePointers.delete(event.pointerId)) {
      return;
    }
    releasedAt = performance.now();
    feedback.release();
    disarm();
  };

  element.addEventListener("pointerup", release);
  element.addEventListener("pointercancel", release);
  element.addEventListener("pointerleave", release);
  element.addEventListener("click", (event) => event.preventDefault());
}

function attachDoubleHandler(element, button) {
  let armed = false;
  let armedAt = 0;
  let armedTimer = null;

  const disarm = () => {
    if (armedTimer !== null) {
      clearTimeout(armedTimer);
      armedTimer = null;
    }
    armed = false;
    element.classList.remove("armed");
  };

  bindPointerPress(element, () => {
    if (armed) {
      /* A tap this close to the arming one is a bounce, not a confirmation. */
      if (performance.now() - armedAt < DOUBLE_CONFIRM_MIN_GAP_MS) {
        return;
      }
      disarm();
      press(button.id);
      return;
    }
    armed = true;
    armedAt = performance.now();
    element.classList.add("armed");
    vibrate(10);
    armedTimer = setTimeout(disarm, CONFIRM_DOUBLE_MS);
  });
}

function findButton(buttonId) {
  const page = state.layout ? currentPage() : null;
  return page ? page.buttons.find((candidate) => candidate.id === buttonId) || null : null;
}

const GUTTER_HOLD_MS = 800;
const GUTTER_CORNER_SHARE = 0.16;

/* The way into Settings on a fresh install, where no key has been wired to it
   yet. A long press in a bottom-corner gutter of the deck -- space the grid
   leaves empty and the printed mark occupies only visually -- opens Settings.
   It adds no overlay and no header: a press that lands on a button is a
   button press, because the grid sits above and swallows it. */
function installSettingsGesture() {
  let timer = null;
  const cancel = () => {
    clearTimeout(timer);
    timer = null;
  };
  const settingsAvailable = () =>
    Boolean(state.layout) && state.layout.pages.some((page) => page.id === "settings");
  const inCornerGutter = (event) => {
    const width = window.innerWidth;
    const height = window.innerHeight;
    const left = event.clientX < width * GUTTER_CORNER_SHARE;
    const right = event.clientX > width * (1 - GUTTER_CORNER_SHARE);
    const bottom = event.clientY > height * (1 - GUTTER_CORNER_SHARE);
    return bottom && (left || right);
  };
  document.addEventListener(
    "pointerdown",
    (event) => {
      if (!inCornerGutter(event) || !settingsAvailable()) {
        return;
      }
      cancel();
      const target = event.target;
      if (target instanceof Element && target.closest(".deck-button")) {
        return;
      }
      timer = setTimeout(() => {
        timer = null;
        vibrate(20);
        navigate("settings");
      }, GUTTER_HOLD_MS);
    },
    { passive: true },
  );
  ["pointerup", "pointercancel", "pointerleave"].forEach((name) => {
    document.addEventListener(name, cancel, { passive: true });
  });
}

async function press(buttonId) {
  const sequence = (state.pressSequence.get(buttonId) || 0) + 1;
  state.pressSequence.set(buttonId, sequence);
  const previousState = applyOptimisticToggle(buttonId);
  vibrate(15);
  playKeypressSound();

  const controller = new AbortController();
  const requestTimer = setTimeout(() => controller.abort(), PRESS_REQUEST_TIMEOUT_MS);
  let result = null;
  try {
    result = await fetchJson(`api/press/${encodeURIComponent(buttonId)}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}",
      cache: "no-store",
      keepalive: true,
      signal: controller.signal,
    });
  } catch (error) {
    result = null;
  } finally {
    clearTimeout(requestTimer);
  }

  if (result && result.notice) {
    showNotice(result.notice.title, result.notice.message, result.ok);
  }
  if (!result || !result.ok) {
    revertOptimisticToggle(buttonId, previousState);
    flashError(buttonId);
    return;
  }
  if (state.pressSequence.get(buttonId) !== sequence) {
    return;
  }
  /* result.states is a snapshot taken before the post-press rechecks, so an
     SSE state event that arrived while the request was in flight is newer.
     Applying the snapshot here can clobber it; SSE stays authoritative. */
  if (result.state) {
    clearOptimistic(buttonId);
    applyState(buttonId, result.state);
  } else if (state.optimistic.has(buttonId)) {
    applyState(buttonId, state.optimistic.get(buttonId));
  }
}

/* Event-driven buttons (an OBS check, where no poll reports the change) flip
   on the press itself, so the label is right before the request returns. The
   pin is dropped by the first authoritative state, or after OPTIMISTIC_TTL_MS. */
function applyOptimisticToggle(buttonId) {
  const button = findButton(buttonId);
  const current = state.buttonStates[buttonId];
  if (!button || !button.event_driven || (current !== "on" && current !== "off")) {
    return null;
  }
  const next = current === "on" ? "off" : "on";
  clearOptimistic(buttonId);
  state.optimistic.set(buttonId, next);
  state.optimisticTimers.set(
    buttonId,
    setTimeout(() => clearOptimistic(buttonId), OPTIMISTIC_TTL_MS)
  );
  applyState(buttonId, next);
  return current;
}

function revertOptimisticToggle(buttonId, previousState) {
  clearOptimistic(buttonId);
  if (previousState !== null) {
    applyState(buttonId, previousState);
  }
}

function clearOptimistic(buttonId) {
  const timer = state.optimisticTimers.get(buttonId);
  if (timer) {
    clearTimeout(timer);
  }
  state.optimisticTimers.delete(buttonId);
  state.optimistic.delete(buttonId);
}

function flashError(buttonId) {
  const element = document.querySelector(`[data-button-id="${CSS.escape(buttonId)}"]`);
  if (!element) {
    return;
  }
  element.classList.add("flash-error");
  vibrate([30, 40, 30]);
  setTimeout(() => element.classList.remove("flash-error"), ERROR_FLASH_MS);
}

function navigate(target) {
  if (!state.layout) {
    return;
  }
  const ids = state.layout.pages.map((page) => page.id);
  let destination = target;
  if (target === "back") {
    destination = state.backStack.pop() || ids[0];
  } else if (target === "home") {
    destination = ids[0];
    state.backStack = [];
  } else {
    if (state.pageId) {
      state.backStack.push(state.pageId);
    }
  }
  if (!ids.includes(destination)) {
    destination = ids[0];
  }
  if (destination === state.pageId) {
    return;
  }
  state.pageId = destination;
  state.buttonStates = {};
  state.optimistic.forEach((value, buttonId) => clearOptimistic(buttonId));
  renderPage();
  armPageSettle();
  refreshStates();
  refreshPageFacts();
}

function applyState(buttonId, buttonState) {
  state.buttonStates[buttonId] = buttonState;
  const element = document.querySelector(`[data-button-id="${CSS.escape(buttonId)}"]`);
  const page = currentPage();
  const button = page.buttons.find((candidate) => candidate.id === buttonId);
  if (element && button) {
    applyButtonVisuals(element, button, buttonState);
  }
}

function applyAllStates(states) {
  Object.entries(states).forEach(([buttonId, value]) => {
    if (state.optimistic.has(buttonId)) {
      return;
    }
    state.buttonStates[buttonId] = value;
  });
  const page = currentPage();
  page.buttons.forEach((button) => {
    if (isStateful(button, state.buttonStates[button.id])) {
      const element = document.querySelector(`[data-button-id="${CSS.escape(button.id)}"]`);
      if (element) {
        applyButtonVisuals(element, button, state.buttonStates[button.id] || "unknown");
      }
    }
  });
}

function showUnpaired() {
  if (state.unpaired) {
    return;
  }
  state.unpaired = true;
  showOverlay(true, UNPAIRED_MESSAGE);
}

function showOverlay(visible, message) {
  if (message) {
    dom.overlayMessage.textContent = message;
  }
  if (state.unpaired) {
    dom.overlayMessage.textContent = UNPAIRED_MESSAGE;
    visible = true;
  }
  dom.overlay.hidden = !visible;
}

/* A press asked to be read (a button with `notice = true` in config.toml): the
   server returns what the recipe printed and this dialog puts it in front of the
   user, because a transport switch that fails has to say why. It stays until it
   is dismissed: the message is the point of the press, not a notification. */
function showNotice(title, message, ok) {
  if (!dom.notice) {
    return;
  }
  dom.noticeTitle.textContent = title || "pokadot";
  dom.noticeMessage.textContent = message || "";
  dom.notice.classList.toggle("is-error", !ok);
  dom.notice.hidden = false;
  if (dom.noticeClose) {
    dom.noticeClose.focus();
  }
}

function hideNotice() {
  if (dom.notice) {
    dom.notice.hidden = true;
  }
}

function setupNoticeHandlers() {
  if (!dom.notice) {
    return;
  }
  dom.noticeClose.addEventListener("click", hideNotice);
  dom.notice.addEventListener("click", (event) => {
    if (event.target === dom.notice) {
      hideNotice();
    }
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !dom.notice.hidden) {
      hideNotice();
    }
  });
}

function connectEvents() {
  const source = new EventSource("api/events");
  eventSource = source;

  source.addEventListener("snapshot", (event) => {
    const payload = JSON.parse(event.data);
    showOverlay(false);
    applyAllStates(payload.states || {});
    if (payload.version && payload.version !== state.version) {
      reloadLayout();
    }
    refreshPageFacts();
  });

  source.addEventListener("state", (event) => {
    const payload = JSON.parse(event.data);
    clearOptimistic(payload.id);
    applyState(payload.id, payload.state);
  });

  source.addEventListener("layout", () => {
    reloadLayout();
  });

  source.addEventListener("settings", (event) => {
    try {
      state.settings = JSON.parse(event.data);
    } catch (error) {
      return;
    }
    syncFlavorPet();
    refreshControlLabels();
  });

  source.onopen = () => showOverlay(false);

  source.onerror = () => {
    showOverlay(true, "disconnected, retrying…");
    if (source.readyState === EventSource.CLOSED && !state.unpaired) {
      setTimeout(connectEvents, RECONNECT_DELAY_MS);
    }
  };
}

function setupVisibilityHandling() {
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState !== "visible") {
      return;
    }
    refreshPageFacts();
    if (state.unpaired) {
      reloadLayout().then(() => {
        if (!state.unpaired) {
          connectEvents();
        }
      });
    } else if (!eventSource || eventSource.readyState === EventSource.CLOSED) {
      connectEvents();
    }
  });
}

async function reloadLayout() {
  try {
    await loadLayout();
    armPageSettle();
    await refreshStates();
    await refreshPageFacts();
  } catch (error) {
    reportBootError(error);
  }
}

function reportBootError(error) {
  if (state.unpaired) {
    showOverlay(true, UNPAIRED_MESSAGE);
    return;
  }
  dom.bootErrorMessage.textContent = `could not load layout (${error.message})`;
  dom.bootError.hidden = false;
}

function setupWakeLock() {
  if (!("wakeLock" in navigator)) {
    return;
  }
  let sentinel = null;
  const request = async () => {
    if (document.visibilityState !== "visible") {
      return;
    }
    try {
      sentinel = await navigator.wakeLock.request("screen");
      sentinel.addEventListener("release", () => {
        sentinel = null;
      });
    } catch (error) {
      /* denied or unsupported: stay silent */
    }
  };
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && !sentinel) {
      request();
    }
  });
  request();
}

function registerServiceWorker() {
  if (!("serviceWorker" in navigator)) {
    return;
  }
  navigator.serviceWorker.register("sw.js").catch(() => {});
}

function setupResizeHandler() {
  let previous = isLandscapeViewport();
  window.addEventListener("resize", () => {
    const now = isLandscapeViewport();
    if (now !== previous) {
      previous = now;
      applyFlavorSettings();
      if (state.layout) {
        renderPage();
      }
    }
  });
}

async function refreshStates() {
  try {
    applyAllStates(await fetchJson("api/state"));
  } catch (error) {
    /* the SSE snapshot will correct anything missed here */
  }
}

async function boot() {
  setupResizeHandler();
  setupWakeLock();
  setupNoticeHandlers();
  registerServiceWorker();
  installSettingsGesture();
  setupVisibilityHandling();
  loadFlavorPet();
  try {
    await loadLayout();
  } catch (error) {
    reportBootError(error);
  }
  await refreshStates();
  await refreshPageFacts();
  connectEvents();
}

boot();
