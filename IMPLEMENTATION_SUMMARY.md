# Theme implementation notes

The Mini App currently has three selectable palettes: `ocean`, `forest`, and `classic`.

- Theme tokens live in `:root.palette-ocean`, `:root.palette-forest`, and `:root.palette-classic` in `static/style.css`.
- `setTheme()` and `initTheme()` in `static/common.js` validate and apply the theme on the document root.
- The selected value is saved in `localStorage` as `sb_theme`.
- The settings overlay contains the theme controls; the game screens do not own separate theme selectors.

For the current palette names, selectors, and representative color values, see [THEMES.md](THEMES.md). That file is the maintained reference; this note intentionally avoids duplicating every token.
