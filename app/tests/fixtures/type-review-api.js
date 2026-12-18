export const cfg = { get lang() { return globalThis.__lang || "en"; }, owner: "o", base: "", token: "" };
export const remote = () => true;
export const canAdminHere = async () => true;
export const canWriteHere = async () => true;
export const api = new Proxy({}, { get: (o, k) => (...a) => globalThis.__call(k, a) });
export const logError = (where, e) => { (globalThis.__logged ||= []).push([where, e]); };
