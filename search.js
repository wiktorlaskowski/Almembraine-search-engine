// Loads the crawler's index.json and renders ranked results based on the
// `q` URL parameter. Supports `&lucky=1` to redirect to the best hit, and
// `&tab=images` to switch to image-search mode.

(function () {
    const params = new URLSearchParams(location.search);
    const query = (params.get("q") || "").trim();
    const lucky = params.get("lucky") === "1";
    const tab = params.get("tab") === "images" ? "images" : "web";

    const input = document.getElementById("searchquery");
    if (input) input.value = query;

    const info = document.getElementById("results-info");
    const list = document.getElementById("results");
    const tabs = document.getElementById("tabs");

    if (tabs) renderTabs(tabs, query, tab);

    if (!query) {
        info.textContent = "Type something to search.";
        return;
    }

    document.title = `${query} — Ambriant`;

    fetch("index.json")
        .then(r => {
            if (!r.ok) throw new Error("HTTP " + r.status);
            return r.arrayBuffer();
        })
        .then(buf => JSON.parse(new TextDecoder("utf-8").decode(buf)))
        .then(pages => {
            if (tab === "images") {
                renderImageResults(pages, query);
                return;
            }

            const results = rank(pages, query);
            if (lucky && results.length) {
                location.href = results[0].url;
                return;
            }

            info.textContent = `About ${results.length} result${results.length === 1 ? "" : "s"} for "${query}"`;

            const frag = document.createDocumentFragment();
            for (const r of results.slice(0, 50)) {
                frag.appendChild(renderResult(r, query));
            }
            list.appendChild(frag);

            if (!results.length) {
                const li = document.createElement("li");
                li.className = "no-results";
                li.textContent = "No matches found.";
                list.appendChild(li);
            }
        })
        .catch(err => {
            info.textContent = "Failed to load search index: " + err.message;
        });

    function renderTabs(host, q, current) {
        host.innerHTML = "";
        const make = (label, t) => {
            const a = document.createElement("a");
            a.className = "tab" + (t === current ? " tab-active" : "");
            const url = new URL(location.href);
            url.searchParams.set("q", q);
            if (t === "web") url.searchParams.delete("tab");
            else url.searchParams.set("tab", t);
            url.searchParams.delete("lucky");
            a.href = url.pathname + url.search;
            a.textContent = label;
            host.appendChild(a);
        };
        make("All", "web");
        make("Images", "images");
    }

    const STOPWORDS = new Set([
        "a","an","the","and","or","of","to","in","on","for","is","are",
        "was","were","be","by","with","as","at","it","this","that",
        "from","but","if","so","do","does","i","you","we","they",
        "he","she","my","your","our","their"
    ]);

    function tokenize(s) {
        return (s || "")
            .toLowerCase()
            .split(/[^a-z0-9]+/i)
            .filter(t => t.length > 1);
    }

    // Drop stopwords, but keep them if the whole query is stopwords.
    function queryTerms(q) {
        const raw = tokenize(q);
        const filtered = raw.filter(t => !STOPWORDS.has(t));
        return filtered.length ? filtered : raw;
    }

    // Crude singular/plural variants so "cats" matches "cat" and vice versa.
    function variants(t) {
        const v = new Set([t]);
        if (t.length > 3) {
            if (t.endsWith("ies")) v.add(t.slice(0, -3) + "y");
            else if (t.endsWith("es") && t.length > 4) v.add(t.slice(0, -2));
            else if (t.endsWith("s")) v.add(t.slice(0, -1));
            else {
                v.add(t + "s");
                if (t.endsWith("y")) v.add(t.slice(0, -1) + "ies");
            }
        }
        return [...v];
    }

    // Count whole-word matches of `needle` in `haystack`. Far more precise
    // than substring matching: searching for "cat" no longer hits "category".
    function wordHits(haystack, needle) {
        if (!needle) return 0;
        // Escape regex specials in the term.
        const esc = needle.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
        const re = new RegExp("(?:^|[^a-z0-9])" + esc + "(?![a-z0-9])", "gi");
        let count = 0;
        while (re.exec(haystack) !== null) count++;
        return count;
    }

    // Best whole-word/partial hit count among a term's variants.
    function bestHits(haystack, term) {
        const vs = variants(term);
        let best = 0;
        for (const v of vs) {
            const h = wordHits(haystack, v);
            if (h > best) best = h;
        }
        return best;
    }

    function rank(pages, q) {
        const terms = queryTerms(q);
        if (!terms.length) return [];

        const phrase = terms.join(" ");
        const scored = [];

        for (const p of pages) {
            const title = (p.title || "").toLowerCase();
            const desc = (p.description || "").toLowerCase();
            const text = (p.text || "").toLowerCase();
            const kws = (p.keywords || []).join(" ").toLowerCase();
            let host = "", path = "";
            try {
                const u = new URL(p.url);
                host = u.hostname.toLowerCase().replace(/^www\./, "");
                path = u.pathname.toLowerCase();
            } catch { /* ignore */ }

            // Length-normalization factor (BM25-ish): long text shouldn't
            // dominate just by repeating a term.
            const textLen = Math.max(text.length, 1);
            const lenNorm = 1 / (1 + Math.log10(1 + textLen / 1000));

            let score = 0;
            let matchedTerms = 0;
            const hitPositions = [];

            for (const t of terms) {
                let termHit = 0;

                const titleHits = bestHits(title, t);
                if (titleHits) termHit += 25 + Math.min(titleHits - 1, 3) * 4;
                else if (title.includes(t)) termHit += 6;

                const descHits = bestHits(desc, t);
                if (descHits) termHit += 10;

                if (bestHits(kws, t)) termHit += 8;

                // Hostname token match is a very strong signal.
                if (bestHits(host, t)) termHit += 30;
                else if (host.includes(t)) termHit += 10;

                if (bestHits(path, t)) termHit += 5;

                // Body text with sub-linear scaling.
                const textHits = bestHits(text, t);
                if (textHits) termHit += (3 + Math.log2(1 + textHits) * 4) * lenNorm;

                if (termHit > 0) {
                    matchedTerms++;
                    const pos = text.indexOf(t);
                    if (pos !== -1) hitPositions.push(pos);
                }
                score += termHit;
            }

            if (matchedTerms === 0) continue;

            // Coverage matters a lot — pages matching all terms beat those matching one.
            const coverage = matchedTerms / terms.length;
            score *= (0.4 + 0.6 * coverage) * matchedTerms;
            if (matchedTerms === terms.length && terms.length > 1) score *= 1.4;

            // Exact phrase bonuses.
            if (terms.length > 1) {
                if (title.includes(phrase)) score += 100;
                if (desc.includes(phrase)) score += 40;
                if (text.includes(phrase)) score += 25;
                if (kws.includes(phrase)) score += 20;
            }

            // Exact title match.
            if (title === phrase || title === q.toLowerCase().trim()) score += 150;
            // Title-starts-with bonus.
            if (title.startsWith(terms[0])) score += 25;

            // Proximity bonus: terms appearing near each other in text.
            if (hitPositions.length > 1) {
                hitPositions.sort((a, b) => a - b);
                const span = hitPositions[hitPositions.length - 1] - hitPositions[0];
                if (span < 200) score += 15;
                else if (span < 1000) score += 6;
            }

            // Penalize thin pages.
            if (text.length < 200) score *= 0.5;
            else if (text.length < 500) score *= 0.8;

            // Prefer shallow / root-ish URLs.
            const depth = (path.replace(/\/$/, "").match(/\//g) || []).length;
            if (depth === 0 || depth === 1) score *= 1.1;
            else if (depth > 4) score *= 0.8;
            else if (depth > 6) score *= 0.6;

            scored.push({ ...p, _score: score });
        }

        scored.sort((a, b) => b._score - a._score);
        return scored;
    }

    function renderResult(r, q) {
        const li = document.createElement("li");
        li.className = "result";

        const header = document.createElement("div");
        header.className = "result-header";

        if (r.icon) {
            const icon = document.createElement("img");
            icon.className = "result-icon";
            icon.src = r.icon;
            icon.alt = "";
            icon.loading = "lazy";
            icon.referrerPolicy = "no-referrer";
            icon.onerror = () => icon.remove();
            header.appendChild(icon);
        }

        const meta = document.createElement("div");
        meta.className = "result-meta";

        const urlEl = document.createElement("div");
        urlEl.className = "result-url";
        try {
            urlEl.textContent = new URL(r.url).hostname;
        } catch {
            urlEl.textContent = r.url;
        }

        meta.appendChild(urlEl);
        header.appendChild(meta);

        const a = document.createElement("a");
        a.href = r.url;
        a.className = "result-title";
        a.textContent = r.title || r.url;

        const body = document.createElement("div");
        body.className = "result-body";

        const snippet = document.createElement("div");
        snippet.className = "result-snippet";
        snippet.textContent = makeSnippet(r, q);
        body.appendChild(snippet);

        if (r.screenshot) {
            const previewLink = document.createElement("a");
            previewLink.href = r.url;
            previewLink.className = "result-preview";

            const preview = document.createElement("img");
            preview.src = r.screenshot;
            preview.alt = "";
            preview.loading = "lazy";
            preview.onerror = () => previewLink.remove();
            previewLink.appendChild(preview);
            body.appendChild(previewLink);
        }

        li.appendChild(header);
        li.appendChild(a);
        li.appendChild(body);
        return li;
    }

    function makeSnippet(r, q) {
        const text = r.description || r.text || "";
        if (!text) return "";
        const terms = tokenize(q);
        const lower = text.toLowerCase();
        let pos = -1;
        for (const t of terms) {
            const i = lower.indexOf(t);
            if (i !== -1 && (pos === -1 || i < pos)) pos = i;
        }
        if (pos === -1) return text.slice(0, 200) + (text.length > 200 ? "…" : "");
        const start = Math.max(0, pos - 80);
        const end = Math.min(text.length, pos + 160);
        return (start > 0 ? "…" : "") + text.slice(start, end) + (end < text.length ? "…" : "");
    }

    // --- Image search ------------------------------------------------------

    // Heuristic: filter out images that are clearly chrome/icons/logos
    // (sprites, 1px trackers, wordmarks, social-share icons, etc.).
    function looksLikeChrome(img) {
        const src = (img.src || "").toLowerCase();
        const alt = (img.alt || "").toLowerCase();
        if (!src) return true;
        if (src.startsWith("data:")) return true;
        if (/(sprite|icon|logo|favicon|wordmark|avatar|emoji|pixel|tracker|spacer|blank|placeholder|loading|spinner)/.test(src)) return true;
        if (/(\b1x1\b|transparent)/.test(src)) return true;
        if (/\.svg(\?|$)/.test(src) && alt.length < 3) return true;
        return false;
    }

    function imageTokensFromSrc(src) {
        try {
            const u = new URL(src, location.href);
            const file = u.pathname.split("/").pop() || "";
            const base = file.replace(/\.[a-z0-9]+$/i, "");
            // Split on common separators used in CDN paths.
            return base.toLowerCase().split(/[-_.+%]+/).filter(t => t.length > 1).join(" ");
        } catch {
            return "";
        }
    }

    function renderImageResults(pages, q) {
        const terms = queryTerms(q);
        if (!terms.length) {
            info.textContent = "Type something to search.";
            return;
        }
        const phrase = terms.join(" ");
        const hits = [];
        const seen = new Set();

        for (const p of pages) {
            if (!Array.isArray(p.images) || !p.images.length) continue;

            const title = (p.title || "").toLowerCase();
            const desc = (p.description || "").toLowerCase();
            const kws = (p.keywords || []).join(" ").toLowerCase();
            let host = "";
            try { host = new URL(p.url).hostname.toLowerCase().replace(/^www\./, ""); } catch {}

            // Per-page signal: how relevant the host page is to the query.
            let pageScore = 0;
            let pageMatches = 0;
            for (const t of terms) {
                let s = 0;
                if (bestHits(title, t)) s += 8;
                if (bestHits(desc, t)) s += 4;
                if (bestHits(kws, t)) s += 3;
                if (bestHits(host, t)) s += 5;
                if (s > 0) pageMatches++;
                pageScore += s;
            }
            if (title.includes(phrase)) pageScore += 20;

            for (const img of p.images) {
                if (looksLikeChrome(img)) continue;
                if (!img.src) continue;

                const key = img.src;
                if (seen.has(key)) continue;

                const alt = (img.alt || "").toLowerCase();
                const fileTokens = imageTokensFromSrc(img.src);
                const imgText = alt + " " + fileTokens;

                let imgScore = 0;
                let imgMatches = 0;
                for (const t of terms) {
                    let s = 0;
                    const ah = bestHits(alt, t);
                    if (ah) s += 30 + Math.min(ah - 1, 2) * 5;
                    else if (alt.includes(t)) s += 8;
                    const fh = bestHits(fileTokens, t);
                    if (fh) s += 15;
                    if (s > 0) imgMatches++;
                    imgScore += s;
                }

                // Require the image OR its host page to actually match the query.
                if (imgMatches === 0 && pageMatches < terms.length) continue;
                // Skip when neither image nor page has any signal.
                if (imgMatches === 0 && pageScore === 0) continue;

                let score = imgScore + pageScore * 0.5;

                // Phrase in alt is gold.
                if (terms.length > 1 && alt.includes(phrase)) score += 60;
                // All query terms present in image's own text.
                if (imgMatches === terms.length) score *= 1.5;
                // Penalize images with no alt text — they're usually decorative.
                if (!alt) score *= 0.6;
                // Penalize very short alt that's just a single generic word.
                if (alt && alt.length < 4 && imgMatches === 0) score *= 0.5;

                if (score <= 0) continue;

                seen.add(key);
                hits.push({ ...img, page: p, _score: score });
            }
        }

        hits.sort((a, b) => b._score - a._score);
        const top = hits.slice(0, 200);

        info.textContent = `About ${hits.length} image${hits.length === 1 ? "" : "s"} for "${q}"`;

        list.classList.add("image-grid");

        const frag = document.createDocumentFragment();
        for (const h of top) frag.appendChild(renderImageTile(h));
        list.appendChild(frag);

        if (!top.length) {
            const li = document.createElement("li");
            li.className = "no-results";
            li.textContent = "No images found.";
            list.appendChild(li);
        }
    }

    function renderImageTile(h) {
        const li = document.createElement("li");
        li.className = "image-tile";

        const a = document.createElement("a");
        a.href = h.page.url;
        a.title = h.alt || h.page.title || "";

        const img = document.createElement("img");
        img.src = h.src;
        img.alt = h.alt || "";
        img.loading = "lazy";
        img.referrerPolicy = "no-referrer";
        img.onerror = () => li.remove();

        const caption = document.createElement("div");
        caption.className = "image-caption";
        try {
            caption.textContent = new URL(h.page.url).hostname;
        } catch {
            caption.textContent = h.page.url;
        }

        a.appendChild(img);
        li.appendChild(a);
        li.appendChild(caption);
        return li;
    }
})();
