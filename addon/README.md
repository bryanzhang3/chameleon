# CHAMELEON Viewer — Adobe Express add-on (stage one)

A minimal Express add-on that takes a CHAMELEON engine output JSON
(`{"canvas": {...}, "elements": [...]}`, schema v0.9) and places its elements on a **new Express
page at the output canvas size**. If you give it a task file (`{source, target_canvas}`), it shows
the **source** design. It does not resize anything; run the engine for that.

```
addon/
  src/                      <- the add-on (no build step; the CLI copies src/ to dist/)
    manifest.json           manifest v2: one panel + documentSandbox
    index.html              panel UI
    ui/index.js             UI iframe: file inputs, summary, calls the sandbox
    ui/core.js              pure logic (parse/validate, colors, z-order, fit, draw commands)
    sandbox/code.js         document sandbox: runs the draw commands with express-document-sdk
  test/
    preview.html            draws core.js commands with a plain <canvas> (no Express)
    mocks/                  mock addOnUISdk / add-on-sdk-document-sandbox / express-document-sdk
    run-playwright.mjs      Playwright checks + screenshots -> test/out/
```

## How it works

1. **UI iframe** (`ui/index.js`): you pick the JSON and the asset PNGs. `core.js` parses the file,
   sorts elements by `z_index` (stable), and turns each element into a plain "draw command"
   with all geometry worked out: image letterbox and crop rects, rotation pivot, unit colors.
2. It sends `{canvas, commands, images: {asset: Blob}, fontNames}` to the sandbox through
   `runtime.apiProxy("documentSandbox")`.
3. **Document sandbox** (`sandbox/code.js`, exposed through `runtime.exposeApi`) does the following:
   - Calls `editor.documentRoot.pages.addPage({width, height})`.
   - Loads bitmaps (`editor.loadBitmapImage`) and fonts (`fonts.fromPostscriptName`) inside
     `editor.keepContentActiveDuringAsync(page, asyncLambda, afterAsyncCallback)`.
   - In the callback, appends nodes to `page.artboards.first` in z order.

| Element | Express node |
|---|---|
| shape `rectangle` | `createRectangle()`, `width/height`, `setUniformCornerRadius`, `fill = makeColorFill(...)` |
| shape `ellipse` | `createEllipse()`, `rx/ry` |
| shape `line` | `createLine()`, `setEndPoints(...)` as a horizontal line through the box middle (same as the renderer), `stroke = makeStroke(...)` |
| image | `createImageContainer(bitmap, {initialSize})` at the `contain` letterbox size. For `cover`, the image is sized to cover the box and its `maskShape` is shrunk to the box (centre crop) |
| image, asset not loaded | grey rectangle with a dark-red outline, like the renderer's placeholder |
| text | `createText(content)`, `layout = {type: autoHeight, width}`, `textAlignment`, and `fullContent.applyCharacterStyles({fontSize, color, letterSpacing, font})`. `style_runs` colors are applied per range |

Common to all elements:

- Position: the node's visual top-left goes to `(x, y)` via `setPositionInParent(point, topLeftLocal)`.
- Rotation: `setRotationInParent(deg, pivot)` about the element box centre. Clockwise, as in the schema.
- Opacity: `node.opacity`. A fill's rgba alpha stays in the fill color, so the two multiply as in the renderer.

## Running it in Express

Prerequisites: Node 18+ and an Adobe Express account.

1. **Enable add-on development** in Express: open the Settings menu (avatar, then Settings) and
   turn on **Add-on Development**. The first time, you may need to accept the developer terms.
2. Install dependencies and a local HTTPS certificate, once:
   ```bash
   cd addon
   npm install
   npx ccweb-add-on-ssl setup --hostname localhost
   ```
3. Start the dev server. It copies `src/` to `dist/` and serves it on `https://localhost:5241`:
   ```bash
   npm run start           # = ccweb-add-on-scripts start
   ```
   (Older docs say `npx @adobe/ccweb-add-on-cli start`. The current CLI is
   `@adobe/ccweb-add-on-scripts`, which is what `npm run start` calls.)
4. In Express, open or create a design, then go to **Add-ons → Your add-ons → Add-on testing**.
   Connect to `https://localhost:5241` and open **CHAMELEON Viewer**.
5. In the panel:
   - Pick `output/<task>_output.json`.
   - Pick the PNGs in `brand_kit/assets/`, either with "Choose Files" (multi-select) or with
     the folder picker.
   - Check the summary list, then press **Place on new page**.

   A new page with the output canvas size is added, and the viewport switches to it.

`npm run package` builds a zip for upload (`ccweb-add-on-scripts package`). The CLI commands
ask for analytics consent the first time. Pass `--analytics off` to skip the prompt.

## Limitations (stage one)

- **Fonts.** The add-on asks Express for the fonts behind the brand families: Solstice Serif is Lora
  and Solstice Sans is Poppins (`brand_kit/README.md`). It looks them up with
  `fonts.fromPostscriptName("Lora-Bold")`, `"Poppins-Regular"` and so on. If Express doesn't
  return the font, or it isn't `availableForEditing`, the text keeps the Express default font
  (Source Sans 3), and a warning lists the font. Bold and italic come only from that font
  lookup. With the default font, every weight renders regular.
- **Text metrics differ** from cr-renderer. Express wraps text with its own font metrics and
  `fontSize` is in points, so line breaks and heights can differ a little. Text is top-aligned
  at `(x, y)`, like the renderer. `line_height` other than 1.2 is mapped to
  `lineSpacing = line_height / 1.2`, which is an approximation.
- **`fit: "fill"`** (stretch) is shown as `contain`, because Express images keep their aspect ratio.
- **`cover` cropping** goes through `MediaContainerNode.maskShape`. If that API rejects the
  change, the image is still placed centred on the box but uncropped, and a warning says so.
- **Stroke** on rectangles and ellipses is applied when `stroke_color` and `stroke_width > 0`
  are set. The cr-renderer ignores it, so the two can differ.
- Grouping (`group_id`) is not turned into Express groups. Nodes are placed flat, in z order.
- One page per click. Placing twice adds two pages.
- Unknown fields are ignored. The viewer only reads the design.

## API uncertainties (all guarded)

Everything was checked against `@adobe/ccweb-add-on-sdk-types@1.40.0`
(`express-document-sdk.d.ts`) and the official `javascript-with-document-sandbox` template in
`@adobe/create-ccweb-add-on@3.11.0`. The manifest passes `@adobe/ccweb-add-on-manifest`
validation. The following parts were not run inside real Express, so each call is wrapped:
on failure it logs a warning (shown in the panel as "Express: …") instead of throwing.

- `maskShape` resizing and positioning for `cover` crops.
- `fonts.fromPostscriptName` names for Lora and Poppins in Express's font catalogue.
- `applyParagraphStyles({lineSpacing})` and the `letterSpacing` unit (1/1000 em, converted from px).
- `keepContentActiveDuringAsync` is the current API. If a build only has the older
  `queueAsyncEdit`, the code falls back to it.
- Text `topLeftLocal` is used for positioning, because the docs warn that a text node's origin
  is not its top-left.

## Tests (no Express needed)

```bash
cd ..                                   # repo root
.venv/bin/python -m engine.main         # writes output/*_output.json
cd addon && npm install && npm test     # = node test/run-playwright.mjs
```

The test script starts a static server at the repo root and does the following:

- **Preview.** Loads `test/preview.html` for every `output/*_output.json` and for one task file.
  It draws the `core.js` commands on a canvas with the brand fonts and checks:
  - one command per element,
  - non-decreasing z,
  - every box equal to the JSON.

  It saves `test/out/preview_<name>.png` and `preview_<name>_overlay.png`. The overlay version
  draws the dashed element boxes with id and z on top. Compare them with `output/<name>.png`.
- **Panel.** Loads the real `src/index.html` with a mocked `addOnUISdk`. An injected import map
  points the real `sandbox/code.js` at `test/mocks/express-document-sdk.js`. The test:
  - loads a task file, then the level-3 output and the 3 assets;
  - checks the summary, including the missing-asset row;
  - clicks **Place on new page**;
  - checks each mock node's kind, top-left, size, crop, rotation pivot, opacity, text and
    font size against the JSON.

  The mock throws on edits made outside the synchronous or `afterAsyncCallback` windows, as
  Express does. Any JS error fails the run. Screenshots: `test/out/ui_empty.png`,
  `ui_loaded.png` and `ui_placed.png`.
