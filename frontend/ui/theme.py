"""The one style helper of the app: spacing, button colours, cards, gentle fades, right-to-left text and the
light / dark switch in the top bar.

Colours live only in .streamlit/config.toml ([theme.light] and [theme.dark]). The few colours used here are read
from there and written as CSS light-dark(light, dark): Streamlit marks its app area as light or dark, so the
browser picks the right one at once when the theme changes. Movement is switched off for people who ask their
device for reduced motion.

The top bar holds Streamlit's own menu (⋮). Python cannot place widgets in that bar, so a small script adds three
buttons (Light, Dark, Device) beside the menu. Each one presses the matching theme choice inside Streamlit's menu
while the menu is kept invisible, so the switch is Streamlit's own: instant, remembered by the browser, and the
signed-in session is kept. If the script cannot find the menu, the buttons are simply not added and the theme
choice stays in the ⋮ menu.
"""

import streamlit as st

RTL_CLASS = "clinic-rtl"
CARD_KEY_PREFIX = "st-key-clinic-card-"  # Streamlit gives a keyed container the class "st-key-<key>"
TAB_ACTION_KEY = "clinic-tab-action"
PAGER_KEY = "clinic-pager"
AUDIT_TABLE_KEY = "clinic-audit-table"
STYLE_HOLDER_KEY = "clinic-style"
FALLBACK_BUTTON_COLOUR = "rgba(127, 127, 127, 0.16)"

THEME_BAR_SCRIPT = """
<script>
(() => {
  if (window.clinicThemeBar) return;  // once per browser tab
  window.clinicThemeBar = true;

  const BAR_ID = "clinic-theme-bar";
  const MENU = '[data-testid="stMainMenu"]';
  const MENU_BUTTON = '[data-testid="stMainMenuButton"]';
  const MENU_POPOVER = '[data-testid="stMainMenuPopover"]';
  const CHECKED_CHOICE = '[data-testid^="stMainMenuItem-theme-"][aria-checked="true"]';
  // Icons are built with DOM calls: Streamlit's HTML cleaner drops a script whose text holds markup
  const SVG = "http://www.w3.org/2000/svg";
  const ICONS = {
    Light: [["circle", { cx: 12, cy: 12, r: 4 }],
            ["path", { d: "M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" }]],
    Dark: [["path", { d: "M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z" }]],
    System: [["circle", { cx: 12, cy: 12, r: 9 }], ["path", { d: "M12 3a9 9 0 0 1 0 18z", fill: "currentColor" }]],
  };

  function makeIcon(choice) {
    const icon = document.createElementNS(SVG, "svg");
    icon.setAttribute("viewBox", "0 0 24 24");
    icon.setAttribute("aria-hidden", "true");
    ICONS[choice].forEach(([tag, attributes]) => {
      const shape = document.createElementNS(SVG, tag);
      Object.entries(attributes).forEach(([name, value]) => shape.setAttribute(name, String(value)));
      icon.appendChild(shape);
    });
    return icon;
  }
  const CHOICES = [["Light", "Light theme"], ["Dark", "Dark theme"], ["System", "Same as this device"]];
  const pause = (ms) => new Promise((done) => setTimeout(done, ms));

  async function waitUntil(test, tries = 40) {
    for (let i = 0; i < tries; i += 1) {
      const found = test();
      if (found) return found;
      await pause(25);
    }
    return null;
  }

  async function withHiddenMenu(action) {
    const button = document.querySelector(MENU_BUTTON);
    if (!button) return null;
    document.body.classList.add("clinic-menu-hidden");
    try {
      if (button.getAttribute("aria-expanded") !== "true") button.click();
      const popover = await waitUntil(() => document.querySelector(MENU_POPOVER));
      const result = popover ? action(popover) : null;
      if (document.querySelector(MENU_POPOVER)) button.click();
      await waitUntil(() => !document.querySelector(MENU_POPOVER));
      button.blur();
      return result;
    } finally {
      document.body.classList.remove("clinic-menu-hidden");
    }
  }

  function markChosen(choice) {
    document.querySelectorAll(`#${BAR_ID} button`).forEach((button) => {
      button.setAttribute("aria-pressed", String(button.dataset.choice === choice));
    });
  }

  function readChoice(popover) {
    const item = popover.querySelector(CHECKED_CHOICE);
    return item ? item.dataset.testid.replace("stMainMenuItem-theme-", "") : null;
  }

  async function choose(choice) {
    const done = await withHiddenMenu((popover) => {
      const item = popover.querySelector(`[data-testid="stMainMenuItem-theme-${choice}"]`);
      if (item) item.click();
      return Boolean(item);
    });
    if (done) markChosen(choice);
  }

  function makeButton([choice, label]) {
    const button = document.createElement("button");
    button.type = "button";
    button.dataset.choice = choice;
    button.title = label;
    button.setAttribute("aria-label", label);
    button.appendChild(makeIcon(choice));
    button.addEventListener("click", () => choose(choice));
    return button;
  }

  async function addBar() {
    const menu = document.querySelector(MENU);
    if (!menu || document.getElementById(BAR_ID)) return;
    const bar = document.createElement("div");
    bar.id = BAR_ID;
    bar.setAttribute("role", "group");
    bar.setAttribute("aria-label", "Theme");
    CHOICES.forEach((choice) => bar.appendChild(makeButton(choice)));
    menu.parentElement.insertBefore(bar, menu);
    document.body.classList.add("clinic-theme-bar-ready");
    markChosen(await withHiddenMenu(readChoice));
  }

  // Pop-ups and menus are drawn outside Streamlit's app area, which is the part marked light or dark. Copying
  // that mark to the whole page lets their colours follow the theme too.
  function shareColourScheme() {
    const app = document.querySelector('[data-testid="stApp"]');
    const scheme = app ? getComputedStyle(app).colorScheme : "";
    if (scheme && document.documentElement.style.colorScheme !== scheme) {
      document.documentElement.style.colorScheme = scheme;
    }
  }

  new MutationObserver(() => {
    if (!document.getElementById(BAR_ID)) addBar();
    shareColourScheme();
  }).observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ["class"] });
  addBar();
  shareColourScheme();
})();
</script>
"""


def palette_colour(theme: str, name: str) -> str | None:
    """One colour from config.toml, for example palette_colour("dark", "violetBackgroundColor")."""
    return st.get_option(f"theme.{theme}.{name}")


def light_dark(name: str, fallback: str) -> str:
    """The CSS value that shows the light palette's colour in light mode and the dark one in dark mode."""
    light, dark = palette_colour("light", name), palette_colour("dark", name)
    if not light or not dark:
        return fallback
    return f"light-dark({light}, {dark})"


def primary_text_colour() -> str:
    """Text on main buttons: white on the light theme's deep indigo, the dark page colour on the dark theme's light
    lavender (white there is too faint)."""
    dark_page = palette_colour("dark", "backgroundColor")
    return f"light-dark(#FFFFFF, {dark_page})" if dark_page else "inherit"


def clinic_css() -> str:
    button_colour = light_dark("violetBackgroundColor", FALLBACK_BUTTON_COLOUR)
    return f"""
<style>
@keyframes clinic-fade-in {{
  from {{ opacity: 0; transform: translateY(4px); }}
  to   {{ opacity: 1; transform: none; }}
}}

/* Soft fade for content as it appears */
[data-testid="stMainBlockContainer"] > div,
[data-testid="stChatMessage"],
[data-testid="stAlert"],
[data-testid="stExpander"],
[data-testid="stDialog"] [role="dialog"] {{
  animation: clinic-fade-in 0.28s ease-out both;
}}

/* Larger, easier buttons */
[data-testid="stButton"] button,
[data-testid="stFormSubmitButton"] button,
[data-testid="stPopoverButton"],
[data-testid="stLinkButton"] a,
[data-testid="stDownloadButton"] button {{
  min-height: 2.9rem;
  padding: 0.45rem 1.25rem;
  font-size: 1.02rem;
  font-weight: 600;
  transition: transform 0.15s ease, filter 0.15s ease;
}}
[data-testid="stButton"] button:hover,
[data-testid="stFormSubmitButton"] button:hover,
[data-testid="stPopoverButton"]:hover,
[data-testid="stLinkButton"] a:hover {{
  transform: translateY(-1px);
}}

/* Everyday (non-primary) buttons get the palette's soft violet, so they never melt into the page:
   light lavender on the light theme, a lighter indigo on the dark one. */
[data-testid="stBaseButton-secondary"],
[data-testid="stBaseButton-secondaryFormSubmit"],
[data-testid="stPopoverButton"] {{
  background: {FALLBACK_BUTTON_COLOUR};
  background: {button_colour};
}}
[data-testid="stBaseButton-secondary"]:hover,
[data-testid="stBaseButton-secondaryFormSubmit"]:hover,
[data-testid="stPopoverButton"]:hover {{
  filter: brightness(1.08);
}}

/* Main buttons: readable text on the primary colour in both themes; white once hover darkens the button */
[data-testid="stBaseButton-primary"],
[data-testid="stBaseButton-primaryFormSubmit"],
[data-testid="stBaseLinkButton-primary"] {{
  color: {primary_text_colour()};
}}
[data-testid="stBaseButton-primary"]:hover,
[data-testid="stBaseButton-primaryFormSubmit"]:hover,
[data-testid="stBaseLinkButton-primary"]:hover {{
  color: #FFFFFF;
}}

/* The ⋮ menu: no "Made with Streamlit" line */
[data-testid="stMainMenuPopover"] div:has(> div > .stMenuVersionCopyButton) {{ display: none; }}

/* Room under the fixed top bar (3.75rem tall) plus a small gap, and no extra space above the page title */
[data-testid="stMainBlockContainer"] {{ padding-top: 4.5rem; padding-bottom: 1.25rem; }}
[data-testid="stMainBlockContainer"] h1 {{ padding-top: 0; }}

/* Comfortable reading */
[data-testid="stMarkdownContainer"] p {{ line-height: 1.6; }}
[data-testid="stChatMessage"] p {{ font-size: 1.05rem; }}
textarea, input {{ font-size: 1.02rem !important; }}

/* Typing hints ("Press Enter to submit form", "17/254") sit under the box instead of over the typed text.
   Streamlit pins them to the bottom of the input block; room below the box makes them land there, and the
   room is kept always, so nothing jumps when the hint appears. */
[data-testid="stTextInput"] {{
  position: relative;
  padding-bottom: 1.4rem;
}}
[data-testid="stTextInput"] > div:has(> [data-testid="InputInstructions"]) {{
  display: block;
  top: auto;
  bottom: 0;
  left: 0;
  right: 0 !important;  /* Streamlit leaves room for the eye icon of a password box; the hint sits under it */
  height: auto;
  text-align: right;
}}
[data-testid="stTextInput"] [data-testid="InputInstructions"] {{
  font-size: 0.78rem;
  line-height: 1;
}}

/* A button placed just before a row of tabs sits at the right end of that row */
div:has(> .st-key-{TAB_ACTION_KEY}) {{ position: relative; }}
.st-key-{TAB_ACTION_KEY} {{
  position: absolute;
  right: 0;
  z-index: 2;
  width: auto !important;
}}
@media (max-width: 640px) {{
  .st-key-{TAB_ACTION_KEY} {{ position: static; }}
}}

/* Text-only buttons (Refresh, Newer / Older): no background or border, a soft colour that changes on hover */
[data-testid="stBaseButton-tertiary"] {{
  opacity: 0.75;
  transition: opacity 0.15s ease, color 0.15s ease;
}}
[data-testid="stBaseButton-tertiary"]:hover:not(:disabled) {{ opacity: 1; }}
[data-testid="stBaseButton-tertiary"]:disabled {{ opacity: 0.3; }}
.st-key-{PAGER_KEY} [data-testid="stBaseButton-tertiary"] p {{ font-size: 1.15rem; }}

/* Urdu script: right to left, a little larger and more spaced */
.{RTL_CLASS} {{
  direction: rtl;
  text-align: right;
  font-size: 1.15rem;
  line-height: 2.1;
}}

/* Cards: a surface a little different from the page in both themes. Mixing in a small share of the text
   colour makes it slightly lighter on a dark page and slightly darker on a light one. The first background
   line is for browsers without color-mix(). */
[class*="{CARD_KEY_PREFIX}"] {{
  background: rgba(127, 127, 127, 0.08);
  background: color-mix(in srgb, currentColor 7%, transparent);
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.06), 0 8px 24px rgba(0, 0, 0, 0.10);
  padding: 1rem 1.5rem !important;
  gap: 0.6rem;
}}
[class*="{CARD_KEY_PREFIX}"] [data-testid="stForm"] [data-testid="stVerticalBlock"] {{ gap: 0.6rem; }}
[class*="{CARD_KEY_PREFIX}"] [data-testid="stTextInput"] {{ padding-bottom: 1.25rem; }}
[class*="{CARD_KEY_PREFIX}"] h3 {{ padding-top: 0; }}

/* Striped table: every other row has the card surface colour */
.st-key-{AUDIT_TABLE_KEY} tbody tr:nth-child(even) {{
  background: rgba(127, 127, 127, 0.08);
  background: color-mix(in srgb, currentColor 7%, transparent);
}}

/* A thinner gap around dividers */
[data-testid="stMainBlockContainer"] hr {{ margin: 0.5rem 0; }}

/* Light / Dark / Device buttons in the top bar */
#clinic-theme-bar {{
  display: flex;
  gap: 0.15rem;
  align-items: center;
  margin-right: 0.5rem;
  padding: 0.15rem;
  border-radius: 999px;
  background: color-mix(in srgb, currentColor 8%, transparent);
}}
#clinic-theme-bar button {{
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 2rem;
  height: 2rem;
  padding: 0;
  border: none;
  border-radius: 999px;
  background: transparent;
  color: inherit;
  cursor: pointer;
  opacity: 0.7;
  transition: background 0.15s ease, opacity 0.15s ease;
}}
#clinic-theme-bar button:hover {{ opacity: 1; }}
#clinic-theme-bar button[aria-pressed="true"] {{
  opacity: 1;
  background: {button_colour};
}}
#clinic-theme-bar svg {{
  width: 1.1rem;
  height: 1.1rem;
  fill: none;
  stroke: currentColor;
  stroke-width: 2;
  stroke-linecap: round;
  stroke-linejoin: round;
}}
/* Once the top-bar buttons exist, the ⋮ menu keeps only Print and Record screen */
.clinic-theme-bar-ready [data-testid="stThemeSwitcher"],
.clinic-theme-bar-ready [data-testid="stMainMenuDivider"]:has(+ [data-testid="stThemeSwitcher"]),
.clinic-theme-bar-ready [data-testid="stThemeSwitcher"] + [data-testid="stMainMenuDivider"] {{
  display: none;
}}
.clinic-menu-hidden [data-testid="stMainMenuPopover"] {{ visibility: hidden !important; }}

/* The holder of this style block and script takes no room on the page (its layout wrapper would still take a
   gap in the column, so it is hidden too) */
.st-key-{STYLE_HOLDER_KEY},
[data-testid="stLayoutWrapper"]:has(.st-key-{STYLE_HOLDER_KEY}) {{ display: none; }}

@media (prefers-reduced-motion: reduce) {{
  * {{ animation: none !important; transition: none !important; }}
}}
</style>
"""


def apply_theme() -> None:
    """Add the clinic style and the top-bar theme buttons to the page. The script is our own fixed text (no
    user data), which is why it may run."""
    with st.container(key=STYLE_HOLDER_KEY):
        st.html(clinic_css() + THEME_BAR_SCRIPT, unsafe_allow_javascript=True)
