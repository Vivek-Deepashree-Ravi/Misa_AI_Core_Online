# Frontend code guide

| File | Responsibility |
| --- | --- |
| `misa_ai_core/display/web/index.html` | Interface markup, task and schedule dashboard, and script loading |
| `misa_ai_core/display/web/app.js` | Conversation controls, task and schedule actions, Qt bridge signals, and orb animation |
| `misa_ai_core/display/web/style.css` | Fullscreen foundation, orb, chat, controls, dashboards, and responsive styles |
| `misa_ai_core/display/web/hud.js` | Clock/weather DOM, forecast icons, and measured orb placement |
| `misa_ai_core/display/web/hud.css` | Clock/weather appearance and HUD-specific orb layout overrides |

`index.html` loads Qt WebChannel before `app.js`. The Python window in
`misa_ai_core/display/window.py` injects `hud.css` and `hud.js` after the document
loads, then calls `window.misaHud.update(data)` with clock and weather updates.
Keep this loading order when adding frontend assets.

Use four-space indentation, comments above named functions, and section comments
for related styles. Render conversation and weather text through `textContent`
rather than inserting provider content as HTML.

The cleanup consolidates the existing fullscreen overrides and removes unused
settings-menu styles, recording animation rules, and color variables. Existing
element IDs, bridge signal names, and HUD update fields are retained.

Validation used JavaScript syntax checks, a simulated DOM for conversation and
HUD interactions, and static CSS cascade comparisons at representative screen
widths. These checks do not replace visual review in Qt WebEngine.
