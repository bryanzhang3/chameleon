// Pure logic for the CHAMELEON Express viewer. No Express / DOM dependencies, so it runs
// in the add-on UI iframe, in test/preview.html and anywhere else that speaks ES modules.
//
// Pipeline: parseDesignFile(json) -> buildDrawCommands(design, assetSizes) -> commands[]
// The commands are plain objects (numbers, strings, unit colors) so they can cross the
// UI iframe -> document sandbox boundary unchanged; the sandbox just executes them.

export const DEFAULT_LINE_HEIGHT = 1.2;
export const MIN_SIZE = 1;

// Same grey/red the cr-renderer placeholder uses (renderer/converter/assets.py).
export const PLACEHOLDER_FILL = { red: 214 / 255, green: 214 / 255, blue: 214 / 255, alpha: 1 };
export const PLACEHOLDER_STROKE = { red: 150 / 255, green: 40 / 255, blue: 40 / 255, alpha: 1 };

// brand_kit/README.md: Solstice Serif is renamed Lora, Solstice Sans is renamed Poppins.
// Express may or may not offer these PostScript names; the sandbox falls back to the
// default font when a lookup fails.
export const FONT_MAP = {
    "solstice serif": { family: "Lora", regular: "Lora-Regular", bold: "Lora-Bold", italic: "Lora-Italic", boldItalic: "Lora-BoldItalic" },
    "solstice sans": { family: "Poppins", regular: "Poppins-Regular", bold: "Poppins-Bold", italic: "Poppins-Italic", boldItalic: "Poppins-BoldItalic" }
};

export function postscriptNameFor(fontFamily, fontWeight, fontStyle) {
    const entry = FONT_MAP[String(fontFamily || "").trim().toLowerCase()];
    if (!entry) return null;
    const bold = fontWeight === "bold";
    const italic = fontStyle === "italic";
    if (bold && italic) return entry.boldItalic;
    if (bold) return entry.bold;
    if (italic) return entry.italic;
    return entry.regular;
}

const RGBA_RE = /^rgba?\(\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)\s*(?:,\s*([\d.]+)\s*)?\)$/i;
const HEX_RE = /^#([0-9a-f]{3}|[0-9a-f]{6}|[0-9a-f]{8})$/i;

const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));

/**
 * Parse `rgba(r,g,b,a)` / `rgb(r,g,b)` (the schema's format) or `#rgb/#rrggbb/#rrggbbaa`.
 * Returns {r,g,b,a} with r,g,b in 0..255 and a in 0..1, or `fallback` if it doesn't parse.
 */
export function parseColor(value, fallback = null) {
    if (typeof value !== "string") return fallback;
    const s = value.trim();
    let m = RGBA_RE.exec(s);
    if (m) {
        return {
            r: clamp(Number(m[1]), 0, 255),
            g: clamp(Number(m[2]), 0, 255),
            b: clamp(Number(m[3]), 0, 255),
            a: m[4] === undefined ? 1 : clamp(Number(m[4]), 0, 1)
        };
    }
    m = HEX_RE.exec(s);
    if (m) {
        let hex = m[1];
        if (hex.length === 3) hex = hex.split("").map(c => c + c).join("");
        const n = i => parseInt(hex.slice(i, i + 2), 16);
        return { r: n(0), g: n(2), b: n(4), a: hex.length === 8 ? n(6) / 255 : 1 };
    }
    return fallback;
}

/** {r,g,b,a} (0..255, 0..1) -> Express `Color` {red,green,blue,alpha} all 0..1. */
export function toUnitColor(c) {
    return { red: c.r / 255, green: c.g / 255, blue: c.b / 255, alpha: c.a };
}

/** Express unit color -> CSS rgba() string (used by the mock canvas renderer). */
export function unitColorToCss(c) {
    const ch = v => Math.round(v * 255);
    return `rgba(${ch(c.red)},${ch(c.green)},${ch(c.blue)},${c.alpha})`;
}

/** Lower-cased file basename, so "assets/Foo.PNG" and "foo.png" match. */
export function assetKey(name) {
    const base = String(name || "").split(/[\\/]/).pop();
    return base.trim().toLowerCase();
}

const isNum = v => typeof v === "number" && Number.isFinite(v);

/**
 * Accept either an engine output `{canvas, elements}` or a task file `{source, target_canvas}`
 * (for a task we show the source design at its source size). Accepts a parsed object or JSON text.
 * Throws an Error with a readable message on anything that can't be displayed.
 */
export function parseDesignFile(input) {
    let obj = input;
    if (typeof input === "string") {
        try {
            obj = JSON.parse(input);
        } catch (e) {
            throw new Error(`Not valid JSON: ${e.message}`);
        }
    }
    if (!obj || typeof obj !== "object") throw new Error("Expected a JSON object.");

    let kind;
    let design;
    const meta = {};
    if (obj.canvas && Array.isArray(obj.elements)) {
        kind = "output";
        design = obj;
    } else if (obj.source && obj.source.canvas && Array.isArray(obj.source.elements)) {
        kind = "task";
        design = obj.source;
        meta.targetCanvas = obj.target_canvas || null;
        meta.taskId = obj.task_id || null;
    } else {
        throw new Error('Expected {"canvas", "elements"} (engine output) or {"source", "target_canvas"} (task file).');
    }

    const { width, height } = design.canvas || {};
    if (!isNum(width) || !isNum(height) || width <= 0 || height <= 0) {
        throw new Error("canvas.width and canvas.height must be positive numbers.");
    }
    if (design.elements.length === 0) throw new Error("elements is empty.");

    const warnings = validateElements(design);
    if (kind === "task") {
        const t = meta.targetCanvas;
        warnings.unshift(
            `Task file: showing the SOURCE design (${width}x${height})` +
                (t ? `; the target ${t.width}x${t.height} is not applied - run the engine for that.` : ".")
        );
    }
    return { kind, design, meta, warnings };
}

const REQUIRED_BY_TYPE = {
    text: ["content", "font_family", "font_size", "color"],
    image: ["asset_id"],
    shape: ["shape_type", "fill_color"]
};

/** Non-fatal schema checks; returns warning strings. */
export function validateElements(design) {
    const warnings = [];
    const seen = new Set();
    const W = design.canvas.width;
    const H = design.canvas.height;
    design.elements.forEach((el, i) => {
        const label = el && el.id !== undefined ? `"${el.id}"` : `#${i}`;
        if (!el || typeof el !== "object") {
            warnings.push(`Element ${label} is not an object - skipped.`);
            return;
        }
        for (const f of ["id", "type", "x", "y", "width", "height"]) {
            if (el[f] === undefined) warnings.push(`Element ${label} is missing "${f}".`);
        }
        if (el.id !== undefined) {
            if (seen.has(el.id)) warnings.push(`Duplicate id ${label}.`);
            seen.add(el.id);
        }
        const req = REQUIRED_BY_TYPE[el.type];
        if (!req) {
            warnings.push(`Element ${label} has unknown type "${el.type}" - skipped.`);
            return;
        }
        for (const f of req) {
            if (el[f] === undefined) warnings.push(`Element ${label} (${el.type}) is missing "${f}".`);
        }
        if (isNum(el.x) && isNum(el.y) && isNum(el.width) && isNum(el.height)) {
            const tol = 0.5;
            if (el.x < -tol || el.y < -tol || el.x + el.width > W + tol || el.y + el.height > H + tol) {
                warnings.push(`Element ${label} extends past the ${W}x${H} canvas.`);
            }
        }
    });
    return warnings;
}

/** Stable sort by z_index (missing = 0); ties keep input order. Higher paints on top. */
export function sortByZ(elements) {
    return elements
        .map((el, i) => ({ el, i }))
        .sort((a, b) => (zOf(a.el) - zOf(b.el)) || (a.i - b.i))
        .map(x => x.el);
}

function zOf(el) {
    return isNum(el && el.z_index) ? el.z_index : 0;
}

/**
 * Where an image with natural size `natural` lands inside `box` for a given fit.
 * draw = the full (uncropped) image rect, always with the image's aspect ratio
 *        (Express createImageContainer requires initialSize to keep the bitmap aspect).
 * clip = the visible part (== draw for contain; == box for cover).
 * `fill` (stretch) can't be done without non-uniform scaling, so it falls back to contain.
 */
export function fitImage(box, natural, fit = "contain") {
    const nw = Math.max(MIN_SIZE, natural.width);
    const nh = Math.max(MIN_SIZE, natural.height);
    const mode = fit === "cover" ? "cover" : "contain";
    const scale = mode === "cover" ? Math.max(box.w / nw, box.h / nh) : Math.min(box.w / nw, box.h / nh);
    const w = Math.max(MIN_SIZE, nw * scale);
    const h = Math.max(MIN_SIZE, nh * scale);
    const draw = { x: box.x + (box.w - w) / 2, y: box.y + (box.h - h) / 2, w, h };
    const clip = mode === "cover" ? { ...box } : { ...draw };
    return { mode, draw, clip };
}

function boxOf(el) {
    return {
        x: isNum(el.x) ? el.x : 0,
        y: isNum(el.y) ? el.y : 0,
        w: Math.max(MIN_SIZE, isNum(el.width) ? el.width : MIN_SIZE),
        h: Math.max(MIN_SIZE, isNum(el.height) ? el.height : MIN_SIZE)
    };
}

/**
 * Map a design to z-ordered draw commands.
 * @param design {canvas, elements}
 * @param assetSizes Map or plain object: assetKey(asset_id) -> {width, height} of the loaded file.
 *        Assets not present here are drawn as a grey placeholder rectangle.
 * @returns {canvas:{width,height}, commands:[...], warnings:[...]}
 */
export function buildDrawCommands(design, assetSizes = {}) {
    const sizes = assetSizes instanceof Map ? assetSizes : new Map(Object.entries(assetSizes));
    const warnings = [];
    const commands = [];
    const canvas = { width: design.canvas.width, height: design.canvas.height };

    for (const el of sortByZ(design.elements.filter(e => e && typeof e === "object"))) {
        if (!REQUIRED_BY_TYPE[el.type]) continue; // already warned in validateElements
        const box = boxOf(el);
        const base = {
            id: String(el.id),
            elementType: el.type,
            z: zOf(el),
            box,
            rotation: isNum(el.rotation) ? el.rotation : 0,
            opacity: isNum(el.opacity) ? clamp(el.opacity, 0, 1) : 1,
            // Rotation is about the element box centre (schema), whatever shape the node has.
            pivot: { x: box.x + box.w / 2, y: box.y + box.h / 2 }
        };

        if (el.type === "shape") {
            const fill = parseColor(el.fill_color);
            if (!fill) warnings.push(`"${el.id}": unparseable fill_color ${JSON.stringify(el.fill_color)}, using grey.`);
            const fillColor = toUnitColor(fill || { r: 200, g: 200, b: 200, a: 1 });
            const strokeCol = parseColor(el.stroke_color);
            const strokeWidth = isNum(el.stroke_width) ? el.stroke_width : 0;
            const shapeType = el.shape_type || "rectangle";
            if (shapeType === "line") {
                // Same as the renderer: a horizontal line through the box's vertical middle,
                // coloured by stroke_color (or fill_color), at least 1px wide.
                const col = strokeCol || fill || { r: 0, g: 0, b: 0, a: 1 };
                commands.push({
                    ...base,
                    op: "line",
                    x1: box.x,
                    y1: box.y + box.h / 2,
                    x2: box.x + box.w,
                    y2: box.y + box.h / 2,
                    color: toUnitColor({ ...col, a: 1 }),
                    width: Math.max(1, Math.round(strokeWidth || 1))
                });
                continue;
            }
            const stroke = strokeCol && strokeWidth > 0 ? { color: toUnitColor(strokeCol), width: strokeWidth } : null;
            if (shapeType === "ellipse") {
                commands.push({ ...base, op: "ellipse", fill: fillColor, stroke });
            } else {
                if (shapeType !== "rectangle") warnings.push(`"${el.id}": unknown shape_type "${shapeType}", drawn as rectangle.`);
                const r = isNum(el.corner_radius) ? el.corner_radius : 0;
                commands.push({
                    ...base,
                    op: "rect",
                    fill: fillColor,
                    stroke,
                    cornerRadius: clamp(r, 0, Math.min(box.w, box.h) / 2)
                });
            }
            continue;
        }

        if (el.type === "image") {
            const key = assetKey(el.asset_id);
            const natural = sizes.get(key);
            if (!natural) {
                warnings.push(`"${el.id}": asset "${el.asset_id}" not loaded - grey placeholder.`);
                commands.push({
                    ...base,
                    op: "placeholder",
                    assetId: el.asset_id || null,
                    fill: PLACEHOLDER_FILL,
                    stroke: { color: PLACEHOLDER_STROKE, width: Math.max(2, Math.floor(Math.min(box.w, box.h) / 100)) }
                });
                continue;
            }
            const fit = el.fit || "contain";
            if (fit === "fill") warnings.push(`"${el.id}": fit "fill" (stretch) is shown as "contain" in Express.`);
            const placed = fitImage(box, natural, fit);
            commands.push({ ...base, op: "image", asset: key, assetId: el.asset_id, fit, ...placed });
            continue;
        }

        // text
        const col = parseColor(el.color);
        if (!col) warnings.push(`"${el.id}": unparseable color ${JSON.stringify(el.color)}, using black.`);
        const content = typeof el.content === "string" ? el.content : String(el.content ?? "");
        const runs = [];
        if (Array.isArray(el.style_runs)) {
            for (const run of el.style_runs) {
                const rc = parseColor(run && run.color);
                if (!rc || !isNum(run.start) || !isNum(run.end) || run.end <= run.start) continue;
                const start = clamp(run.start, 0, content.length);
                const end = clamp(run.end, start, content.length);
                if (end > start) runs.push({ start, length: end - start, color: toUnitColor(rc) });
            }
        }
        const fontWeight = el.font_weight || "regular";
        const fontStyle = el.font_style || "normal";
        commands.push({
            ...base,
            op: "text",
            content,
            fontFamily: el.font_family || "",
            fontWeight,
            fontStyle,
            postscriptName: postscriptNameFor(el.font_family, fontWeight, fontStyle),
            fontSize: isNum(el.font_size) && el.font_size > 0 ? el.font_size : 16,
            color: toUnitColor(col || { r: 0, g: 0, b: 0, a: 1 }),
            align: ["left", "center", "right"].includes(el.text_align) ? el.text_align : "left",
            lineHeight: isNum(el.line_height) && el.line_height > 0 ? el.line_height : DEFAULT_LINE_HEIGHT,
            letterSpacing: isNum(el.letter_spacing) ? el.letter_spacing : 0,
            runs
        });
    }
    return { canvas, commands, warnings };
}

/** One short line per element for the panel's summary list, in paint order (bottom first). */
export function summarizeCommands(commands) {
    return commands.map(c => {
        let detail;
        switch (c.op) {
            case "text":
                detail = `"${c.content.length > 28 ? c.content.slice(0, 27) + "…" : c.content}" ${c.fontSize}px`;
                break;
            case "image":
                detail = `${c.assetId} (${c.fit})`;
                break;
            case "placeholder":
                detail = `MISSING ${c.assetId}`;
                break;
            case "line":
                detail = "line";
                break;
            default:
                detail = c.op;
        }
        const b = c.box;
        const r = n => Math.round(n);
        return {
            id: c.id,
            z: c.z,
            op: c.op,
            missing: c.op === "placeholder",
            detail,
            geometry: `${r(b.x)},${r(b.y)} ${r(b.w)}x${r(b.h)}${c.rotation ? ` ${c.rotation}°` : ""}`
        };
    });
}
