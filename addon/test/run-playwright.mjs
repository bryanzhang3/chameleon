// Verifies the viewer without Express:
//  1. test/preview.html draws every output/*.json (and one task file) with a mock canvas renderer
//     -> test/out/preview_*.png (+ *_overlay.png with element boxes/ids drawn on top).
//  2. The real src/index.html with a mocked addOnUISdk and the REAL sandbox/code.js running
//     against a mock express-document-sdk: load JSON + assets, check the summary, click
//     "Place on new page", and check every node's position/size/z-order against the commands.
// Run from addon/: `npm test` (generate ../output/*.json first with `python -m engine.main`).
import { chromium } from "playwright";
import http from "node:http";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const repo = path.resolve(here, "..", "..");
const outDir = path.join(here, "out");
fs.mkdirSync(outDir, { recursive: true });

const TYPES = { ".html": "text/html", ".js": "text/javascript", ".mjs": "text/javascript", ".json": "application/json", ".png": "image/png", ".jpg": "image/jpeg", ".ttf": "font/ttf" };

function startServer() {
    const server = http.createServer((req, res) => {
        const urlPath = decodeURIComponent(new URL(req.url, "http://x").pathname);
        const file = path.resolve(repo, "." + urlPath);
        if (!file.startsWith(repo + path.sep) || !fs.existsSync(file) || !fs.statSync(file).isFile()) {
            res.writeHead(404).end("not found");
            return;
        }
        res.writeHead(200, { "content-type": TYPES[path.extname(file)] || "application/octet-stream" });
        fs.createReadStream(file).pipe(res);
    });
    return new Promise(resolve => server.listen(0, "127.0.0.1", () => resolve(server)));
}

let failures = 0;
function check(cond, msg) {
    if (cond) return;
    failures++;
    console.log(`  FAIL ${msg}`);
}
const near = (a, b, tol = 0.01) => Math.abs(a - b) <= tol;

function watchErrors(page, label) {
    const errors = [];
    page.on("pageerror", e => errors.push(`${label} pageerror: ${e.message}`));
    page.on("console", m => {
        if (m.type() === "error") errors.push(`${label} console.error: ${m.text()}`);
    });
    return errors;
}

async function previewTests(browser, base) {
    const designs = fs
        .readdirSync(path.join(repo, "output"))
        .filter(f => f.endsWith("_output.json"))
        .map(f => `/output/${f}`);
    designs.push("/input/chameleon_sample_level1_warmup.json"); // task file -> source design
    for (const design of designs) {
        const name = path.basename(design, ".json");
        const raw = JSON.parse(fs.readFileSync(path.join(repo, "." + design), "utf8"));
        const src = raw.canvas ? raw : raw.source;
        for (const overlay of [false, true]) {
            const page = await browser.newPage();
            const errors = watchErrors(page, name);
            const url = `${base}/addon/test/preview.html?design=${encodeURIComponent(design)}&assets=/brand_kit/assets/&overlay=${overlay ? 1 : 0}`;
            await page.goto(url);
            await page.waitForFunction(() => window.__preview);
            const result = await page.evaluate(() => window.__preview);
            const shot = path.join(outDir, `preview_${name}${overlay ? "_overlay" : ""}.png`);
            await page.locator("#canvas").screenshot({ path: shot });
            await page.close();
            if (overlay) continue;
            console.log(`preview ${name}: ${result.error ? "ERROR " + result.error : `${result.commands.length} commands, ${result.warnings.length} warnings`} -> ${path.relative(repo, shot)}`);
            for (const w of result.warnings || []) console.log(`    ! ${w}`);
            check(!result.error, `${name}: preview error`);
            // A 404 for an intentionally missing asset is expected; anything else is not.
            const missing = (result.warnings || []).some(w => /not loaded/.test(w));
            const real = errors.filter(e => !(missing && /404/.test(e)));
            check(real.length === 0, `${name}: ${real.join("; ")}`);
            if (result.error) continue;
            check(result.canvas.width === src.canvas.width && result.canvas.height === src.canvas.height, `${name}: canvas size`);
            check(result.commands.length === src.elements.length, `${name}: one command per element`);
            // z-order is non-decreasing and every element's box survives unchanged.
            for (let i = 1; i < result.commands.length; i++) {
                check(result.commands[i - 1].z <= result.commands[i].z, `${name}: z order at ${i}`);
            }
            const byId = new Map(src.elements.map(e => [String(e.id), e]));
            for (const c of result.commands) {
                const e = byId.get(c.id);
                check(e && near(c.box.x, e.x) && near(c.box.y, e.y) && near(c.box.w, Math.max(1, e.width)) && near(c.box.h, Math.max(1, e.height)), `${name}: box of ${c.id}`);
            }
        }
    }
}

async function uiTest(browser, base) {
    const page = await browser.newPage({ viewport: { width: 320, height: 900 } });
    const errors = watchErrors(page, "ui");
    // Mock SDK + import map so the real sandbox/code.js runs in-page against mocks.
    await page.route("https://new.express.adobe.com/static/add-on-sdk/sdk.js", route =>
        route.fulfill({ contentType: "text/javascript", headers: { "access-control-allow-origin": "*" }, body: fs.readFileSync(path.join(here, "mocks", "ui-sdk.js"), "utf8") })
    );
    await page.route(`${base}/addon/src/index.html`, async route => {
        const html = fs.readFileSync(path.join(repo, "addon", "src", "index.html"), "utf8");
        const map = `<script type="importmap">${JSON.stringify({
            imports: {
                "add-on-sdk-document-sandbox": "/addon/test/mocks/sandbox-sdk.js",
                "express-document-sdk": "/addon/test/mocks/express-document-sdk.js"
            }
        })}</script>`;
        await route.fulfill({ contentType: "text/html", body: html.replace("<head>", `<head>\n${map}`) });
    });
    await page.goto(`${base}/addon/src/index.html`);
    await page.screenshot({ path: path.join(outDir, "ui_empty.png"), fullPage: true });

    // Task file first: summary should show the source design.
    await page.setInputFiles("#designFile", path.join(repo, "input", "chameleon_sample_level1_warmup.json"));
    await page.waitForSelector("#summary:not([hidden])");
    const taskStatus = await page.textContent("#status");
    console.log(`ui task file: ${taskStatus}`);
    check(/Task source: 1080x1080/.test(taskStatus), "ui: task file shows source canvas");

    // Engine output (level 3 has the intentionally missing asset).
    const outFile = path.join(repo, "output", "chameleon_sample_level3_advanced_output.json");
    const design = JSON.parse(fs.readFileSync(outFile, "utf8"));
    await page.setInputFiles("#designFile", outFile);
    const assetDir = path.join(repo, "brand_kit", "assets");
    await page.setInputFiles("#assetFiles", fs.readdirSync(assetDir).filter(f => f.endsWith(".png")).map(f => path.join(assetDir, f)));
    await page.waitForFunction(() => /3 asset\(s\) loaded/.test(document.getElementById("assetCount").textContent));
    await page.waitForFunction(n => document.querySelectorAll("#summary tbody tr").length === n, design.elements.length);
    const rows = await page.$$eval("#summary tbody tr", trs => trs.map(tr => ({ cls: tr.className, text: tr.innerText })));
    const missingRows = rows.filter(r => r.cls === "missing");
    console.log(`ui summary: ${rows.length} rows, ${missingRows.length} missing-asset row(s)`);
    check(missingRows.length === 1 && /solstice_holiday_badge_2025/.test(missingRows[0].text), "ui: missing asset row");
    check(await page.isEnabled("#placeButton"), "ui: place button enabled");
    await page.screenshot({ path: path.join(outDir, "ui_loaded.png"), fullPage: true });

    await page.click("#placeButton");
    await page.waitForFunction(() => /Placed|failed/.test(document.getElementById("status").textContent));
    const status = await page.textContent("#status");
    console.log(`ui place: ${status}`);
    check(new RegExp(`Placed ${design.elements.length}/${design.elements.length}`).test(status), "ui: all elements placed");
    await page.screenshot({ path: path.join(outDir, "ui_placed.png"), fullPage: true });

    // Compare the mock Express scene with the element boxes.
    const scene = await page.evaluate(() => {
        const page0 = globalThis.__mockScene.pages[0];
        return {
            pages: globalThis.__mockScene.pages.length,
            size: page0 && { width: page0.width, height: page0.height },
            calls: globalThis.__mockScene.calls,
            nodes: page0.artboards.first.nodes.map(n => ({
                kind: n.kind,
                t: n.translation,
                w: n.width ?? (n.rx !== undefined ? n.rx * 2 : n.size ? n.size.width : n.layout && n.layout.width),
                h: n.height ?? (n.ry !== undefined ? n.ry * 2 : n.size ? n.size.height : undefined),
                mask: n.maskShape ? { w: n.maskShape.width, h: n.maskShape.height, t: n.maskShape.translation } : null,
                rotation: n.rotation,
                pivot: n.rotationPivotInParent,
                opacity: n.opacity,
                text: n.fullContent && n.fullContent.text,
                styles: n.characterStyles
            }))
        };
    });
    const sorted = design.elements.map((e, i) => ({ e, i })).sort((a, b) => (a.e.z_index ?? 0) - (b.e.z_index ?? 0) || a.i - b.i).map(x => x.e);
    check(scene.pages === 1, "scene: one page added");
    check(scene.size.width === design.canvas.width && scene.size.height === design.canvas.height, "scene: page size = canvas");
    check(scene.nodes.length === sorted.length, `scene: ${scene.nodes.length} nodes for ${sorted.length} elements`);
    const kindFor = e => (e.type === "text" ? "text" : e.type === "image" ? (e.asset_id === "solstice_holiday_badge_2025.png" ? "rectangle" : "image") : e.shape_type === "ellipse" ? "ellipse" : e.shape_type === "line" ? "line" : "rectangle");
    sorted.forEach((e, i) => {
        const n = scene.nodes[i];
        if (!n) return;
        check(n.kind === kindFor(e), `scene[${i}] ${e.id}: kind ${n.kind}`);
        if (n.kind === "image") {
            // contain: centred letterbox inside the box; cover: mask == box.
            const cx = n.t.x + n.w / 2;
            const cy = n.t.y + n.h / 2;
            check(near(cx, e.x + e.width / 2, 0.05) && near(cy, e.y + e.height / 2, 0.05), `scene ${e.id}: image centred in box`);
            if (e.fit === "cover") check(near(n.mask.w, e.width, 0.05) && near(n.mask.h, e.height, 0.05), `scene ${e.id}: cover mask = box`);
            else check(n.w <= e.width + 0.05 && n.h <= e.height + 0.05, `scene ${e.id}: contain fits in box`);
        } else if (n.kind !== "line") {
            check(near(n.t.x, e.x) && near(n.t.y, e.y), `scene ${e.id}: top-left ${n.t.x},${n.t.y} vs ${e.x},${e.y}`);
            check(near(n.w, Math.max(1, e.width)), `scene ${e.id}: width`);
            if (n.kind !== "text") check(near(n.h, Math.max(1, e.height)), `scene ${e.id}: height`);
        }
        if (e.rotation) {
            check(n.rotation === e.rotation && n.pivot && near(n.pivot.x, e.x + e.width / 2) && near(n.pivot.y, e.y + e.height / 2), `scene ${e.id}: rotation about box centre`);
        }
        if (e.opacity !== undefined && e.opacity < 1) check(near(n.opacity, e.opacity), `scene ${e.id}: opacity`);
        if (e.type === "text") {
            check(n.text === e.content, `scene ${e.id}: text content unchanged`);
            check(n.styles[0] && n.styles[0].styles.fontSize === e.font_size, `scene ${e.id}: font size`);
        }
    });
    console.log(`ui scene: ${scene.nodes.length} nodes; font lookups: ${scene.calls.join(", ")}`);
    const warnings = await page.$$eval("#warnings li", lis => lis.map(li => li.textContent));
    for (const w of warnings) console.log(`    ! ${w}`);
    check(errors.length === 0, `ui JS errors: ${errors.join("; ")}`);
    await page.close();
}

const server = await startServer();
const base = `http://127.0.0.1:${server.address().port}`;
const browser = await chromium.launch();
try {
    await previewTests(browser, base);
    await uiTest(browser, base);
} finally {
    await browser.close();
    server.close();
}
console.log(failures ? `\n${failures} check(s) FAILED` : "\nall checks passed");
process.exit(failures ? 1 : 0);
