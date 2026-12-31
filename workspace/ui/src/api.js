// Every request that changes something carries X-Workshop, which other websites cannot send.
export async function api(method, path, body) {
  const raw = body instanceof Blob;
  let r;
  try {
    r = await fetch("/api" + path, {
      method,
      headers: { "X-Workshop": "1", ...(body && !raw ? { "Content-Type": "application/json" } : {}) },
      body: raw ? body : body ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new Error("The program is not running. Start it again.");
  }
  const data = await r.json().catch(() => ({}));
  if (!r.ok) {
    throw new Error(typeof data.detail === "string" ? data.detail : "The request was not accepted.");
  }
  return data;
}

// Pictures are made smaller and saved again, which also removes hidden data such as the location.
export async function prepare(file) {
  if (!file.type.startsWith("image/") || file.type === "image/svg+xml") return file;
  const picture = await createImageBitmap(file).catch(() => null);
  if (!picture) throw new Error(`${file.name} cannot be opened as a picture.`);
  const scale = Math.min(1, 1600 / Math.max(picture.width, picture.height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(picture.width * scale);
  canvas.height = Math.round(picture.height * scale);
  canvas.getContext("2d").drawImage(picture, 0, 0, canvas.width, canvas.height);
  return new Promise((done) => canvas.toBlob(done, "image/png"));
}

function savedReader() {
  try { return JSON.parse(localStorage.getItem("pdfReader")) || "auto"; } catch { return "auto"; }
}

export async function upload(id, list, reader) {
  const chosen = reader ?? savedReader();
  for (const file of list) {
    const data = await prepare(file);
    await api("POST", `/conversations/${id}/files?name=${encodeURIComponent(file.name)}&reader=${encodeURIComponent(chosen)}`,
      new Blob([data]));
  }
}
