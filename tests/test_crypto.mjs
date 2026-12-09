// End-to-end check of the gate: encrypt.py output -> the page's key unwrap (WebCrypto) -> site/chacha.js decrypts pages.
//   node tests/test_crypto.mjs PLAIN.db OUT_DIR CODE
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
const { chacha, hexWords } = createRequire(import.meta.url)("../site/chacha.js");
const [plainPath, out, code] = process.argv.slice(2);
const keys = JSON.parse(readFileSync(`${out}/keys.json`)), conf = JSON.parse(readFileSync(`${out}/config.json`));
const b64 = (s) => Uint8Array.from(atob(s), (c) => c.charCodeAt(0));
const norm = (c) => c.toUpperCase().replace(/[^A-Z0-9]/g, "");

async function unwrap(code) {   // the same steps as unlock() in site/index.html
  const base = await crypto.subtle.importKey("raw", new TextEncoder().encode(norm(code)), "PBKDF2", false, ["deriveKey"]);
  const k = await crypto.subtle.deriveKey({ name: "PBKDF2", hash: "SHA-256", salt: b64(keys.salt), iterations: keys.iter },
    base, { name: "AES-GCM", length: 256 }, false, ["decrypt"]);
  for (const e of keys.keys) {
    const raw = b64(e);
    try {
      return new Uint8Array(await crypto.subtle.decrypt({ name: "AES-GCM", iv: raw.slice(0, 12), additionalData: new TextEncoder().encode("s1d-investigate") }, k, raw.slice(12)));
    } catch { /* not this entry */ }
  }
  return null;
}
const hex = (u8) => [...u8].map((b) => b.toString(16).padStart(2, "0")).join("");
const key = await unwrap(code);
console.assert(key && key.length === 32, "the right code unwraps the key");
console.assert((await unwrap("AAAAA-AAAAA-AAAAA-AAAAA")) === null, "a wrong code does not");
const xorAt = chacha(hexWords(hex(key)), hexWords(keys.nonce));
const plain = readFileSync(plainPath), part = conf.serverChunkSize;
let checked = 0;
for (const off of [0, 4096, 4096 * 37, part - 4096, part, part + 8192, plain.length - 4096].filter((o) => o >= 0 && o < plain.length)) {
  const n = Math.floor(off / part), file = readFileSync(`${out}/db.${String(n).padStart(3, "0")}`);
  const len = Math.min(4096, plain.length - off), enc = new Uint8Array(file.subarray(off - n * part, off - n * part + len));
  if (Buffer.compare(Buffer.from(xorAt(enc, off)), plain.subarray(off, off + len)) !== 0) throw new Error("page at " + off + " differs");
  checked++;
}
console.log(`ok: key unwrapped, ${checked} pages decrypted and equal to the plain file`);
