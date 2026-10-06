// UI iframe: read the design JSON + asset files, show a summary, and send draw commands
// (plus the asset Blobs) to the document sandbox, which builds the Express page.
import { parseDesignFile, buildDrawCommands, summarizeCommands, assetKey } from "./core.js";

const SDK_URL = "https://new.express.adobe.com/static/add-on-sdk/sdk.js";

const $ = id => document.getElementById(id);
const els = {
    designFile: $("designFile"),
    assetFiles: $("assetFiles"),
    assetFolder: $("assetFolder"),
    assetCount: $("assetCount"),
    placeButton: $("placeButton"),
    status: $("status"),
    warnings: $("warnings"),
    summary: $("summary")
};

const state = {
    parsed: null, // result of parseDesignFile
    assets: new Map(), // assetKey -> {file, width, height}
    built: null, // result of buildDrawCommands
    sandboxProxy: null,
    busy: false
};

function setStatus(text, isError = false) {
    els.status.textContent = text;
    els.status.classList.toggle("error", isError);
}

function setWarnings(list) {
    els.warnings.replaceChildren(
        ...list.map(w => {
            const li = document.createElement("li");
            li.textContent = w;
            return li;
        })
    );
}

function updateButton() {
    els.placeButton.disabled = !(state.built && state.sandboxProxy && !state.busy);
}

function rebuild() {
    if (!state.parsed) {
        state.built = null;
        updateButton();
        return;
    }
    const sizes = new Map([...state.assets].map(([k, v]) => [k, { width: v.width, height: v.height }]));
    state.built = buildDrawCommands(state.parsed.design, sizes);
    setWarnings([...state.parsed.warnings, ...state.built.warnings]);
    renderSummary(summarizeCommands(state.built.commands));
    const { width, height } = state.built.canvas;
    setStatus(
        `${state.parsed.kind === "task" ? "Task source" : "Output"}: ${width}x${height}, ` +
            `${state.built.commands.length} elements.` +
            (state.sandboxProxy ? "" : " (Express SDK not connected - preview only.)")
    );
    updateButton();
}

function renderSummary(rows) {
    const tbody = els.summary.querySelector("tbody");
    tbody.replaceChildren(
        ...rows.map(r => {
            const tr = document.createElement("tr");
            if (r.missing) tr.className = "missing";
            const z = document.createElement("td");
            z.className = "z";
            z.textContent = String(r.z);
            const id = document.createElement("td");
            id.textContent = r.id;
            id.title = r.id;
            const what = document.createElement("td");
            what.textContent = r.detail;
            what.title = `${r.detail}\n${r.geometry}`;
            const geom = document.createElement("div");
            geom.className = "geom";
            geom.textContent = r.geometry;
            what.append(geom);
            tr.append(z, id, what);
            return tr;
        })
    );
    els.summary.hidden = rows.length === 0;
}

async function onDesignFile() {
    const file = els.designFile.files && els.designFile.files[0];
    if (!file) return;
    try {
        state.parsed = parseDesignFile(await file.text());
    } catch (e) {
        state.parsed = null;
        state.built = null;
        renderSummary([]);
        setWarnings([]);
        setStatus(`${file.name}: ${e.message}`, true);
        updateButton();
        return;
    }
    rebuild();
}

async function imageSize(file) {
    if (typeof createImageBitmap === "function") {
        const bmp = await createImageBitmap(file);
        const size = { width: bmp.width, height: bmp.height };
        if (bmp.close) bmp.close();
        return size;
    }
    const url = URL.createObjectURL(file);
    try {
        const img = new Image();
        img.src = url;
        await img.decode();
        return { width: img.naturalWidth, height: img.naturalHeight };
    } finally {
        URL.revokeObjectURL(url);
    }
}

async function onAssetFiles(input) {
    const files = [...(input.files || [])].filter(f => /\.(png|jpe?g)$/i.test(f.name));
    const failed = [];
    for (const file of files) {
        try {
            const size = await imageSize(file);
            state.assets.set(assetKey(file.name), { file, ...size });
        } catch (e) {
            failed.push(file.name);
        }
    }
    els.assetCount.textContent =
        `${state.assets.size} asset(s) loaded: ${[...state.assets.keys()].join(", ")}` +
        (failed.length ? `. Could not decode: ${failed.join(", ")}` : "");
    rebuild();
}

async function onPlace() {
    if (!state.built || !state.sandboxProxy) return;
    state.busy = true;
    updateButton();
    setStatus("Placing on a new page…");
    try {
        const images = {};
        const fontNames = new Set();
        for (const cmd of state.built.commands) {
            if (cmd.op === "image") {
                // Plain Blob (not File): the documented cross-runtime types are Blob/ArrayBuffer.
                const file = state.assets.get(cmd.asset).file;
                images[cmd.asset] = file.slice(0, file.size, file.type || "image/png");
            }
            if (cmd.op === "text" && cmd.postscriptName) fontNames.add(cmd.postscriptName);
        }
        const result = await state.sandboxProxy.placeDesign({
            canvas: state.built.canvas,
            commands: state.built.commands,
            images,
            fontNames: [...fontNames]
        });
        setStatus(
            `Placed ${result.placed}/${state.built.commands.length} elements on a new ` +
                `${state.built.canvas.width}x${state.built.canvas.height} page` +
                (result.failed ? `, ${result.failed} failed.` : ".")
        );
        setWarnings([...state.parsed.warnings, ...state.built.warnings, ...result.warnings.map(w => `Express: ${w}`)]);
    } catch (e) {
        console.error(e);
        setStatus(`Placing failed: ${(e && e.message) || e}`, true);
    } finally {
        state.busy = false;
        updateButton();
    }
}

els.designFile.addEventListener("change", onDesignFile);
els.assetFiles.addEventListener("change", () => onAssetFiles(els.assetFiles));
els.assetFolder.addEventListener("change", () => onAssetFiles(els.assetFolder));
els.placeButton.addEventListener("click", onPlace);

// The SDK is imported dynamically so the panel (file inputs, summary) still works if it
// can't load, e.g. when index.html is opened outside Express.
(async () => {
    try {
        const { default: addOnUISdk } = await import(SDK_URL);
        await addOnUISdk.ready;
        state.sandboxProxy = await addOnUISdk.instance.runtime.apiProxy("documentSandbox");
        if (state.parsed) rebuild();
        updateButton();
    } catch (e) {
        console.warn("Adobe Express add-on SDK unavailable:", e);
        if (!state.parsed) setStatus("Express SDK not connected - preview only.");
    }
})();
