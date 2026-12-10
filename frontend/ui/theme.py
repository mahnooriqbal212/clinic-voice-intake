"""The one CSS helper of the app: spacing, larger buttons, gentle fades and right-to-left text.

Colours live only in .streamlit/config.toml ([theme.light] and [theme.dark]). This CSS sets no colour at all, so
both themes stay correct and the palette changes in one place. Movement is switched off for people who ask their
device for reduced motion.
"""

import streamlit as st

RTL_CLASS = "clinic-rtl"
CARD_KEY_PREFIX = "st-key-clinic-card-"  # Streamlit gives a keyed container the class "st-key-<key>"

CLINIC_CSS = f"""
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
[data-testid="stLinkButton"] a,
[data-testid="stDownloadButton"] button {{
  min-height: 2.9rem;
  padding: 0.45rem 1.25rem;
  font-size: 1.02rem;
  font-weight: 600;
  transition: transform 0.15s ease, box-shadow 0.15s ease;
}}
[data-testid="stButton"] button:hover,
[data-testid="stFormSubmitButton"] button:hover,
[data-testid="stLinkButton"] a:hover {{
  transform: translateY(-1px);
}}

/* Comfortable reading */
[data-testid="stMainBlockContainer"] {{ padding-top: 2.5rem; }}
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
  text-align: right;
}}

/* Urdu script: right to left, a little larger and more spaced */
.{RTL_CLASS} {{
  direction: rtl;
  text-align: right;
  font-size: 1.15rem;
  line-height: 2.1;
}}

/* Cards: a surface a little different from the page in both themes. Mixing in a small share of the text
   colour makes it slightly lighter on a dark page and slightly darker on a light one, so the colours still come
   from config.toml. The first background line is for browsers without color-mix(). */
[class*="{CARD_KEY_PREFIX}"] {{
  background: rgba(127, 127, 127, 0.08);
  background: color-mix(in srgb, currentColor 7%, transparent);
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.06), 0 8px 24px rgba(0, 0, 0, 0.10);
  padding: 1.5rem 1.75rem !important;
  gap: 0.9rem;
}}

@media (prefers-reduced-motion: reduce) {{
  * {{ animation: none !important; transition: none !important; }}
}}
</style>
"""


def apply_theme() -> None:
    """Add the clinic CSS to the page (a style-only block takes no space on the page)."""
    st.html(CLINIC_CSS)
