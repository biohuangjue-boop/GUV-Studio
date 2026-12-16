"use strict";
// Keep only real frames in the index. A missing value never acquires a measured size or signal.
window.GUVReviewData = (() => {
  function trackIndex(frames, visit, cacheSize = 4) {
    const spans = new Map();
    const cache = new Map();
    // Save per-version lookups. Replaying a different identity map must not mutate the original index.
    const lookups = [];
    const position = t => frames[t].sourceFrame ?? t;
    let ordered = true;
    frames.forEach((frame, t) => {
      if (t && !(position(t) > position(t - 1))) ordered = false;
      const lookup = new Map();
      lookups.push(lookup);
      frame.objects.forEach((item, i) => {
        const id = visit(item, t, i);
        if (!lookup.has(id)) {
          const runs = spans.get(id);
          if (!runs) spans.set(id, [t, t]);
          else if (runs[runs.length - 1] === t - 1) runs[runs.length - 1] = t;
          else runs.push(t, t);
        }
        lookup.set(id, item);
      });
    });
    function activate() {
      frames.forEach((frame, t) => { frame.lookup = lookups[t]; });
    }
    function get(id) {
      const runs = spans.get(id);
      if (!runs) return undefined;
      let series = cache.get(id);
      if (series) cache.delete(id);
      else {
        series = Array(frames.length).fill(null);
        for (let j = 0; j < runs.length; j += 2) {
          for (let t = runs[j]; t <= runs[j + 1]; t++) series[t] = lookups[t].get(id);
        }
      }
      cache.set(id, series);
      if (cache.size > cacheSize) cache.delete(cache.keys().next().value);
      return series;
    }
    function nearest(id, t) {
      const runs = spans.get(id);
      if (!runs || !frames[t]) return -1;
      let found = -1, delta = Infinity;
      const consider = i => {
        if (i === t) return;
        const d = Math.abs(position(i) - position(t));
        if (d < delta) { found = i; delta = d; }
      };
      // Some imported legacy projects have out-of-order source frames.
      if (!ordered) {
        for (let j = 0; j < runs.length; j += 2) {
          for (let i = runs[j]; i <= runs[j + 1]; i++) consider(i);
        }
        return found;
      }
      // Find the first run whose end is at or after t. Prefer the earlier frame for a tie.
      let lo = 0, hi = runs.length / 2;
      while (lo < hi) {
        const k = Math.floor((lo + hi) / 2);
        if (runs[2 * k + 1] < t) lo = k + 1;
        else hi = k;
      }
      const start = lo * 2;
      if (runs[start] < t) consider(t - 1);
      else if (start) consider(runs[start - 1]);
      if (runs[start] > t) consider(runs[start]);
      else if (runs[start + 1] > t) consider(t + 1);
      else if (start + 2 < runs.length) consider(runs[start + 2]);
      return found;
    }
    activate();
    return {get, nearest, activate, has: id => spans.has(id), keys: () => spans.keys()};
  }

  // Limit the number of DOM nodes, never the set of IDs eligible for lookup.
  function suggestions(index, field, text, limit = 100) {
    const query = text.trim().toUpperCase();
    const short = /^G?\d+$/.test(query);
    const matches = [];
    const exact = short ? field.key + "_G" + query.replace(/^G/, "").padStart(2, "0") : query;
    if (index.has(exact)) matches.push(exact);
    for (const id of (short ? field.series : index).keys()) {
      if (matches.length >= limit) break;
      if (id !== exact && id.toUpperCase().includes(query)) matches.push(id);
    }
    return matches;
  }
  return Object.freeze({trackIndex, suggestions});
})();
