"use strict";
// Reads the Code 128 barcode of an ear tag from a picture. Our own code, no library.
// A barcode is a row of signs. Each sign is 3 bars and 3 gaps, 11 units wide in all, and stands for a number from 0 to 106.
const SIGNS = ("212222 222122 222221 121223 121322 131222 122213 122312 132212 221213 221312 231212 112232 122132 122231 113222 123122 123221 "
  + "223211 221132 221231 213212 223112 312131 311222 321122 321221 312212 322112 322211 212123 212321 232121 111323 131123 131321 112313 "
  + "132113 132311 211313 231113 231311 112133 112331 132131 113123 113321 133121 313121 211331 231131 213113 213311 213131 311123 311321 "
  + "331121 312113 312311 332111 314111 221411 431111 111224 111422 121124 121421 141122 141221 112214 112412 122114 122411 142112 142211 "
  + "241211 221114 413111 241112 134111 111242 121142 121241 114212 124112 124211 411212 421112 421211 212141 214121 412121 111143 111341 "
  + "131141 114113 114311 411113 411311 113141 114131 311141 411131 211412 211214 211232 233111").split(" ").map(s => [...s].map(Number));
const START_A = 103, START_B = 104, START_C = 105, STOP = 106;

function readSign(edges, at, only) {  // which sign starts at this edge? -1 if none fits well
  const width = edges[at + 6] - edges[at];
  let best = -1, least = 1.9;
  for (const n of only) {
    const sign = SIGNS[n];
    let wrong = 0;
    for (let i = 0; i < 6 && wrong < least; i++) {
      const wide = (edges[at + i + 1] - edges[at + i]) * 11 / width;
      wrong += Math.abs(wide - sign[i]) * 0.3;
      // A blurred or badly printed bar is too thick or too thin, but a bar and its gap together stay right.
      if (i < 5) wrong += Math.abs((edges[at + i + 2] - edges[at + i]) * 11 / width - sign[i] - sign[i + 1]);
    }
    if (wrong < least) { least = wrong; best = n; }
  }
  return best;
}

const STARTS_WITH = [START_A, START_B, START_C], ANY = SIGNS.map((_, n) => n);
function readLine(edges) {  // edges: where the line changes, light to dark first. Gives the 12 digits or null
  for (let first = 0; first + 6 < edges.length; first += 2) {
    const start = readSign(edges, first, STARTS_WITH), signs = [];
    if (start < 0) continue;
    let size = edges[first + 6] - edges[first];
    for (let at = first + 6; at + 6 < edges.length && signs.length < 20; at += 6) {
      const width = edges[at + 6] - edges[at];
      if (width < size * 0.75 || width > size * 1.33) break;  // all signs are equally wide
      size = width;
      const sign = readSign(edges, at, ANY);
      if (sign === STOP) return toTag(start, signs);
      if (sign < 0 || sign >= START_A) break;
      signs.push(sign);
    }
  }
  return null;
}

function toTag(start, signs) {
  const check = signs.pop();  // the last sign proves that the others were read correctly
  if (signs.reduce((sum, sign, i) => sum + sign * (i + 1), start) % 103 !== check) return null;
  let set = start, text = "";
  for (const sign of signs) {
    if (set === START_C && sign < 100) text += String(sign).padStart(2, "0");  // set C: 2 digits in one sign
    else if (set !== START_C && sign < 96) text += String.fromCharCode(sign + 32);
    else if (sign === 99) set = START_C;
    else if (sign === 100) set = START_B;
    else if (sign === 101) set = START_A;
    else return null;
  }
  return /^[0-9]{12}$/.test(text) ? text : null;  // any other barcode is not an ear tag
}

function findEdges(line, count) {  // compares each point with the average around it, so shadows don't matter
  const half = Math.max(8, Math.round(count / 24)), edges = [];
  let total = 0, dark = false, before = 0;
  for (let i = 0; i < Math.min(half, count); i++) total += line[i];
  for (let i = 0; i < count; i++) {
    if (i + half < count) total += line[i + half];
    if (i - half - 1 >= 0) total -= line[i - half - 1];
    const now = line[i] - total / (Math.min(count - 1, i + half) - Math.max(0, i - half) + 1) + 2;
    if (now < 0 !== dark) { edges.push(i ? i - now / (now - before) : 0); dark = !dark; }
    before = now;
  }
  return edges;
}

// picture: { data, width, height } from a canvas. Looks along lines in 9 directions, because a tag on an ear is rarely straight.
function readTag({ data, width, height }) {
  const grey = new Float32Array(width * height), votes = new Map();
  for (let i = 0; i < grey.length; i++) grey[i] = data[i * 4] * 0.3 + data[i * 4 + 1] * 0.59 + data[i * 4 + 2] * 0.11;
  const long = Math.hypot(width, height), line = new Float32Array(Math.ceil(long));
  for (const degrees of [0, 20, 160, 40, 140, 90, 60, 120, 80]) {
    const dx = Math.cos(degrees * Math.PI / 180), dy = Math.sin(degrees * Math.PI / 180);
    for (let shift = -long / 2; shift < long / 2; shift += Math.max(4, height / 60)) {
      const x0 = width / 2 - dy * shift - dx * long / 2, y0 = height / 2 + dx * shift - dy * long / 2;
      let count = 0;
      for (let i = 0; i < long; i++) {
        let light = 0, seen = 0;
        for (let side = -1; side <= 1; side++) {  // 3 neighbours together, against camera noise
          const x = x0 + dx * i - dy * side, y = y0 + dy * i + dx * side, left = Math.floor(x), top = Math.floor(y);
          if (left < 0 || top < 0 || left >= width - 1 || top >= height - 1) continue;
          const a = x - left, b = y - top, at = top * width + left;
          light += (grey[at] * (1 - a) + grey[at + 1] * a) * (1 - b) + (grey[at + width] * (1 - a) + grey[at + width + 1] * a) * b; seen++;
        }
        if (seen) line[count++] = light / seen;
      }
      if (count < 80) continue;
      const edges = findEdges(line, count);
      const tag = readLine(edges) || readLine(edges.map(e => count - e).reverse().slice(edges.length % 2));  // or upside down
      if (!tag) continue;
      votes.set(tag, (votes.get(tag) || 0) + 1);
      if (votes.get(tag) === 2) return tag;  // two lines must agree
    }
  }
  return null;
}
