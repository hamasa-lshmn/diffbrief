# diffbrief design system

Read this before changing the site's UI. Do not introduce a new direction; extend this one. English only. Values below come from `docs/index.html` as of this commit.

## Concept

A proof sheet with red-pencil marks: the diff is read once, and the places to look first are circled.

Theme: light.

## Color tokens

| Token | Value | Role |
|---|---|---|
| `--paper` | `#f3efe4` | page background |
| `--card` | `#fbf8f0` | card and panel surface |
| `--ink` | `#1c1b18` | body text |
| `--mut` | `#5b574c` | secondary text (AA on bg) |
| `--line` | `#d8d1bf` | borders and dividers |
| `--pencil` | `#c8341b` | annotation and high severity |
| `--hl` | `#f5d547` | highlight |
| `--ok` | `#2e6b3b` | success |

Contrast: every text node on the page is checked against WCAG AA (4.5:1, 3:1 for large text) with a script in the repo owner's QA harness. Keep it passing when you change a color.

## Type

| Token | Stack | Role |
|---|---|---|
| `--serif` | `'Instrument Serif',Georgia,'Times New Roman',serif` | display serif |
| `--mono` | `'DM Mono',ui-monospace,SFMono-Regular,Menlo,monospace` | monospace |
| `--sans` | `'Figtree',system-ui,sans-serif` | UI sans |

Font sizes in use: `1.15rem`, `.75rem`, `.96rem`.

## Spacing, radius, elevation

- Spacing values in use: `4px`, `6px`, `8px`, `10px`, `12px`, `14px`, `18px`, `20px`, `22px`, `26px`, `28px`, `36px`. Prefer these; do not add new ones.
- Radius: `--r` (n/a). Use the token, not literals.
- Elevation: `4px 4px 0 var(--pencil)`, `5px 5px 0 var(--ink)`, `8px 8px 0 var(--ink)`

## Motion

- Durations in use: `.08s`, `.16s`, `.24s`, `.25s`, `.2s`, `.32s`, `.55s`, `.8s`, `.9s`, `1s`.
- Curves: `cubic-bezier(.16,1,.3,1)`, `cubic-bezier(.22,1.36,.32,1)`.
- Every animation sits behind `prefers-reduced-motion: reduce`, which turns animation and transition off.
- Motion shows state or order. It is never decoration.

## Components and states

- Button `.btn` (filled) and `.btn.alt` (outline): min height 44px, visible `:focus-visible` outline (2px accent), hover and active states.
- Card `.card`, warning card `.card.warn` (left border in `--warn`).
- Language toggle `.langtoggle` with `aria-pressed`.
- Code block `pre`: always LTR, monospace.
- Status words use `.ok b` and `.no b` colors (AA checked).

## RTL rules

- The language toggle sets `dir` and `lang` on `<html>`. Arabic text uses the `--arabic` font and line-height 1.75.
- Use logical CSS (`margin-inline`, `inset-inline-start`, `text-align:start`). No `left` or `right` for layout.
- Letter-spacing is 0 and text-transform none in Arabic.
- Code, terminal output and demo panels stay LTR (`direction:ltr`). Install and demo output stay English.
- Arabic is Egyptian-leaning plain language. Brand names and commands stay Latin.

## Microcopy voice

Plain, specific, honest about limits. Say what it does and what it does not. No hype, no invented numbers.

Examples from the site:

1. git diff in, review brief out
2. See a real report
3. removed strip_ansi is still referenced in 5 files
4. It says "in this diff", never "untested".
5. Offline. No API key. No model.

## Do / Don't

| Do | Don't |
|---|---|
| Mark what to look at first | Mark everything |
| Say "in this diff" | Say "untested" |
| Show real output with the repo name | Show invented numbers |
| Red only for pencil marks | Use red for decoration |
| Keep one serif display face | Mix a second display face |

## Known hard-coded values (should become tokens)

These literal colors appear in the CSS outside `:root`: `#fff7d1`.
Also: status colors in `.ok b` and `.no b`, and several literal pixel sizes in component CSS. Move them into tokens next time that block is touched.
