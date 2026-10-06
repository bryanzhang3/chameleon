// Test stand-in for https://new.express.adobe.com/static/add-on-sdk/sdk.js (served by
// test/run-playwright.mjs via page.route). It loads the REAL sandbox/code.js in the same page
// (its bare imports are mapped to the mocks by an injected import map) and proxies calls to it.
// Like Express, edits are only allowed during the synchronous part of a sandbox API call.
// Resolved against the page (not this module, which is "served" from express.adobe.com).
const sandboxLoaded = import(new URL("/addon/src/sandbox/code.js", location.href).href);

function wrap(api) {
    const proxy = {};
    for (const [name, fn] of Object.entries(api)) {
        proxy[name] = (...args) => {
            const cloned = args.map(a => structuredClone(a)); // the real boundary clones too
            globalThis.__mockEditsAllowed = true;
            let p;
            try {
                p = fn(...cloned);
            } finally {
                globalThis.__mockEditsAllowed = false;
            }
            return Promise.resolve(p).then(r => structuredClone(r));
        };
    }
    return proxy;
}

export default {
    ready: Promise.resolve(),
    instance: {
        runtime: {
            async apiProxy(type) {
                if (type !== "documentSandbox") throw new Error(`unexpected runtime ${type}`);
                await sandboxLoaded;
                return wrap(globalThis.__chameleonSandboxApi);
            }
        }
    }
};
