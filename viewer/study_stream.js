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
