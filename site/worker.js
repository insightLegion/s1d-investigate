// The sql.js-httpvfs worker with decryption: every database part on the server is ChaCha20-encrypted (encrypt.py).
// The page passes the unlocked key in this script's URL fragment, which the browser never sends to a server:
//   worker.js#k=<64 hex>&n=<24 hex>&c=<bytes per part>
"use strict";
importScripts("chacha.js");
const P = new URLSearchParams(self.location.hash.slice(1));
const xorAt = chacha(hexWords(P.get("k")), hexWords(P.get("n")));
const PART = Number(P.get("c"));
const PART_RE = /\/db\.(\d+)(\?|$)/;

const Native = self.XMLHttpRequest;
self.XMLHttpRequest = class extends Native {
  open(method, url, ...rest) {
    this._get = method === "GET";
    this._url = String(url);
    this._from = 0;
    this._plain = undefined;
    return super.open(method, url, ...rest);
  }
  setRequestHeader(name, value) {
    if (name.toLowerCase() === "range") this._from = Number(/bytes=(\d+)/.exec(value)[1]);
    return super.setRequestHeader(name, value);
  }
  get response() {
    const raw = super.response, m = PART_RE.exec(this._url || "");
    if (!this._get || !m || !(raw instanceof ArrayBuffer)) return raw;
    if (this._plain === undefined) {
      // 206: the part of the file that was asked for; 200: the server sent the whole part
      const cr = this.status === 206 && /bytes (\d+)-/.exec(this.getResponseHeader("Content-Range") || "");
      const from = this.status === 206 ? (cr ? Number(cr[1]) : this._from) : 0;
      this._plain = xorAt(new Uint8Array(raw.slice(0)), Number(m[1]) * PART + from).buffer;
    }
    return this._plain;
  }
};
importScripts("sql-httpvfs/sqlite.worker.js");
