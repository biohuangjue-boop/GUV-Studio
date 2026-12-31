// A single browser string cannot hold some multi-field projects. Assemble
// the four outer levels (study / fields / field / frames) incrementally.
// Parse each complete frame with native JSON.parse, including measurements,
// strings and nested contours. Never evaluate a study as JavaScript.
function studyParser() {
  const stack = [];
  let result, pending = "", quote = false, escape = false, depth = 0;
  const invalid = () => { throw new SyntaxError("Invalid study JSON"); };

  function value(item) {
    const top = stack.at(-1);
    if (!top) {
      if (result !== undefined) invalid();
      result = item;
      return;
    }
    if (top.object && (top.next === "first" || top.next === "key")) {
      if (typeof item !== "string") invalid();
      top.key = item;
      top.next = ":";
      return;
    }
    if (top.next !== "value" && !(top.next === "first" && !top.object)) invalid();
    if (top.object) {
      // Match JSON.parse for arbitrary keys, including "__proto__".
      Object.defineProperty(top.data, top.key, {
        value: item, writable: true, enumerable: true, configurable: true
      });
    } else {
      top.data.push(item);
    }
    top.next = "end";
  }

  function structural(ch) {
    const top = stack.at(-1);
    if (ch === "{" || ch === "[") {
      const object = ch === "{", data = object ? {} : [];
      value(data);
      stack.push({object, data, next: "first"});
    } else if (!top) {
      invalid();
    } else if (ch === ",") {
      if (top.next !== "end") invalid();
      top.next = top.object ? "key" : "value";
    } else if (ch === ":") {
      if (top.next !== ":") invalid();
      top.next = "value";
    } else {
      if ((top.next !== "first" && top.next !== "end") || top.object !== (ch === "}")) invalid();
      stack.pop();
    }
  }

  // A token can cross any number of transport chunks. Only keep a partial
  // token/frame between calls. Skip long JSON whitespace runs without copying.
  function write(text) {
    let start = 0;
    for (let i = 0; i < text.length; i++) {
      const c = text[i];
      if (quote) {
        if (escape) escape = false;
        else if (c === "\\") escape = true;
        else if (c === '"') quote = false;
        continue;
      }
      if (depth) {
        if (c === '"') quote = true;
        else if (c === "[" || c === "{") depth++;
        else if (c === "]" || c === "}") depth--;
        continue;
      }
      if (c === '"') { quote = true; continue; }
      const space = c === " " || c === "\n" || c === "\r" || c === "\t";
      if (!space && c !== "{" && c !== "[" && c !== "}" && c !== "]" && c !== ":" && c !== ",") continue;
      if (pending || start < i) {
        value(JSON.parse(pending + text.slice(start, i)));
        pending = "";
      }
      if (stack.length === 4 && (c === "{" || c === "[")) {
        start = i;
        depth = 1;
      } else {
        if (!space) structural(c);
        start = i + 1;
      }
    }
    if (start < text.length) pending += text.slice(start);
  }
  return {
    write,
    finish() {
      if (quote || depth || stack.length || pending || !result || typeof result !== "object" || Array.isArray(result)) invalid();
      return result;
    }
  };
}

export async function readStudy(response, progress) {
  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8", {fatal: true});
  const parser = studyParser();
  const total = Number(response.headers.get("Content-Length"));
  let bytes = 0;
  try {
    for (;;) {
      const {value, done} = await reader.read();
      if (done) break;
      bytes += value.byteLength;
      progress(bytes);
      parser.write(decoder.decode(value, {stream: true}));
    }
    if (total && total !== bytes) throw new TypeError("Incomplete study transfer");
    parser.write(decoder.decode());
    return parser.finish();
  } catch (error) {
    await reader.cancel().catch(() => {});
    throw error;
  } finally {
    reader.releaseLock();
  }
}

// Under file:// the browser cannot fetch study.js as a byte stream. Load one
// small base64 block at a time. Gzip CRC and the uncompressed length must both
// match before any measurements are displayed.
export function packedStudy(size, parts, load) {
  let index = 0;
  const stream = new ReadableStream({
    async pull(controller) {
      if (index === parts) return controller.close();
      const text = await load(index++);
      if (typeof text !== "string" || !text.length) throw new TypeError("Missing study part");
      if (typeof Uint8Array.fromBase64 === "function") {
        controller.enqueue(Uint8Array.fromBase64(text));
      } else {
        const data = atob(text), bytes = new Uint8Array(data.length);
        for (let i = 0; i < bytes.length; i++) bytes[i] = data.charCodeAt(i);
        controller.enqueue(bytes);
      }
    }
  });
  return new Response(stream.pipeThrough(new DecompressionStream("gzip")), {
    headers: {"Content-Length": String(size)}
  });
}

function loadPart(index) {
  return new Promise((resolve, reject) => {
    const tag = document.createElement("script");
    tag.src = "data/offline/" + String(index).padStart(6, "0") + ".js";
    delete window.GUV_OFFLINE_PART;
    tag.onload = () => {
      const data = window.GUV_OFFLINE_PART;
      delete window.GUV_OFFLINE_PART;
      tag.remove();
      resolve(data);
    };
    tag.onerror = () => { tag.remove(); reject(new TypeError("Study part unavailable")); };
    document.head.append(tag);
  });
}

function startOfflineStudy(size, parts) {
  const response = () => packedStudy(size, parts, loadPart);
  // The main viewer has its own progress, retry and component error handling.
  if (document.getElementById("review-bootstrap")) {
    window.GUVOfflineStudy = {response, readStudy};
    return;
  }
  startStudyPage(response);
}

// The preview, analysis table and export pages share the same stream.
function startStudyPage(response) {
  let size = 0;
  const status = document.createElement("div");
  status.setAttribute("role", "status");
  status.style.cssText = "position:fixed;inset:0;z-index:10000;background:#eff5f5;color:#163849;padding:12vh 8vw";
  const en = document.documentElement.lang === "en";
  const update = n => { status.textContent = (en ? "Opening project " : "正在读取项目 ") + (size ? Math.floor(n * 100 / size) : 0) + "%"; };
  update(0);
  document.body.append(status);
  (async () => {
    try {
      const study = await response();
      if (!study.ok) throw new TypeError("Study unavailable");
      size = Number(study.headers.get("Content-Length"));
      window.GUV_STUDY = await readStudy(study, update);
      for (const entry of document.querySelectorAll("script[data-guv-src]")) {
        await new Promise((resolve, reject) => {
          const script = document.createElement("script");
          script.src = entry.dataset.guvSrc;
          script.onload = resolve;
          script.onerror = reject;
          document.head.append(script);
        });
      }
      status.remove();
    } catch {
      status.textContent = en
        ? "Unable to load this project. Extract all files, or open the project in GUV Studio."
        : "无法读取项目。请完整解压，或从 GUV Studio 打开项目。";
    }
  })();
}
