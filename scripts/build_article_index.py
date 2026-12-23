#!/usr/bin/env python3
"""Build the cross-project reading index without changing article URLs."""
import argparse
from html import escape
import json
from pathlib import Path
import re
from html import unescape
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
BASE = "https://zipengwu.me"


def translation(path):
    return re.search(r"(?:^|[./_-])zh(?:[-_]cn|[-_]tw)?(?=[./]|$)", str(path), re.I) is not None


def title(path):
    text = path.read_text(encoding="utf-8")
    text = re.sub(r"^---\n.*?\n---\n", "", text, count=1, flags=re.S)
    match = re.search(r"^# (.+)$", text, re.M)
    if not match:
        return path.stem.replace("_", " ").replace("-", " ").strip().capitalize()
    return re.sub(r"[*`]", "", match.group(1)).strip()


def build(sources, echo_catalog=None):
    groups = []
    echo = [
        ("Time-series similarity: choosing between DTW, matrix profiles and learned representations", "/EchoTime/articles/time-series-similarity-guide.en.html", "Method selection"),
        ("What Does Similar Mean for a Time Series?", "/EchoTime/articles/what-time-series-similarity-measures.en.html", "Mechanisms, transformations and examples"),
        ("AI attention breakout analogs", "/EchoTime/blog/github_breakout_analogs.html", "Case study · Developer attention"),
        ("BTC vs VIX in 2024", "/EchoTime/blog/btc_vs_gold_under_shocks.html", "Case study · Market series"),
        ("Heatwave vs grid load", "/EchoTime/blog/heatwave_vs_grid_load.html", "Case study · Weather and energy"),
        ("Similarity lab", "/EchoTime/guide/similarity-lab.html", "Interactive method comparisons"),
    ]
    if echo_catalog:
        records = json.loads(echo_catalog.read_text())["articles"]
        discovered = []
        for record in records:
            path = record["path"]
            if not path.startswith("articles/") or ".." in Path(path).parts or urlsplit(path).scheme or not path.endswith(".html"):
                raise ValueError(f"Invalid EchoTime article path: {path}")
            if record.get("language", "en").lower().split("-")[0] != "en" or translation(path):
                continue
            discovered.append((record["title"], "/EchoTime/" + path, "Article"))
        # The deployed EchoTime catalog is the publication contract. Blog stories
        # already use standalone HTML; discover new ones from their source tree.
        stories = []
        for path in sorted((sources / "EchoTime" / "docs" / "blog").rglob("*.html")):
            if translation(path.name) or path.stem.startswith(("_", ".")) or "draft" in path.stem.lower():
                continue
            text = path.read_text(encoding="utf-8")
            heading = re.search(r"<h1\b[^>]*>(.*?)</h1>", text, re.S | re.I)
            name = unescape(re.sub(r"<[^>]+>", "", heading[1])) if heading else path.stem.replace("_", " ")
            stories.append((name.strip(), "/EchoTime/" + path.relative_to(sources / "EchoTime" / "docs").as_posix(), "Case study"))
        echo = discovered + stories + [echo[-1]]
    groups.append(("echotime", "EchoTime", "/EchoTime/", "Time-series similarity, method selection and worked examples.", [("Articles and examples", echo)]))

    detime = sources / "DeTime" / "docs"
    manifest = json.loads((ROOT / "project-docs-sources.json").read_text())
    public_paths = {key: set(value["html_pages"]) for key, value in manifest.items()}

    def published(project, source, path):
        relative = path.relative_to(source).with_suffix("").as_posix()
        output = relative + "/index.html" if path.name != "index.md" else relative[:-5] + "index.html"
        return not translation(relative) and output in public_paths[project]

    research = [(title(p), "/detime/docs/" + p.relative_to(detime).with_suffix("").as_posix() + "/", "Research guide") for folder in ["research", "articles", "guides"] for p in sorted((detime / folder).rglob("*.md")) if p.name != "index.md" and published("detime", detime, p)]
    tutorials = []
    for p in sorted((detime / "tutorials").rglob("*.md")):
        if not published("detime", detime, p):
            continue
        rel = p.relative_to(detime).with_suffix("").as_posix()
        if rel.endswith("/index"):
            rel = rel[:-5]
        else:
            rel += "/"
        tutorials.append((title(p), "/detime/docs/" + rel, "Tutorial series" if p.name == "index.md" else "Tutorial"))
    tutorials.insert(0, (title(detime / "ml-workflows.md"), "/detime/docs/ml-workflows/", "Features and forecasting workflows"))
    groups.append(("detime", "DeTime", "/detime/", "Decomposition research, Python workflows, quant research and the Hot Trend Lab.", [("Research articles", research), ("Tutorials and notebook walkthroughs", tutorials)]))

    tomc = sources / "TOMC" / "docs"
    guides = [
        ("Context Compression for LLM APIs with TOMC", "/tomc/guides/context-compression-api/", "Practical guide"),
        ("Reuse Project Notes Across Codex and Claude Code with TOMC", "/tomc/guides/shared-task-memory/", "Practical guide"),
        ("How to Measure Context Compression and AI Agent Memory", "/tomc/guides/measure-context-savings/", "Evaluation guide"),
    ]
    topics = ["context_ownership", "prompt_cache_20261017", "comparison_with_llmlingua", "readers_and_agents", "codex_retention_20261005", "method", "paper_results", "model_context_limits_20261012"]
    technical = [(title(tomc / (name + ".md")), "/tomc/docs/" + name + "/", "Technical article") for name in topics if (tomc / (name + ".md")).exists() and published("tomc", tomc, tomc / (name + ".md"))]
    more = []
    for path in sorted(tomc.rglob("*.md")):
        if path.stem in topics or path == tomc / "index.md" or not published("tomc", tomc, path):
            continue
        relative = path.relative_to(tomc).with_suffix("").as_posix()
        relative = relative[:-5] if path.name == "index.md" else relative + "/"
        more.append((title(path), "/tomc/docs/" + relative, "Documentation"))
    groups.append(("tomc", "TOMC Memory", "/tomc/", "Context compression, task memory, prompt caching and evaluation.", [("Practical guides", guides), ("Technical articles and research", technical), ("Documentation and further guides", more)]))

    rows = [row for group in groups for _, items in group[4] for row in items]
    assert len({row[1] for row in rows}) == len(rows), "Duplicate article URLs"
    schema = {"@context": "https://schema.org", "@type": "CollectionPage", "inLanguage": "en", "url": BASE + "/articles/", "name": "Articles and Tutorials | Zipeng Wu", "author": {"@id": BASE + "/#person"}, "mainEntity": {"@type": "ItemList", "itemListElement": [{"@type": "ListItem", "position": i, "name": name, "url": BASE + url} for i, (name, url, _) in enumerate(rows, 1)]}}
    sections = []
    for ident, name, url, description, categories in groups:
        content = []
        for heading, items in categories:
            lis = "\n".join(f'<li><a href="{escape(path)}">{escape(label)}</a><small>{escape(note)}</small></li>' for label, path, note in items)
            content.append(f'<h3>{heading}</h3><ul class="article-list">{lis}</ul>')
        sections.append(f'<section class="article-group" id="{ident}" aria-labelledby="{ident}-title"><h2 id="{ident}-title"><a href="{url}">{name}</a></h2><p class="article-intro">{description}</p>{"".join(content)}</section>')
    html = f'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Articles and Tutorials: EchoTime, DeTime and TOMC Memory | Zipeng Wu</title>
<meta name="description" content="Read Zipeng Wu's articles and tutorials on time-series similarity, decomposition, quant research, context compression and AI task memory.">
<link rel="canonical" href="{BASE}/articles/"><link rel="icon" href="/favicon.svg" type="image/svg+xml">
<link rel="stylesheet" href="/styles.css?v=20261223-compact"><link rel="stylesheet" href="/projects.css?v=20261223-compact">
<meta property="og:type" content="website"><meta property="og:title" content="Articles and Tutorials | Zipeng Wu"><meta property="og:url" content="{BASE}/articles/">
<meta property="og:description" content="Research articles and practical guides from EchoTime, DeTime and TOMC Memory."><meta name="twitter:card" content="summary">
<script type="application/ld+json">{json.dumps(schema, ensure_ascii=False).replace('</', '<' + chr(92) + '/')}</script></head>
<body><a class="skip-link" href="#content">Skip to main content</a>
<header class="site-header"><div class="nav-inner"><a class="brand" href="/"><img src="/assets/img/sphere.svg" width="36" height="36" alt="">Zipeng Wu</a><nav aria-label="Primary navigation"><a href="/">About</a><a href="/research.html">Research</a><a href="/news.html">News</a><a href="/publications.html">Publications</a><a href="/awards.html">Awards</a><a href="/software.html">Software</a><a class="active" aria-current="page" href="/articles/">Articles</a></nav></div></header>
<main id="content" class="page"><nav class="project-nav" aria-label="Research projects"><a href="/EchoTime/">EchoTime</a><a href="/detime/">DeTime</a><a href="/tomc/">TOMC Memory</a></nav>
<h1>Articles and tutorials</h1><p>Research explanations, method comparisons and worked examples by Zipeng Wu, across three open-source projects.</p>
<nav class="article-jump" aria-label="Article collections"><a href="#echotime">Time-series similarity</a><a href="#detime">Decomposition and workflows</a><a href="#tomc">AI context and memory</a></nav>
{"".join(sections)}
<p>Looking for installation or API details? Visit <a href="/EchoTime/guide/">EchoTime documentation</a>, <a href="/detime/docs/">DeTime documentation</a> or <a href="/tomc/docs/">TOMC Memory documentation</a>.</p>
</main><footer class="site-footer"><div class="footer-inner">By <a href="/">Zipeng Wu</a> · <a href="/software.html">Research software</a></div></footer></body></html>'''
    destination = ROOT / "articles" / "index.html"
    destination.parent.mkdir(exist_ok=True)
    destination.write_text(html, encoding="utf-8")
    print(f"Built {destination.relative_to(ROOT)} with {len(rows)} article and tutorial links")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sources", type=Path, required=True, help="Directory containing TOMC and DeTime source checkouts")
    parser.add_argument("--echo-catalog", type=Path, help="Catalog from the published EchoTime export")
    args = parser.parse_args()
    build(args.sources, args.echo_catalog)
