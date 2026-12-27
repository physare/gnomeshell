# GnomeShell's design

## Feel

A 3D workshop tool: the model is the brightest thing on a dark screen, and the tools sit quietly around it. Gold means "press here" or "this is on", nothing else.

## Colors

Every color is a variable at the top of `web/app.css`. Never write a color anywhere else in the CSS.

| Role | Variable | Value | Where |
|---|---|---|---|
| Ground, bar, panel, card | `--ground` `--bar` `--panel` `--card` | #121416 to #22262a | Dark to light, one step for each layer |
| Fields | `--field` `--field-line` | #2a2e32, #393e43 | Everything typed in or picked from |
| Words | `--text` `--soft` `--muted` `--faint` | #e8e6e1 to #8c9398 | Main words, labels, notes, small counts |
| **Accent** | `--latex` | #e3a33c | The filled button, what is on, focus |
| Accent, chosen | `--gold-soft` `--gold-ink` | #3a2f1c, #f0b85a | The fill and words of a chosen pill, tab or row |
| Good | `--ok` family | #7cc2b4 | A finished build, a clean piece |
| Take care | `--warn` family | #f0b070 | A note to read before going on |
| Wrong | `--bad` family | #e5674a | Overhang, an error, a delete that cannot be undone |
| In the 3D view | `--shell` `--piece-2` `--piece-3` `--piece-4` `--plan` `--seam` `--pour` `--gap` | | What a thing is, the same in the view and in the scene list |

## Type

Inter, bundled in `web/vendor/fonts`, in 400 and 500. No second font: numbers use Inter with even-width digits. 13 px for controls, 11 px capitals for section titles, 15 to 16 px for the main button and dialog titles, 28 px for the overhang figure. Fields are 16 px on a phone, so the browser does not zoom in.

## Shapes and components

Shared controls are drawn by `web/ui.js` and `web/ui.css`. Write plain HTML and they dress it, also when it is added later.

| What | How |
|---|---|
| Drop-down list | A plain `<select>`. It gets the app's own list, with a search box from 11 options. Never show the browser's list. |
| Slider | `<input type="range">` |
| Check box | `<label class="check"><input type="checkbox"> Words</label>` |
| Choices | `.pills` (as wide as their words) or `.seg` (equal cells): separate pills with a gap, the chosen one in gold |
| Explanation | `<span class="help" tabindex="0" role="button" aria-label="Help" data-tip="...">?</span>`. No explaining line under a title. |
| Buttons | `.btn`; `.primary` for the one main action on a screen; `.slice-go` for the main action inside a panel; `.quiet`; `.danger` for a delete that cannot be undone |
| Question first | `await askFirst({ title, text, yes, danger })`. Never `confirm()`. |
| A list that grows | `longList(box, rows, { few, search, noun })`: a search box, the first few rows and "Show all N" |
| Photos | `readPhoto(file)` makes one upright and small, `viewPhotos(urls, at, title)` shows them large (`web/photos.js`) |
| Dates | `dayText(time, true)` |
| Menu | `openMenu(x, y, items)`: one lit row, for the mouse and the arrow keys together |
| Build files | `fileList(id, files, name)`: a press opens the file |

Corners: 6 px fields, 10 px panels, 14 px dialogs, round pills.

## Layout

- **Computer:** menus and tools along the top, tools over the view, the scene list and the panel on the right, a status bar below. The scene list folds; keep notes above a tab to one line, so the tab itself has the room.
- **Phone or a window under 760 px:** the view on top, the panel under it, one page that scrolls, and the build buttons at the bottom. Everything pressed is at least 44 px.

## Motion

Under 150 ms: a press dips, a list or dialog appears, a thumb grows. None of it when the device asks for less motion.

## Logo and icons

`web/logo.png`, `web/icon.png` and `gnomeshell.ico`. Interface icons are 24 px outlines, 1.8 thick, in `currentColor`, in `web/index.html` and `OL_ICON` in `web/app.js`. The search boxes have no icon, by Nick's choice (December 27, 2026).

## Never

- A browser's own list, check box, slider or question box.
- Options joined in one bordered box.
- A color for decoration in the panel. Color there says good, take care, wrong or on.
- Contractions, slang, em dashes or British spelling in anything on screen.
