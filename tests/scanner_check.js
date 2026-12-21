// Draws ear tag barcodes as plain numbers and reads them with app/static/barcode.js. Started by test_scanner.py.
const fs = require("fs"), path = require("path");
const { readTag, SIGNS } = new Function(fs.readFileSync(path.join(__dirname, "../app/static/barcode.js"), "utf8") + "; return { readTag, SIGNS };")();
let seed = 7;
const random = () => (seed = seed * 16807 % 2147483647) / 2147483647;

function bars(signs, start = 105, check) {  // start, signs, check number, stop
  check ??= signs.reduce((sum, s, i) => sum + s * (i + 1), start) % 103;
  const line = Array(10).fill(0);
  for (const s of [start, ...signs, check, 106]) SIGNS[s].forEach((wide, i) => { for (let k = 0; k < wide; k++) line.push(i % 2 ? 0 : 1); });
  return [...line, 1, 1, ...Array(10).fill(0)];
}
const pairs = tag => tag.match(/../g).map(Number), letters = text => [...text].map(c => c.charCodeAt(0) - 32);

function draw(line, { turn = 0, unit = 4, noise = 0, dim = 1 } = {}) {  // a yellow tag on a dark animal
  const width = 900, height = 600, data = new Uint8ClampedArray(width * height * 4), a = turn * Math.PI / 180;
  for (let y = 0; y < height; y++) for (let x = 0; x < width; x++) {
    const along = (x - 450) * Math.cos(a) + (y - 300) * Math.sin(a), across = (y - 300) * Math.cos(a) - (x - 450) * Math.sin(a);
    const place = Math.floor(along / unit + line.length / 2), tag = place >= 0 && place < line.length && Math.abs(across) < 90;
    const light = (tag ? (line[place] && Math.abs(across) < 60 ? 25 : 205) : 60) * dim + (random() - 0.5) * noise, i = (y * width + x) * 4;
    data[i] = data[i + 1] = data[i + 2] = light; data[i + 3] = 255;
  }
  return { data, width, height };
}

const failed = [], check = (name, got, want) => { if (got !== want) failed.push(`${name}: ${got}, not ${want}`); };
for (let i = 0; i < 40; i++) {
  const tag = String(Math.floor(random() * 1e12)).padStart(12, "0");
  check("random tag", readTag(draw(bars(pairs(tag)), { turn: random() * 360, noise: 40, dim: 0.5 + random() / 2 })), tag);
}
// check numbers 99 to 102 have a second meaning inside a barcode, so they are easy to get wrong
const tried = {};
for (let n = 0; Object.keys(tried).length < 4; n++) {
  const tag = String(100000000000 + n * 7919), c = pairs(tag).reduce((sum, s, i) => sum + s * (i + 1), 105) % 103;
  if (c > 98 && !tried[c]) { tried[c] = 1; check(`check number ${c}`, readTag(draw(bars(pairs(tag)))), tag); }
}
check("set B", readTag(draw(bars(letters("123456789012"), 104), { unit: 4 })), "123456789012");
check("set B, then C", readTag(draw(bars([...letters("12"), 99, 34, 56, 78, 90, 12], 104))), "123456789012");
const good = pairs("123456789012"), right = good.reduce((sum, s, i) => sum + s * (i + 1), 105) % 103;
check("wrong check number", readTag(draw(bars(good, 105, (right + 1) % 103))), null);
check("10 digits", readTag(draw(bars(pairs("1234567890")))), null);
check("14 digits", readTag(draw(bars(pairs("12345678901234")))), null);
check("letters", readTag(draw(bars(letters("ABC123456789"), 104))), null);
check("half hidden", readTag(draw(bars(good).slice(0, 60))), null);
check("empty", readTag(draw([])), null);
for (let i = 0; i < 25; i++) check("random stripes", readTag(draw(Array.from({ length: 110 }, () => Math.round(random())), { noise: 30 })), null);
console.log(failed.length ? failed.join("\n") : "ok");
