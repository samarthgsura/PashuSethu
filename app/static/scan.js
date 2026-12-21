"use strict";
// Ear tag scanner. The pictures stay on this device: nothing is uploaded, only the 12-digit number is used.
// NDDB's ear tags carry a Code 128 barcode above the two rows of 6 digits.
let closeScanner = () => {};

function picture(source, width, height, size) {  // the picture itself, made smaller if needed
  const scale = Math.min(1, size / Math.max(width, height)), canvas = document.createElement("canvas");
  canvas.width = Math.round(width * scale); canvas.height = Math.round(height * scale);
  canvas.getContext("2d", { willReadFrequently: true }).drawImage(source, 0, 0, canvas.width, canvas.height);
  return canvas;
}

let builtIn = null;  // Android phones have their own barcode reader
async function read(canvas) {  // the 12 digits, or null
  try {
    builtIn ??= (await BarcodeDetector.getSupportedFormats()).includes("code_128") ? new BarcodeDetector({ formats: ["code_128"] }) : false;
    const tag = builtIn && (await builtIn.detect(canvas)).map(b => b.rawValue.trim()).find(v => /^[0-9]{12}$/.test(v));
    if (tag) return tag;
  } catch { builtIn = false; }  // not in this browser
  return readTag(canvas.getContext("2d").getImageData(0, 0, canvas.width, canvas.height));  // barcode.js
}

async function readPhoto(file) {
  let photo;
  try { photo = await createImageBitmap(file); } catch { throw new Error("This photo could not be opened."); }
  try {
    for (const size of [1000, 1600, 600, 2400]) {
      await new Promise(next => setTimeout(next, 20));  // lets the page stay alive
      const tag = await read(picture(photo, photo.width, photo.height, size));
      if (tag) return tag;
    }
  } finally { photo.close(); }
  throw new Error("No ear tag was found in this photo. Go closer and try again.");
}

async function openScanner(use) {  // use(tag) gets the 12 digits
  closeScanner();
  const box = $("scan"), video = $("scan-video"), tell = text => { $("scan-text").textContent = t(text); };
  let open = true, stream = null;
  const free = () => { for (const track of stream?.getTracks() ?? []) track.stop(); stream = null; video.srcObject = null; };
  closeScanner = () => { if (!open) return; open = false; free(); $("scan-photo").value = ""; $("scan-photo").onchange = null; if (box.open) box.close(); };
  const finish = tag => { if (!open) return; closeScanner(); navigator.vibrate?.(80); use(tag); };
  video.hidden = true; $("scan-light").hidden = true; $("scan-light").setAttribute("aria-pressed", "false");
  tell("Starting the camera…"); box.showModal();

  $("scan-photo").onchange = async () => {
    const file = $("scan-photo").files[0];
    if (!file) return;
    tell("Reading the photo…");
    try { finish(await readPhoto(file)); } catch (e) { if (open) { tell(e.message); $("scan-photo").value = ""; } }
  };

  try {
    const camera = await navigator.mediaDevices.getUserMedia({ audio: false, video: { facingMode: "environment", width: { ideal: 1280 }, height: { ideal: 720 } } });
    stream = camera;
    if (!open) return free();  // closed while the browser was asking for permission
    video.srcObject = camera; await video.play();
  } catch { if (open) { free(); tell("The camera is not available here. Use a photo of the tag, or type the number."); } return; }
  if (!open) return;
  video.hidden = false; tell("Hold the barcode inside the frame.");
  const track = stream.getVideoTracks()[0], can = track.getCapabilities?.() ?? {};
  if (can.focusMode?.includes("continuous")) track.applyConstraints({ advanced: [{ focusMode: "continuous" }] }).catch(() => {});
  $("scan-light").hidden = !can.torch;
  $("scan-light").onclick = async () => {
    const on = $("scan-light").getAttribute("aria-pressed") !== "true";
    try { await track.applyConstraints({ advanced: [{ torch: on }] }); $("scan-light").setAttribute("aria-pressed", on); } catch { /* the phone refused: nothing to do */ }
  };
  track.onended = () => { if (open) { free(); video.hidden = true; tell("The camera is not available here. Use a photo of the tag, or type the number."); } };

  let last = null;
  while (open && stream) {
    if (video.videoWidth) {
      const tag = await read(picture(video, video.videoWidth, video.videoHeight, 1280));
      if (tag && tag === last) return finish(tag);  // read twice the same, so a blurred picture can't give a wrong number
      last = tag;
    }
    await new Promise(next => setTimeout(next, 80));
  }
}

$("scan").addEventListener("close", () => closeScanner());  // also the Esc key and the phone's back button
$("scan-close").addEventListener("click", () => closeScanner());
document.addEventListener("visibilitychange", () => { if (document.hidden) closeScanner(); });  // never film in the background
