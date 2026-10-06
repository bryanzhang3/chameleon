// Document sandbox: executes the draw commands built by ui/core.js on a new Express page.
// Kept self-contained (no relative imports) - all geometry is computed in the UI iframe.
//
// API notes (checked against @adobe/ccweb-add-on-sdk-types 1.40.0, express-document-sdk.d.ts):
//   editor.documentRoot.pages.addPage({width, height}) -> ActivePageNode (becomes the insertion target)
//   editor.loadBitmapImage(blob) is async; createImageContainer must then run inside the
//   afterAsyncCallback of editor.keepContentActiveDuringAsync(target, asyncLambda, afterAsyncCallback).
//   setPositionInParent(parentPoint, localPoint), setRotationInParent(deg clockwise, localPoint).
// Everything that might not exist in a given Express build is wrapped so one failure only
// produces a warning, never a half-built page plus an exception.

import addOnSandboxSdk from "add-on-sdk-document-sandbox";
import { editor, constants, fonts } from "express-document-sdk";

const { runtime } = addOnSandboxSdk.instance;

function makeLog() {
    const warnings = [];
    return {
        warnings,
        warn(msg) {
            console.warn(`[chameleon] ${msg}`);
            warnings.push(msg);
        }
    };
}

/** Run fn; on throw, log a warning and return false. */
function attempt(log, what, fn) {
    try {
        fn();
        return true;
    } catch (e) {
        log.warn(`${what}: ${(e && e.message) || e}`);
        return false;
    }
}

function topLeftLocal(node) {
    try {
        if (node.topLeftLocal) return node.topLeftLocal;
    } catch (e) {
        /* fall through */
    }
    try {
        const b = node.boundsLocal;
        return { x: b.x, y: b.y };
    } catch (e) {
        return { x: 0, y: 0 };
    }
}

/** Put the node's visual top-left at (x, y) in the artboard. */
function placeTopLeft(node, x, y, log, id) {
    const tl = topLeftLocal(node);
    const ok = attempt(log, `${id}: setPositionInParent`, () => node.setPositionInParent({ x, y }, tl));
    if (!ok) attempt(log, `${id}: translation`, () => (node.translation = { x: x - tl.x, y: y - tl.y }));
}

/** Rotate clockwise about an artboard point (the element box centre). Node must be unrotated. */
function rotateAbout(node, deg, pivot, log, id) {
    if (!deg) return;
    const t = node.translation || { x: 0, y: 0 };
    attempt(log, `${id}: setRotationInParent`, () =>
        node.setRotationInParent(deg, { x: pivot.x - t.x, y: pivot.y - t.y })
    );
}

function applyOpacity(node, cmd, log) {
    if (cmd.opacity >= 1) return;
    attempt(log, `${cmd.id}: opacity`, () => (node.opacity = cmd.opacity));
}

function applyStroke(node, stroke, log, id) {
    if (!stroke) return;
    attempt(log, `${id}: stroke`, () => (node.stroke = editor.makeStroke({ color: stroke.color, width: stroke.width })));
}

function buildRect(parent, cmd, log) {
    const n = editor.createRectangle();
    n.width = cmd.box.w;
    n.height = cmd.box.h;
    const r = cmd.cornerRadius || 0;
    if (r > 0) {
        const ok = attempt(log, `${cmd.id}: setUniformCornerRadius`, () => n.setUniformCornerRadius(r));
        if (!ok) {
            attempt(log, `${cmd.id}: corner radii`, () => {
                n.topLeftRadius = n.topRightRadius = n.bottomRightRadius = n.bottomLeftRadius = r;
            });
        }
    }
    n.fill = editor.makeColorFill(cmd.fill);
    applyStroke(n, cmd.stroke, log, cmd.id);
    parent.children.append(n);
    placeTopLeft(n, cmd.box.x, cmd.box.y, log, cmd.id);
    return n;
}

function buildEllipse(parent, cmd, log) {
    const n = editor.createEllipse();
    n.rx = cmd.box.w / 2;
    n.ry = cmd.box.h / 2;
    n.fill = editor.makeColorFill(cmd.fill);
    applyStroke(n, cmd.stroke, log, cmd.id);
    parent.children.append(n);
    placeTopLeft(n, cmd.box.x, cmd.box.y, log, cmd.id);
    return n;
}

function buildLine(parent, cmd, log) {
    const n = editor.createLine();
    parent.children.append(n);
    n.setEndPoints(cmd.x1, cmd.y1, cmd.x2, cmd.y2);
    applyStroke(n, { color: cmd.color, width: cmd.width }, log, cmd.id);
    return n;
}

const ALIGN = { left: "left", center: "center", right: "right" };

function buildText(parent, cmd, loadedFonts, log) {
    const content = cmd.content.length ? cmd.content : " ";
    const n = editor.createText(content);
    parent.children.append(n);
    // Fixed width, wrapping, growing downward = the renderer's top-aligned greedy wrap.
    attempt(log, `${cmd.id}: layout autoHeight`, () => {
        n.layout = { type: constants.TextLayout.autoHeight, width: cmd.box.w };
    });
    attempt(log, `${cmd.id}: textAlignment`, () => {
        n.textAlignment = constants.TextAlignment[ALIGN[cmd.align] || "left"];
    });
    const styles = { fontSize: cmd.fontSize, color: cmd.color };
    if (cmd.letterSpacing) styles.letterSpacing = (cmd.letterSpacing / cmd.fontSize) * 1000; // px -> 1/1000 em
    const font = cmd.postscriptName ? loadedFonts[cmd.postscriptName] : undefined;
    if (font) styles.font = font;
    attempt(log, `${cmd.id}: applyCharacterStyles`, () =>
        n.fullContent.applyCharacterStyles(styles, { start: 0, length: content.length })
    );
    for (const run of cmd.runs || []) {
        attempt(log, `${cmd.id}: style run ${run.start}+${run.length}`, () =>
            n.fullContent.applyCharacterStyles({ color: run.color }, { start: run.start, length: run.length })
        );
    }
    if (Math.abs(cmd.lineHeight - 1.2) > 1e-6) {
        // Express lineSpacing is a multiple of the font's default leading (assumed ~1.2 em).
        attempt(log, `${cmd.id}: lineSpacing`, () =>
            n.fullContent.applyParagraphStyles({ lineSpacing: cmd.lineHeight / 1.2 })
        );
    }
    placeTopLeft(n, cmd.box.x, cmd.box.y, log, cmd.id);
    return n;
}

function buildImage(parent, cmd, bitmaps, log) {
    const bitmap = bitmaps[cmd.asset];
    if (!bitmap) {
        log.warn(`${cmd.id}: bitmap "${cmd.assetId}" failed to load - placeholder instead.`);
        return buildRect(parent, { ...cmd, fill: { red: 0.84, green: 0.84, blue: 0.84, alpha: 1 }, stroke: null }, log);
    }
    const c = editor.createImageContainer(bitmap, { initialSize: { width: cmd.draw.w, height: cmd.draw.h } });
    parent.children.append(c);
    placeTopLeft(c, cmd.draw.x, cmd.draw.y, log, cmd.id);
    const needsCrop =
        Math.abs(cmd.clip.w - cmd.draw.w) > 0.5 || Math.abs(cmd.clip.h - cmd.draw.h) > 0.5;
    if (needsCrop) {
        // cover: shrink the container's mask to the element box (centre crop). If this API
        // shape differs, the image just stays uncropped (it is still centred on the box).
        attempt(log, `${cmd.id}: cover crop via maskShape`, () => {
            const mask = c.maskShape;
            const origin = topLeftLocal(mask);
            mask.width = cmd.clip.w;
            mask.height = cmd.clip.h;
            mask.setPositionInParent(
                { x: origin.x + (cmd.clip.x - cmd.draw.x), y: origin.y + (cmd.clip.y - cmd.draw.y) },
                topLeftLocal(mask)
            );
        });
    }
    return c;
}

function buildNode(parent, cmd, ctx, log) {
    switch (cmd.op) {
        case "rect":
        case "placeholder":
            return buildRect(parent, cmd, log);
        case "ellipse":
            return buildEllipse(parent, cmd, log);
        case "line":
            return buildLine(parent, cmd, log);
        case "text":
            return buildText(parent, cmd, ctx.fonts, log);
        case "image":
            return buildImage(parent, cmd, ctx.bitmaps, log);
        default:
            log.warn(`${cmd.id}: unknown op "${cmd.op}" skipped.`);
            return null;
    }
}

async function loadResources(payload, log) {
    const bitmaps = {};
    for (const [key, blob] of Object.entries(payload.images || {})) {
        try {
            bitmaps[key] = await editor.loadBitmapImage(blob);
        } catch (e) {
            log.warn(`loadBitmapImage(${key}): ${(e && e.message) || e}`);
        }
    }
    const loadedFonts = {};
    for (const name of payload.fontNames || []) {
        try {
            const f = await fonts.fromPostscriptName(name);
            if (f && f.availableForEditing !== false) loadedFonts[name] = f;
            else log.warn(`font ${name} not available in Express - default font kept.`);
        } catch (e) {
            log.warn(`fonts.fromPostscriptName(${name}): ${(e && e.message) || e}`);
        }
    }
    return { bitmaps, fonts: loadedFonts };
}

/**
 * payload: {canvas:{width,height}, commands:[...from core.buildDrawCommands], images:{assetKey: Blob}, fontNames:[...]}
 * returns: {placed, failed, warnings}
 */
async function placeDesign(payload) {
    const log = makeLog();
    const page = editor.documentRoot.pages.addPage({
        width: Math.round(payload.canvas.width),
        height: Math.round(payload.canvas.height)
    });
    let placed = 0;
    let failed = 0;

    const build = ctx => {
        const artboard = page.artboards.first;
        for (const cmd of payload.commands) {
            try {
                const node = buildNode(artboard, cmd, ctx, log);
                if (!node) {
                    failed++;
                    continue;
                }
                applyOpacity(node, cmd, log);
                rotateAbout(node, cmd.rotation, cmd.pivot, log, cmd.id);
                placed++;
            } catch (e) {
                failed++;
                log.warn(`${cmd.id}: ${(e && e.message) || e}`);
            }
        }
    };

    if (typeof editor.keepContentActiveDuringAsync === "function") {
        await editor.keepContentActiveDuringAsync(page, () => loadResources(payload, log), build);
    } else if (typeof editor.queueAsyncEdit === "function") {
        // Older SDK builds.
        const ctx = await loadResources(payload, log);
        await editor.queueAsyncEdit(() => build(ctx));
    } else {
        log.warn("No keepContentActiveDuringAsync/queueAsyncEdit: images and fonts skipped.");
        build({ bitmaps: {}, fonts: {} });
    }
    return { placed, failed, warnings: log.warnings };
}

runtime.exposeApi({ placeDesign });
