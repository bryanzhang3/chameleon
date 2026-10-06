// Test stand-in for the "add-on-sdk-document-sandbox" module.
export default {
    instance: {
        runtime: {
            exposeApi(api) {
                globalThis.__chameleonSandboxApi = api;
            }
        }
    }
};
