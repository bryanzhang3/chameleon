// Test stand-in for the "express-document-sdk" module. It mimics the documented shapes of the
// APIs code.js uses (editor, constants, fonts) closely enough to catch wrong calls, and records
// every node in globalThis.__mockScene so the test can check positions and z-order.
// Stricter than nothing, looser than Express: local coordinates have the top-left at (0,0).

const scene = { pages: [], calls: [] };
globalThis.__mockScene = scene;
globalThis.__mockEditsAllowed = false;

function assertEditable(what) {
    if (!globalThis.__mockEditsAllowed) throw new Error(`mock: edit "${what}" outside a synchronous/afterAsyncCallback window`);
}

export const constants = {
    TextLayout: { area: 1, autoHeight: 2, autoWidth: 3, circular: 4 },
    TextAlignment: { left: 1, right: 2, center: 3, justifyLeft: 4 }
};

const isColor = c =>
    c && ["red", "green", "blue", "alpha"].every(k => typeof c[k] === "number" && c[k] >= 0 && c[k] <= 1);

class MockNode {
    constructor(kind) {
        assertEditable(`create ${kind}`);
        this.kind = kind;
        this.translation = { x: 0, y: 0 };
        this.rotation = 0;
        this._opacity = 1;
        this.parent = undefined;
    }
    get opacity() {
        return this._opacity;
    }
    set opacity(v) {
        assertEditable("opacity");
        if (!(v >= 0 && v <= 1)) throw new Error("mock: opacity out of range");
        this._opacity = v;
    }
    get topLeftLocal() {
        return { x: 0, y: 0 };
    }
    get boundsLocal() {
        return { x: 0, y: 0, width: this.localWidth(), height: this.localHeight() };
    }
    localWidth() {
        return 0;
    }
    localHeight() {
        return 0;
    }
    setPositionInParent(parentPoint, localPoint) {
        assertEditable("setPositionInParent");
        if (this.rotation) throw new Error("mock: positioning rotated nodes not modelled");
        this.translation = { x: parentPoint.x - localPoint.x, y: parentPoint.y - localPoint.y };
    }
    setRotationInParent(deg, localPoint) {
        assertEditable("setRotationInParent");
        if (typeof deg !== "number" || !localPoint) throw new Error("mock: bad setRotationInParent args");
        this.rotation = deg;
        this.rotationPivotInParent = { x: this.translation.x + localPoint.x, y: this.translation.y + localPoint.y };
    }
}

class Fillable extends MockNode {
    set fill(f) {
        assertEditable("fill");
        if (!f || f.type !== "Color" || !isColor(f.color)) throw new Error("mock: fill must come from makeColorFill");
        this._fill = f;
    }
    get fill() {
        return this._fill;
    }
    set stroke(s) {
        assertEditable("stroke");
        if (!s || s.type !== "SolidColorStroke" || !isColor(s.color)) throw new Error("mock: stroke must come from makeStroke");
        this._stroke = s;
    }
    get stroke() {
        return this._stroke;
    }
}

class MockRectangle extends Fillable {
    constructor() {
        super("rectangle");
        this._w = 100;
        this._h = 100;
        this.radii = [0, 0, 0, 0];
    }
    set width(v) {
        assertEditable("width");
        if (!(v >= 1)) throw new Error("mock: width < MIN_DIMENSION");
        this._w = v;
    }
    get width() {
        return this._w;
    }
    set height(v) {
        assertEditable("height");
        if (!(v >= 1)) throw new Error("mock: height < MIN_DIMENSION");
        this._h = v;
    }
    get height() {
        return this._h;
    }
    setUniformCornerRadius(r) {
        assertEditable("corner radius");
        this.radii = [r, r, r, r];
    }
    localWidth() {
        return this._w;
    }
    localHeight() {
        return this._h;
    }
}

class MockEllipse extends Fillable {
    constructor() {
        super("ellipse");
        this.rx = 50;
        this.ry = 50;
    }
    localWidth() {
        return this.rx * 2;
    }
    localHeight() {
        return this.ry * 2;
    }
}

class MockLine extends MockNode {
    constructor() {
        super("line");
        this.setEndPoints(0, 0, 100, 100);
        this._stroke = { type: "SolidColorStroke", color: { red: 0, green: 0, blue: 0, alpha: 1 }, width: 2 };
    }
    setEndPoints(x1, y1, x2, y2) {
        assertEditable("setEndPoints");
        this.startX = x1;
        this.startY = y1;
        this.endX = x2;
        this.endY = y2;
        this.translation = { x: Math.min(x1, x2), y: Math.min(y1, y2) };
    }
    set stroke(s) {
        assertEditable("stroke");
        this._stroke = s;
    }
    get stroke() {
        return this._stroke;
    }
}

class MockText extends MockNode {
    constructor(text) {
        super("text");
        if (typeof text !== "string") throw new Error("mock: createText needs a string");
        const node = this;
        this.layout = { type: constants.TextLayout.autoWidth };
        this.textAlignment = constants.TextAlignment.left;
        this.characterStyles = [];
        this.paragraphStyles = [];
        this.fullContent = {
            text,
            applyCharacterStyles(styles, range) {
                assertEditable("applyCharacterStyles");
                if (range && (range.start < 0 || range.start + range.length > this.text.length)) {
                    throw new Error(`mock: range ${range.start}+${range.length} outside text of length ${this.text.length}`);
                }
                if (styles.color && !isColor(styles.color)) throw new Error("mock: bad color");
                node.characterStyles.push({ styles, range });
            },
            applyParagraphStyles(styles, range) {
                assertEditable("applyParagraphStyles");
                node.paragraphStyles.push({ styles, range });
            }
        };
    }
    localWidth() {
        return this.layout.width || 0;
    }
    localHeight() {
        return 0;
    }
}

class MockMediaContainer extends MockNode {
    constructor(bitmap, size) {
        super("image");
        this.bitmap = bitmap;
        this.size = size;
        this.maskShape = new MockRectangle();
        this.maskShape.width = size.width;
        this.maskShape.height = size.height;
    }
    localWidth() {
        return this.size.width;
    }
    localHeight() {
        return this.size.height;
    }
}

class MockArtboard {
    constructor(page) {
        this.parent = page;
        const nodes = [];
        this.nodes = nodes;
        this.children = {
            append(...items) {
                assertEditable("append");
                for (const n of items) {
                    n.parent = this;
                    nodes.push(n);
                }
            }
        };
    }
}

class MockPage {
    constructor(geometry) {
        this.width = geometry.width;
        this.height = geometry.height;
        const ab = new MockArtboard(this);
        this.artboards = { first: ab };
    }
}

export const editor = {
    documentRoot: {
        pages: {
            addPage(geometry) {
                assertEditable("addPage");
                if (!(geometry.width >= 1 && geometry.height >= 1)) throw new Error("mock: bad page size");
                const page = new MockPage(geometry);
                scene.pages.push(page);
                return page;
            }
        }
    },
    context: {},
    createRectangle: () => new MockRectangle(),
    createEllipse: () => new MockEllipse(),
    createLine: () => new MockLine(),
    createText: text => new MockText(text),
    makeColorFill(color) {
        if (!isColor(color)) throw new Error("mock: makeColorFill needs a unit Color");
        return { type: "Color", color };
    },
    makeStroke(opts = {}) {
        return { type: "SolidColorStroke", color: { red: 0, green: 0, blue: 0, alpha: 1 }, width: 1, position: 0, dashPattern: [], ...opts };
    },
    async loadBitmapImage(blob) {
        if (!(blob instanceof Blob)) throw new Error("mock: loadBitmapImage needs a Blob");
        const bmp = await createImageBitmap(blob);
        return { width: bmp.width, height: bmp.height };
    },
    createImageContainer(bitmap, options = {}) {
        const size = options.initialSize || { width: bitmap.width, height: bitmap.height };
        const a = bitmap.width / bitmap.height;
        const b = size.width / size.height;
        if (Math.abs(a - b) / a > 0.01) throw new Error(`mock: initialSize aspect ${b.toFixed(3)} != bitmap ${a.toFixed(3)}`);
        return new MockMediaContainer(bitmap, size);
    },
    async keepContentActiveDuringAsync(target, asyncLambda, afterAsyncCallback) {
        if (!target) throw new Error("mock: keepContentActiveDuringAsync needs a target");
        globalThis.__mockEditsAllowed = false; // no edits inside the lambda
        const result = await asyncLambda();
        globalThis.__mockEditsAllowed = true;
        try {
            afterAsyncCallback(result);
        } finally {
            globalThis.__mockEditsAllowed = false;
        }
    }
};

export const fonts = {
    async fromPostscriptName(name) {
        scene.calls.push(`font:${name}`);
        // Pretend Poppins exists in Express and Lora does not, to exercise both paths.
        return name.startsWith("Poppins") ? { postscriptName: name, availableForEditing: true } : undefined;
    }
};
