// Cloudflare Pages router for the PolicyCheck demo sites.
// pc-<site>.<domain>/<path>  ->  static files in /<site>/<path>   (no server; files only)
const SITES = new Set(__SITES__);
const REDIRECTS = new Set([301, 302, 303, 307, 308]);
const notFound = () => new Response("Not found", { status: 404, headers: { "content-type": "text/plain" } });

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const host = (request.headers.get("host") || url.hostname).split(":")[0].toLowerCase();
    const label = host.split(".")[0];
    const site = label.startsWith("pc-") ? label.slice(3) : "";
    if (!SITES.has(site)) {
      return new Response("PolicyCheck demo sites: see https://policychecker.highoncaffiene.com/", { status: 404 });
    }
    let path;
    try {
      path = decodeURIComponent(url.pathname);
    } catch {
      return new Response("bad path", { status: 400 });
    }
    // Decoded, so "%2e%2e" cannot climb into another site's folder.
    if (path.includes("..") || path.includes("\\") || path.includes("\0") || path.includes("//")) {
      return new Response("bad path", { status: 400 });
    }
    if (path.endsWith("/")) path += "index.html";
    // Pages' pretty-URL redirects (x.html -> x, dir/index.html -> dir/) would leak the folder name,
    // so ask for each page under its pretty name directly.
    const pretty = path.endsWith("/index.html") ? path.slice(0, -"index.html".length) : path.replace(/\.html$/, "");
    const target = new URL("/" + site + pretty, url.origin);
    if (!target.pathname.startsWith("/" + site + "/")) return new Response("bad path", { status: 400 });
    const res = await env.ASSETS.fetch(new Request(target, request));
    if (REDIRECTS.has(res.status) && res.headers.has("Location")) {
      const dest = new URL(res.headers.get("Location"), target);
      if (dest.origin !== url.origin || !(dest.pathname + "/").startsWith("/" + site + "/")) return notFound();
      const rest = dest.pathname.slice(site.length + 1) || "/";
      return Response.redirect(new URL(rest + dest.search, url.origin).toString(), res.status);
    }
    if (res.status === 404 || (res.status >= 300 && res.status !== 304)) return notFound();
    const out = new Response(res.body, res);
    out.headers.set("X-Robots-Tag", "noindex");     // made-up test shops: keep them out of search engines
    return out;
  },
};
