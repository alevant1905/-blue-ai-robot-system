/* Sign-in without sending the password.
 *
 * On home Wi-Fi Blue is reached over plain http, so a password typed into a
 * form crosses the network as readable text. Instead the page asks the server
 * for a one-time challenge (the nonce in the form), and sends back
 * HMAC-SHA256(password, nonce). The server does the same sum with the
 * password it holds. Someone watching the network sees a number that is
 * useless a second time, because each nonce is accepted once.
 *
 * Written out by hand because the browser's own crypto (crypto.subtle) is
 * switched off on plain-http pages, which are exactly the ones this is for.
 * Plain ES5 so the oldest iPad that still opens Blue can run it.
 */
(function () {
  'use strict';

  var K = [
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2
  ];

  function rotr(x, n) { return (x >>> n) | (x << (32 - n)); }

  // bytes: an array of integers 0..255. Returns the 32-byte digest the same way.
  function sha256(bytes) {
    var H = [0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
             0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19];
    var len = bytes.length;
    var msg = bytes.slice();
    msg.push(0x80);
    while (msg.length % 64 !== 56) { msg.push(0); }
    var hi = Math.floor(len / 0x20000000), lo = (len * 8) >>> 0;
    msg.push((hi >>> 24) & 255, (hi >>> 16) & 255, (hi >>> 8) & 255, hi & 255,
             (lo >>> 24) & 255, (lo >>> 16) & 255, (lo >>> 8) & 255, lo & 255);
    var W = new Array(64), i, t;
    for (i = 0; i < msg.length; i += 64) {
      for (t = 0; t < 16; t++) {
        W[t] = (msg[i + 4 * t] << 24) | (msg[i + 4 * t + 1] << 16) |
               (msg[i + 4 * t + 2] << 8) | msg[i + 4 * t + 3];
      }
      for (t = 16; t < 64; t++) {
        var s0 = rotr(W[t - 15], 7) ^ rotr(W[t - 15], 18) ^ (W[t - 15] >>> 3);
        var s1 = rotr(W[t - 2], 17) ^ rotr(W[t - 2], 19) ^ (W[t - 2] >>> 10);
        W[t] = (W[t - 16] + s0 + W[t - 7] + s1) | 0;
      }
      var a = H[0], b = H[1], c = H[2], d = H[3], e = H[4], f = H[5], g = H[6], h = H[7];
      for (t = 0; t < 64; t++) {
        var S1 = rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25);
        var ch = (e & f) ^ (~e & g);
        var T1 = (h + S1 + ch + K[t] + W[t]) | 0;
        var S0 = rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22);
        var mj = (a & b) ^ (a & c) ^ (b & c);
        var T2 = (S0 + mj) | 0;
        h = g; g = f; f = e; e = (d + T1) | 0; d = c; c = b; b = a; a = (T1 + T2) | 0;
      }
      H[0] = (H[0] + a) | 0; H[1] = (H[1] + b) | 0; H[2] = (H[2] + c) | 0; H[3] = (H[3] + d) | 0;
      H[4] = (H[4] + e) | 0; H[5] = (H[5] + f) | 0; H[6] = (H[6] + g) | 0; H[7] = (H[7] + h) | 0;
    }
    var out = [];
    for (i = 0; i < 8; i++) {
      out.push((H[i] >>> 24) & 255, (H[i] >>> 16) & 255, (H[i] >>> 8) & 255, H[i] & 255);
    }
    return out;
  }

  function hmacSha256(key, message) {
    if (key.length > 64) { key = sha256(key); }
    var inner = [], outer = [];
    for (var i = 0; i < 64; i++) {
      var k = i < key.length ? key[i] : 0;
      inner.push(k ^ 0x36);
      outer.push(k ^ 0x5c);
    }
    return sha256(outer.concat(sha256(inner.concat(message))));
  }

  function utf8Bytes(text) {
    var bin = unescape(encodeURIComponent(text)), out = [];
    for (var i = 0; i < bin.length; i++) { out.push(bin.charCodeAt(i)); }
    return out;
  }

  function hex(bytes) {
    var s = '';
    for (var i = 0; i < bytes.length; i++) { s += (bytes[i] < 16 ? '0' : '') + bytes[i].toString(16); }
    return s;
  }

  function loginProof(password, nonce) {
    return hex(hmacSha256(utf8Bytes(password), utf8Bytes(nonce)));
  }

  // Exposed so the test suite can check this against Python's hmac module.
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = { sha256: sha256, loginProof: loginProof, utf8Bytes: utf8Bytes, hex: hex };
  }
  if (typeof document === 'undefined') { return; }

  function wire() {
    var form = document.getElementById('login-form');
    if (!form) { return; }
    var nonce = form.querySelector('input[name="nonce"]');
    var typed = document.getElementById('password');
    var proof = form.querySelector('input[name="proof"]');
    if (!nonce || !typed || !proof || !nonce.value) { return; }
    // The typed field carries no name, so the browser never posts it; the
    // proof is the only thing that leaves.
    form.addEventListener('submit', function () {
      proof.value = loginProof(typed.value, nonce.value);
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', wire);
  } else {
    wire();
  }
})();
