// Copies third-party browser assets into static/vendor and builds the icon subset used by templates.
import { cpSync, mkdirSync, readFileSync, readdirSync, statSync, writeFileSync } from "node:fs";
import { join } from "node:path";

const nm = "node_modules";
const out = "static/vendor";
mkdirSync(`${out}/fonts`, { recursive: true });
const copy = (src, dst) => cpSync(join(nm, src), join(out, dst));

copy("htmx.org/dist/htmx.min.js", "htmx.min.js");
copy("alpinejs/dist/cdn.min.js", "alpine.min.js");
copy("echarts/dist/echarts.min.js", "echarts.min.js");
copy("fullcalendar/index.global.min.js", "fullcalendar.min.js");
copy("@fullcalendar/core/locales/ar.global.min.js", "fullcalendar-ar.min.js");
for (const w of [400, 500, 600]) {
  copy(`@fontsource/ibm-plex-sans-arabic/files/ibm-plex-sans-arabic-arabic-${w}-normal.woff2`, `fonts/ibm-plex-sans-arabic-arabic-${w}-normal.woff2`);
  copy(`@fontsource/ibm-plex-sans/files/ibm-plex-sans-latin-${w}-normal.woff2`, `fonts/ibm-plex-sans-latin-${w}-normal.woff2`);
}

// Icon subset: every name passed to {% icon "..." %} or icon="..." in templates and Python.
const used = new Set(["circle", "trending-up", "trending-down", "chevron-left", "chevron-right"]);
const walk = (dir) => {
  for (const f of readdirSync(dir)) {
    const p = join(dir, f);
    if (f === "node_modules" || f.startsWith(".")) continue;
    if (statSync(p).isDirectory()) walk(p);
    else if (/\.(html|py)$/.test(f)) {
      const text = readFileSync(p, "utf8");
      for (const m of text.matchAll(/icon\s+["']([a-z0-9-]+)["']/g)) used.add(m[1]);
      for (const m of text.matchAll(/["']([a-z0-9]+(?:-[a-z0-9]+)*)["'],\s*["'][a-z_]+:[a-z_]+["']/g)) used.add(m[1]);
      for (const m of text.matchAll(/icon\s*[=:]\s*["']([a-z0-9-]+)["']/g)) used.add(m[1]);
      for (const m of text.matchAll(/["']icon["']\s*:\s*["']([a-z0-9-]+)["']/g)) used.add(m[1]);
      for (const m of text.matchAll(/\(\s*_\([^)]*\),\s*["']([a-z0-9-]+)["']/g)) used.add(m[1]);
    }
  }
};
walk("templates");
walk("apps");
const icons = {};
for (const name of used) {
  try {
    const svg = readFileSync(join(nm, "lucide-static/icons", `${name}.svg`), "utf8");
    icons[name] = svg.slice(svg.indexOf(">", svg.indexOf("<svg")) + 1, svg.lastIndexOf("</svg>"))
      .replace(/\s*\n\s*/g, "").trim();
  } catch { /* not a lucide icon name */ }
}
writeFileSync("apps/core/icons.json", JSON.stringify(icons, Object.keys(icons).sort()));
console.log(`vendored assets, ${Object.keys(icons).length} icons`);
