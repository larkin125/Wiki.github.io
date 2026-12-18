#!/usr/bin/env python3
"""Full-refresh Obsidian HTML wiki synchroniser."""
import argparse, hashlib, html, json, re, shutil, os
from urllib.parse import unquote, urlsplit
from datetime import datetime
from pathlib import Path
from html.parser import HTMLParser
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog

SETTINGS = {
"world-of-fera":"The World of Fera", "mortal-appetite":"Mortal Appetite", "faithless":"Faithless",
"metro-of-ashes":"Metro of Ashes", "net":".Net", "void-apostasy":"Void Apostasy",
"citadel-of-darkness":"Citadel of Darkness", "tunnels-of-despair":"Tunnels of Despair",
"the-way-the-stars-fall":"The Way the Stars Fall", "dead-north":"Dead North",
"velvet-veil":"Velvet Veil", "the-long-war":"The Long War"}
DEFAULT_CATEGORIES = {
"world-of-fera": {
 "Cosmology & Religion": ["Astrology", "The Pantheon"],
 "Time & Events": ["Calendar", "Events"],
 "Items and Architecture": ["Artistic Renditions"],
 "Languages": [], "Locations": [], "Nations & Cultures": [], "Organisations": [], "People": [], "Races": [], "Sorcery": []
},
"mortal-appetite": {"Characters": [], "Locations": [], "Organisations": [], "History": [], "Objects & Places": []},
"faithless": {"Characters": [], "Locations": [], "Organisations": [], "Events": [], "Lore": []},
"dead-north": {"Characters": [], "Locations": [], "Factions": [], "Events": [], "Items": [], "Lore": []},
}
for key in SETTINGS:
    DEFAULT_CATEGORIES.setdefault(key, {"Characters": [], "Locations": [], "History": [], "Organisations": [], "Lore": []})
SKIP={".git", ".obsidian", ".trash", "__pycache__"}
MANIFEST=".wiki-import-manifest.json"
CATEGORY_FILE=".wiki-category-structure.json"

def slugify(name):
    value=str(name).replace("’", "'").replace("&", " and ").strip()
    if Path(value).suffix.lower() in (".html", ".htm"): value=Path(value).stem
    value=re.sub(r"[^\w\s-]", "", value, flags=re.UNICODE).strip().lower()
    return re.sub(r"[-\s]+", "-", value) or "untitled"

def sha(path):
    h=hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda:f.read(1024*1024), b""): h.update(chunk)
    return h.hexdigest()

def load_categories(site, setting):
    path=site/CATEGORY_FILE
    try: data=json.loads(path.read_text(encoding="utf-8"))
    except Exception: data={}
    tree=data.get(setting)
    if not isinstance(tree, dict): tree=DEFAULT_CATEGORIES.get(setting, {"Characters": []}).copy()
    # Normalise old or malformed entries while preserving user-defined names.
    clean={}
    for parent, children in tree.items():
        clean[str(parent)] = list(dict.fromkeys(str(x) for x in (children or []) if str(x).strip()))
    return clean

def save_categories(site, setting, tree):
    path=site/CATEGORY_FILE
    try: data=json.loads(path.read_text(encoding="utf-8"))
    except Exception: data={}
    data[setting]=tree
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")

def discover(src):
    if src.is_file(): return [src] if src.suffix.lower() in (".html", ".htm") else []
    return sorted(p for p in src.rglob("*") if p.is_file() and p.suffix.lower() in (".html", ".htm") and not any(x in SKIP for x in p.parts))

class Body(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False); self.active=False; self.found=False; self.parts=[]
    def handle_starttag(self, tag, attrs):
        if tag.lower()=="body" and not self.found: self.active=self.found=True
        elif self.active: self.parts.append(self.get_starttag_text())
    def handle_startendtag(self, tag, attrs):
        if self.active: self.parts.append(self.get_starttag_text())
    def handle_endtag(self, tag):
        if tag.lower()=="body" and self.active: self.active=False
        elif self.active: self.parts.append("</"+tag+">")
    def handle_data(self, data):
        if self.active: self.parts.append(data)
    def handle_entityref(self, name):
        if self.active: self.parts.append("&"+name+";")
    def handle_charref(self, name):
        if self.active: self.parts.append("&#"+name+";")
    def handle_comment(self, data):
        if self.active: self.parts.append("<!--"+data+"-->")

def body_of(raw):
    parser=Body()
    try:
        parser.feed(raw)
        if parser.found: return "".join(parser.parts)
    except Exception: pass
    return raw


class DivExtractor(HTMLParser):
    """Locate a div by attributes and return its inner HTML plus source offsets."""
    def __init__(self, source, predicate):
        super().__init__(convert_charrefs=False); self.source=source; self.predicate=predicate
        self.lines=[0]
        for m in re.finditer("\n", source): self.lines.append(m.end())
        self.stack=[]; self.result=None
    def source_offset(self):
        line,col=self.getpos(); return self.lines[line-1]+col
    def handle_starttag(self, tag, attrs):
        if tag.lower()!='div': return
        attrs=dict(attrs); start=self.source_offset(); token=self.get_starttag_text()
        node={'start':start,'inner':start+len(token),'match':self.predicate(attrs)}
        self.stack.append(node)
    def handle_startendtag(self, tag, attrs): pass
    def handle_endtag(self, tag):
        if tag.lower()!='div' or not self.stack:return
        node=self.stack.pop()
        if node['match'] and self.result is None:
            end=self.source_offset(); self.result=(self.source[node['inner']:end],node['start'],end+len('</div>'))

def extract_div(source, predicate):
    parser=DivExtractor(source,predicate)
    try: parser.feed(source)
    except Exception: pass
    return parser.result

def article_fragments(raw):
    body=body_of(raw)
    # Published Obsidian exports wrap the actual document in this element; discard
    # the application chrome, sidebars, scripts and unrelated page scaffolding.
    found=extract_div(body, lambda a:'markdown-preview-sizer' in a.get('class','').split())
    content=found[0] if found else body
    info=extract_div(content, lambda a:a.get('data-callout')=='infobox')
    infobox=''
    if info:
        infobox=info[0]
        content=content[:info[1]]+content[info[2]:]
    # Remove the exported page-title duplicate; the archive supplies its own title.
    content=re.sub(r'<h1\b[^>]*class=[\"\'][^\"\']*page-title[^\"\']*[\"\'][^>]*>.*?</h1>', '', content, count=1, flags=re.I|re.S)
    return content, infobox

def title_of(raw, fallback):
    match=re.search(r"<title[^>]*>(.*?)</title>", raw, re.I|re.S) or re.search(r"<h1[^>]*>(.*?)</h1>", raw, re.I|re.S)
    return html.unescape(re.sub(r"<.*?>", "", match.group(1))).strip() if match else fallback

def category_path(site, setting, parent, child=None):
    base=site/"settings"/setting/"articles"/slugify(parent)
    return base/slugify(child) if child else base

def page_shell(title, crumb, content, css_href, back_href, label):
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{html.escape(title)} | {html.escape(label)}</title><link rel="stylesheet" href="{css_href}"></head><body class="article-page"><header class="archive-header"><a class="archive-brand" href="{back_href}">{html.escape(label)} <span>— The Archive</span></a><nav><a href="{back_href}">Setting</a></nav></header><main class="article-shell"><p class="breadcrumb"><a href="{back_href}">{html.escape(label)}</a> / {crumb}</p><article class="article-content"><h1 class="archive-title">{html.escape(title)}</h1>{content}</article><footer class="article-footer"><a href="{back_href}">Return to {html.escape(label)}</a></footer></main></body></html>'''

def write_category_pages(site, setting, tree):
    setting_root=site/"settings"/setting
    label=SETTINGS[setting]
    for parent, children in tree.items():
        pdir=category_path(site, setting, parent); pdir.mkdir(parents=True, exist_ok=True)
        links=[]
        for child in children:
            cdir=category_path(site, setting, parent, child); cdir.mkdir(parents=True, exist_ok=True)
            child_articles=sorted(x for x in cdir.glob("*.html") if x.name!="index.html")
            entries=''.join(f'<li><a href="{html.escape(x.name)}">{html.escape(x.stem.replace("-", " ").title())}</a></li>' for x in child_articles)
            ccontent=f'<p class="article-lede">Browse the {html.escape(child)} collection.</p><h2>Articles</h2><ul>{entries or "<li>Articles imported into this section will appear here.</li>"}</ul>'
            css=Path(__cfile__).parent if False else None
            css_href=Path(__import__('os').path.relpath(site/'archive-assets/css/archive.css', cdir)).as_posix()
            back=Path(__import__('os').path.relpath(setting_root/'index.html', cdir)).as_posix()
            (cdir/'index.html').write_text(page_shell(child, f'{html.escape(parent)} / {html.escape(child)}', ccontent, css_href, back, label), encoding='utf-8')
            rel=Path(slugify(child))/'index.html'
            links.append(f'<li><a href="{rel.as_posix()}">{html.escape(child)}</a></li>')
        direct=sorted(x for x in pdir.glob("*.html") if x.name!="index.html")
        direct_links=''.join(f'<li><a href="{html.escape(x.name)}">{html.escape(x.stem.replace("-", " ").title())}</a></li>' for x in direct)
        content='<p class="article-lede">Browse this section of the archive.</p>'
        if children: content+='<h2>Subcategories</h2><ul>'+''.join(links)+'</ul>'
        content+='<h2>Articles</h2><ul>'+ (direct_links or '<li>Imported articles will appear here.</li>')+'</ul>'
        css_href=Path(__import__('os').path.relpath(site/'archive-assets/css/archive.css', pdir)).as_posix()
        back=Path(__import__('os').path.relpath(setting_root/'index.html', pdir)).as_posix()
        (pdir/'index.html').write_text(page_shell(parent, parent, content, css_href, back, label), encoding='utf-8')

def rewrite_attachment_links(content, destination, site, setting):
    """Redirect Obsidian's root-level 1.-attachments links to copied site assets."""
    target_root = site/"archive-assets"
    prefix = Path(__import__('os').path.relpath(target_root, destination.parent)).as_posix()
    # Obsidian exports commonly use 1.-attachments/name.ext, sometimes with
    # leading ./ or ../ segments. Keep query strings and fragments intact.
    pattern = re.compile(r"(['\"])([^'\"]*?)(1\.-attachments/[^'\"]+)\1")
    def replace(match):
        quote, before, attachment = match.groups()
        # Only rewrite local paths, never external URLs or data URLs.
        if re.match(r'(?i)^(?:https?:|data:|mailto:|#|//)', before):
            return match.group(0)
        clean_before = re.sub(r'^(?:\.\./|\./)+', '', before)
        if clean_before not in ('', '/'):
            return match.group(0)
        return quote + prefix + "/1.-attachments/" + attachment.split("1.-attachments/",1)[1] + quote
    return pattern.sub(replace, content)

def internal_article_targets(site, setting, files, destination_root):
    """Build a setting-local lookup from Obsidian page names to published HTML paths."""
    candidates={}
    for page in (site/"settings"/setting/"articles").rglob("*.html"):
        if page.name.lower()=="index.html": continue
        candidates.setdefault(slugify(page.stem), []).append(page)
    for source in files:
        target=destination_root/(slugify(source.name)+".html")
        candidates.setdefault(slugify(source.stem), []).append(target)
    return {key: values[0] for key,values in candidates.items() if len({str(v.resolve()) for v in values})==1}

def rewrite_internal_links(content, destination, targets):
    """Convert local Obsidian HTML/Markdown article links to published site paths."""
    pattern=re.compile(r'(?is)(\bhref\s*=\s*)(["\'])(.*?)\2')
    def replace(match):
        prefix, quote, raw_href=match.groups()
        href=html.unescape(raw_href).strip()
        if not href or href.startswith(("#", "//")) or re.match(r"(?i)^(?:https?:|mailto:|tel:|data:|javascript:)", href):
            return match.group(0)
        parts=urlsplit(href)
        path=unquote(parts.path)
        if not path or Path(path).suffix.lower() not in (".html", ".htm", ".md"):
            return match.group(0)
        target=targets.get(slugify(Path(path).name))
        if not target: return match.group(0)
        relative=Path(__import__('os').path.relpath(target, destination.parent)).as_posix()
        suffix=("?"+parts.query if parts.query else "")+("#"+parts.fragment if parts.fragment else "")
        return prefix+quote+html.escape(relative+suffix, quote=True)+quote
    return pattern.sub(replace, content)

def wrap(src, site, setting, parent, child, destination, link_targets=None):
    raw=src.read_text(encoding="utf-8", errors="replace")
    title_text=title_of(raw, src.stem); title=html.escape(title_text)
    content, infobox=article_fragments(raw)
    content=rewrite_attachment_links(content, destination, site, setting)
    infobox=rewrite_attachment_links(infobox, destination, site, setting) if infobox else ''
    content=rewrite_internal_links(content, destination, link_targets or {})
    infobox=rewrite_internal_links(infobox, destination, link_targets or {}) if infobox else ''
    label=html.escape(SETTINGS[setting])
    rel=lambda p: Path(__import__('os').path.relpath(p, destination.parent)).as_posix()
    css=rel(site/'archive-assets/css/archive.css'); setting_link=rel(site/'settings'/setting/'index.html'); home=rel(site/'index.html')
    crumb=html.escape(parent)+(f' / {html.escape(child)}' if child else '')
    infobox_html=f'<aside class="article-infobox" aria-label="Article information"><div class="infobox-heading">{title_text} · Information</div><div class="infobox-body">{infobox}</div></aside>' if infobox else ''
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{title} | {label}</title><link rel="stylesheet" href="{css}"></head><body class="article-page"><header class="archive-header"><a class="archive-brand" href="{setting_link}">{label} <span>— The Archive</span></a><nav><a href="{setting_link}">Setting</a><a href="{home}">Main Index</a></nav></header><main class="article-shell"><p class="breadcrumb"><a href="{home}">Archive</a> / <a href="{setting_link}">{label}</a> / {crumb} / {title}</p><div class="wiki-tabs" role="tablist"><a class="active" href="#article" aria-current="page">Article</a><a href="#discussion" onclick="return false" aria-disabled="true" title="Discussion is not enabled on this static archive">Discussion</a><span class="tab-spacer"></span><span class="tab-note">Archive entry</span></div><article class="article-content" id="article"><h1 class="archive-title">{title}</h1><div class="article-layout">{infobox_html}<div class="imported-article">{content}</div></div></article><footer class="article-footer"><a href="{setting_link}">Return to {label}</a></footer></main></body></html>'''

def run_import(src, site, setting, parent, child, mode, attachments_dir=None):
    files=discover(src)
    if not files: raise RuntimeError("No HTML files found.")
    if parent not in load_categories(site, setting): raise RuntimeError("Choose a category registered for this setting.")
    if child and child not in load_categories(site, setting)[parent]: raise RuntimeError("Choose a subcategory registered under the selected category.")
    stamp=datetime.now().strftime("%Y%m%d-%H%M%S"); manifest_path=site/MANIFEST
    try: manifest=json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception: manifest={}
    destination_root=category_path(site, setting, parent, child); backup_root=site/"backups"/stamp
    link_targets=internal_article_targets(site, setting, files, destination_root)
    report={"timestamp":stamp,"setting":setting,"category":parent,"subcategory":child,"created":[],"updated":[],"skipped":[],"backups":[],"missing_links":{},"assets_copied":[]}
    for source in files:
        destination=destination_root/(slugify(source.name)+".html")
        if destination.exists() and mode=="add": report["skipped"].append(str(destination)); continue
        if mode=="preview":
            (report["updated"] if destination.exists() else report["created"]).append(str(destination)); continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists():
            backup=backup_root/destination.relative_to(site); backup.parent.mkdir(parents=True, exist_ok=True); shutil.copy2(destination, backup); report["backups"].append(str(backup)); report["updated"].append(str(destination))
        else: report["created"].append(str(destination))
        destination.write_text(wrap(source, site, setting, parent, child, destination, link_targets), encoding="utf-8")
        manifest[str(destination.relative_to(site))]={"source":source.name,"sha256":sha(source),"setting":setting,"category":parent,"subcategory":child,"imported_at":datetime.now().isoformat(timespec="seconds")}
    if mode!="preview":
        # Attachments are shared by every setting, so store them once at the
        # website root rather than duplicating them inside each setting.
        copied=set()
        source_attachments=Path(attachments_dir) if attachments_dir else None
        shared_attachments=site/"archive-assets"/"1.-attachments"
        if source_attachments and source_attachments.is_dir():
            for asset in source_attachments.rglob("*"):
                if not asset.is_file() or any(x in SKIP for x in asset.parts): continue
                relative=asset.relative_to(source_attachments)
                target=shared_attachments/relative; target.parent.mkdir(parents=True, exist_ok=True)
                if not target.exists() or sha(target)!=sha(asset):
                    shutil.copy2(asset,target); copied.add(str(target))
        report["assets_copied"]=sorted(copied); manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
        reports=site/"import-reports"; reports.mkdir(exist_ok=True); (reports/("import-"+stamp+".json")).write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        write_category_pages(site, setting, load_categories(site, setting))
    return report

def match_setting(parts):
    aliases={}
    for key,label in SETTINGS.items():
        aliases[slugify(key)]=key; aliases[slugify(label)]=key
    for part in parts:
        found=aliases.get(slugify(part))
        if found: return found
    return None

def discover_export_articles(src):
    """Find articles beneath the user's settings collection, not site chrome."""
    files=discover(src)
    root=src.resolve()
    # If the user selects the whole Obsidian export, restrict imports to the
    # worlds/settings collection. If they select that collection itself, use it.
    anchor_names={"0.-worlds,-verses-&-settings", "0.-worlds,-verses-and-settings"}
    selected_parts={x.lower() for x in root.parts}
    has_anchor=any(x.lower() in anchor_names for x in root.parts)
    output=[]
    for f in files:
        rel=f.relative_to(root)
        parts=rel.parts
        if not has_anchor:
            indices=[i for i,x in enumerate(parts[:-1]) if x.lower() in anchor_names]
            if not indices: continue
            parts=parts[indices[-1]+1:]
        else:
            parts=list(parts)
        if len(parts)<3: continue
        setting_folder=parts[0]
        if setting_folder.startswith(('0.-','1.-')): continue
        # Ignore attachments and common non-article resource directories.
        if any(x.lower() in SKIP or x.lower() in {'1.-attachments','attachments','assets','css','js','scripts','images'} for x in parts[:-1]): continue
        output.append((f,parts))
    return output

def inject_generated_section(page_path, marker, section_html):
    """Replace only our generated block; preserve the author's custom landing page."""
    if not page_path.exists(): return
    text=page_path.read_text(encoding="utf-8")
    begin=f"<!-- {marker}:START -->"; finish=f"<!-- {marker}:END -->"
    block=begin+section_html+finish
    pattern=re.compile(re.escape(begin)+r".*?"+re.escape(finish),re.S)
    if pattern.search(text): text=pattern.sub(lambda m:block,text,count=1)
    else:
        for closing in (r"</footer>",r"</main>",r"</body>"):
            m=re.search(closing,text,re.I)
            if m:
                text=text[:m.start()]+block+text[m.start():]; break
        else: text+=block
    page_path.write_text(text,encoding="utf-8")


def write_nested_category_indexes(site, setting, category_paths):
    """Generate nested indexes and expose all top-level categories on the setting page."""
    setting_root=site/"settings"/setting
    label=SETTINGS.get(setting,setting.replace("-"," ").title())
    base=setting_root/"articles"
    all_paths=set()
    for parts in category_paths:
        for n in range(1,len(parts)+1): all_paths.add(tuple(parts[:n]))
    for rel_parts in sorted(all_paths,key=lambda x:(len(x),tuple(y.casefold() for y in x)),reverse=True):
        folder=base.joinpath(*(slugify(x) for x in rel_parts)); folder.mkdir(parents=True,exist_ok=True)
        child_dirs=sorted((x for x in folder.iterdir() if x.is_dir() and (x/"index.html").exists()),key=lambda x:x.name.casefold())
        articles=sorted((x for x in folder.glob("*.html") if x.name.lower()!="index.html"),key=lambda x:x.stem.casefold())
        sublinks="".join(f'<li><a href="{html.escape(x.name)}/index.html">{html.escape(x.name.replace("-"," ").title())}</a></li>' for x in child_dirs)
        links="".join(f'<li><a href="{html.escape(x.name)}">{html.escape(x.stem.replace("-"," ").title())}</a></li>' for x in articles)
        content='<p class="article-lede">Browse this section of the archive.</p>'
        if child_dirs: content+='<h2>Subcategories</h2><ul>'+sublinks+'</ul>'
        content+='<h2>Articles</h2><ul>'+(links or '<li>No articles in this section yet.</li>')+'</ul>'
        css=Path(os.path.relpath(site/"archive-assets/css/archive.css",folder)).as_posix()
        back=Path(os.path.relpath(setting_root/"index.html",folder)).as_posix()
        crumb=" / ".join(html.escape(x) for x in rel_parts)
        (folder/"index.html").write_text(page_shell(rel_parts[-1],crumb,content,css,back,label),encoding="utf-8")
    top_dirs=sorted((x for x in base.iterdir() if x.is_dir() and (x/"index.html").exists()),key=lambda x:x.name.casefold()) if base.exists() else []
    items="".join(f'<li><a href="articles/{html.escape(x.name)}/index.html">{html.escape(x.name.replace("-"," ").title())}</a></li>' for x in top_dirs)
    section='<section class="generated-category-index"><h2>Browse all categories</h2><ul>'+items+'</ul></section>'
    inject_generated_section(setting_root/"index.html","WIKI-GENERATED-CATEGORIES",section)


def run_import_all(src, site, mode="refresh", attachments_dir=None):
    """Synchronise importer-owned wiki output to the selected Obsidian export.

    Only files recorded in the importer manifest are eligible for removal.
    User-maintained setting pages, the main index, CSS, icons and other assets
    are never deleted by this synchroniser.
    """
    src, site = Path(src).resolve(), Path(site).resolve()
    if not src.is_dir() or not site.is_dir():
        raise RuntimeError("Choose an export folder and an existing website folder.")
    discovered = discover_export_articles(src)
    if not discovered:
        raise RuntimeError("No articles found under 0.-worlds,-verses-&-settings. Select either the full export root or that settings folder.")

    source_root = src
    aliases = {slugify(k): k for k in SETTINGS}
    aliases["fera-world"] = "world-of-fera"
    plans, unmapped, category_paths = [], [], {}
    for source, parts in discovered:
        setting_folder = parts[0]
        setting = aliases.get(slugify(setting_folder), slugify(setting_folder))
        label = SETTINGS.get(setting, setting_folder.replace("-", " ").replace("_", " ").title())
        if setting not in SETTINGS:
            SETTINGS[setting] = label
        folders = list(parts[1:-1])
        if not folders:
            unmapped.append(str(source))
            continue
        destination_dir = site / "settings" / setting / "articles" / Path(*(slugify(x) for x in folders))
        destination = destination_dir / (slugify(source.stem) + ".html")
        category_paths.setdefault(setting, set()).add(tuple(folders))
        plans.append((source, setting, folders, destination))
    if not plans:
        raise RuntimeError("No article files were found inside recognised setting folders.")

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_root = site / "backups" / stamp
    manifest_path = site / MANIFEST
    try:
        old_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception:
        old_manifest = {}
    if not isinstance(old_manifest, dict):
        old_manifest = {}

    # New manifest tracks generated articles, indexes and copied attachments
    # separately so stale output can be removed safely on the next refresh.
    old_managed = set()
    for section in ("articles", "indexes", "attachments"):
        values = old_manifest.get(section, {})
        if isinstance(values, dict):
            old_managed.update(values.keys())
    # Migrate older manifests, whose root keys were article paths.
    if not old_managed:
        old_managed.update(k for k, v in old_manifest.items()
                           if isinstance(k, str) and k.endswith(".html") and isinstance(v, dict))

    report = {
        "timestamp": stamp, "operation": "full-refresh",
        "scope": "all settings and nested categories",
        "created": [], "updated": [], "deleted": [], "skipped": [],
        "backups": [], "unmapped": unmapped, "assets_copied": [],
        "assets_deleted": [], "settings": {}
    }
    maps = {}
    for source, setting, folders, dest in plans:
        maps.setdefault(setting, {}).setdefault(slugify(source.stem), []).append(dest)
    maps = {k: {n: v[0] for n, v in d.items()
                if len({str(x.resolve()) for x in v}) == 1} for k, d in maps.items()}

    next_articles = {}
    for source, setting, folders, destination in plans:
        rel = destination.relative_to(site).as_posix()
        next_articles[rel] = {
            "source": str(source.relative_to(source_root)),
            "sha256": sha(source), "setting": setting,
            "category": "/".join(folders),
            "imported_at": datetime.now().isoformat(timespec="seconds")
        }
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists():
            backup = backup_root / destination.relative_to(site)
            backup.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(destination, backup)
            report["backups"].append(str(backup))
            report["updated"].append(str(destination))
        else:
            report["created"].append(str(destination))
        parent = " / ".join(folders)
        destination.write_text(
            wrap(source, site, setting, parent, None, destination, maps.get(setting, {})),
            encoding="utf-8"
        )
        report["settings"][setting] = report["settings"].get(setting, 0) + 1

    # Build category indexes and track every generated index file for later cleanup.
    next_indexes = {}
    for setting, paths in category_paths.items():
        base = site / "settings" / setting / "articles"
        all_paths = set()
        for parts in paths:
            for n in range(1, len(parts) + 1):
                all_paths.add(tuple(parts[:n]))
        for rel_parts in sorted(all_paths, key=lambda x: (len(x), tuple(y.casefold() for y in x)), reverse=True):
            folder = base.joinpath(*(slugify(x) for x in rel_parts))
            folder.mkdir(parents=True, exist_ok=True)
            child_dirs = sorted(
                (x for x in folder.iterdir() if x.is_dir() and (x / "index.html").exists()),
                key=lambda x: x.name.casefold()
            )
            articles = sorted(
                (x for x in folder.glob("*.html") if x.name.lower() != "index.html"),
                key=lambda x: x.stem.casefold()
            )
            sublinks = "".join(
                f'<li><a href="{html.escape(x.name)}/index.html">{html.escape(x.name.replace("-", " ").title())}</a></li>'
                for x in child_dirs
            )
            links = "".join(
                f'<li><a href="{html.escape(x.name)}">{html.escape(x.stem.replace("-", " ").title())}</a></li>'
                for x in articles
            )
            content = '<p class="article-lede">Browse this section of the archive.</p>'
            if child_dirs:
                content += '<h2>Subcategories</h2><ul>' + sublinks + '</ul>'
            content += '<h2>Articles</h2><ul>' + (links or '<li>No articles in this section yet.</li>') + '</ul>'
            css = Path(os.path.relpath(site / "archive-assets" / "css" / "archive.css", folder)).as_posix()
            back = Path(os.path.relpath(site / "settings" / setting / "index.html", folder)).as_posix()
            crumb = " / ".join(html.escape(x) for x in rel_parts)
            index_file = folder / "index.html"
            index_file.write_text(page_shell(rel_parts[-1], crumb, content, css, back, SETTINGS[setting]), encoding="utf-8")
            next_indexes[index_file.relative_to(site).as_posix()] = {"setting": setting, "category": "/".join(rel_parts)}

    # Refresh setting-page generated category list without replacing custom page content.
    for setting in category_paths:
        setting_root = site / "settings" / setting
        base = setting_root / "articles"
        top_dirs = sorted(
            (x for x in base.iterdir() if x.is_dir() and (x / "index.html").exists()),
            key=lambda x: x.name.casefold()
        ) if base.exists() else []
        items = "".join(
            f'<li><a href="articles/{html.escape(x.name)}/index.html">{html.escape(x.name.replace("-", " ").title())}</a></li>'
            for x in top_dirs
        )
        section = '<section class="generated-category-index"><h2>Browse all categories</h2><ul>' + items + '</ul></section>'
        inject_generated_section(setting_root / "index.html", "WIKI-GENERATED-CATEGORIES", section)

    # Copy the shared attachment tree and track exactly which files this importer owns.
    next_attachments = {}
    source_attachments = Path(attachments_dir).resolve() if attachments_dir else None
    if source_attachments:
        if not source_attachments.is_dir():
            raise RuntimeError("The selected attachments folder does not exist.")
        shared = site / "archive-assets" / "1.-attachments"
        for asset in source_attachments.rglob("*"):
            if not asset.is_file() or any(x in SKIP for x in asset.parts):
                continue
            target = shared / asset.relative_to(source_attachments)
            rel = target.relative_to(site).as_posix()
            next_attachments[rel] = {"source": str(asset), "sha256": sha(asset)}
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.exists() or sha(target) != sha(asset):
                if target.exists():
                    backup = backup_root / target.relative_to(site)
                    backup.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(target, backup)
                    report["backups"].append(str(backup))
                shutil.copy2(asset, target)
                report["assets_copied"].append(str(target))

    # Remove stale files only when the previous manifest explicitly owned them.
    next_managed = set(next_articles) | set(next_indexes) | set(next_attachments)
    for old_rel in sorted(old_managed - next_managed):
        old_path = (site / old_rel).resolve()
        try:
            old_path.relative_to(site)
        except ValueError:
            continue
        if old_path.is_file():
            backup = backup_root / old_path.relative_to(site)
            backup.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(old_path, backup)
            report["backups"].append(str(backup))
            old_path.unlink()
            report["deleted"].append(str(old_path))
            if old_rel in old_manifest.get("attachments", {}):
                report["assets_deleted"].append(str(old_path))

    # Remove empty directories under article output only; never touch setting roots.
    for setting in category_paths:
        articles_root = site / "settings" / setting / "articles"
        if articles_root.exists():
            for folder in sorted((p for p in articles_root.rglob("*") if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
                try:
                    folder.rmdir()
                except OSError:
                    pass

    manifest = {
        "version": 2, "last_sync": stamp,
        "articles": next_articles, "indexes": next_indexes,
        "attachments": next_attachments
    }
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    reports = site / "import-reports"
    reports.mkdir(exist_ok=True)
    (reports / ("import-refresh-" + stamp + ".json")).write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return report


def rollback(site, folder):
    if not folder.exists(): raise RuntimeError("Backup folder not found.")
    restored=[]
    for item in folder.rglob("*"):
        if item.is_file():
            target=site/item.relative_to(folder); target.parent.mkdir(parents=True, exist_ok=True); shutil.copy2(item,target); restored.append(str(target))
    return restored

class App:
    def __init__(self, root):
        self.root=root; root.title("Archive — Full Refresh Importer"); root.geometry("900x650"); root.minsize(760,560); root.configure(bg="#211b17")
        self.src=tk.StringVar(); self.attachments=tk.StringVar(); self.site=tk.StringVar()
        style=ttk.Style()
        try: style.theme_use("clam")
        except tk.TclError: pass
        style.configure("TFrame",background="#211b17"); style.configure("TLabel",background="#211b17",foreground="#e8dcc4",font=("Georgia",10)); style.configure("Title.TLabel",background="#211b17",foreground="#f0e6d2",font=("Georgia",22,"bold"))
        box=ttk.Frame(root,padding=18); box.pack(fill="both",expand=True)
        ttk.Label(box,text="THE ARCHIVE").pack(anchor="w")
        ttk.Label(box,text="Full Refresh Importer",style="Title.TLabel").pack(anchor="w",pady=(0,10))
        ttk.Label(box,text="Synchronise every setting, category and nested subcategory directly from your complete Obsidian export. No manual destination mapping is used.",wraplength=820).pack(anchor="w",pady=(0,14))
        self.pathrow(box,"Obsidian export folder",self.src,self.pick_src)
        self.pathrow(box,"Attachments folder (optional)",self.attachments,self.pick_attachments)
        self.pathrow(box,"Website folder (contains index.html)",self.site,self.pick_site)
        ttk.Label(box,text="Refresh behaviour",style="Title.TLabel").pack(anchor="w",pady=(16,6))
        ttk.Label(box,text="• Adds new articles and updates existing articles\n• Deletes only importer-managed articles, category indexes and synced attachments missing from the export\n• Preserves the main index, custom setting landing pages, archive CSS, icons and all unrelated website files\n• Backs up every replaced or deleted article before changing it\n• Rebuilds category indexes from the export's folder hierarchy\n• Writes a JSON report to import-reports",justify="left",wraplength=820).pack(anchor="w",pady=(0,14))
        buttons=ttk.Frame(box); buttons.pack(fill="x",pady=(0,12))
        ttk.Button(buttons,text="FULL REFRESH IMPORT",command=self.run_refresh).pack(side="left")
        ttk.Button(buttons,text="Rollback from backup…",command=self.undo).pack(side="left",padx=10)
        ttk.Label(box,text="Activity and change report").pack(anchor="w")
        self.logbox=tk.Text(box,wrap="word",height=16,bg="#171411",fg="#e7dcc5",insertbackground="#e7dcc5",relief="flat",padx=12,pady=10)
        self.logbox.pack(fill="both",expand=True,pady=(6,0))
        self.log("Ready. Select the complete export and your website folder.")
    def pathrow(self,parent,label,var,fn):
        row=ttk.Frame(parent); row.pack(fill="x",pady=5); ttk.Label(row,text=label,width=32).pack(side="left"); ttk.Entry(row,textvariable=var).pack(side="left",fill="x",expand=True,padx=8); ttk.Button(row,text="Browse…",command=fn).pack(side="right")
    def pick_src(self):
        value=filedialog.askdirectory(title="Choose the complete Obsidian export folder")
        if value:self.src.set(value)
    def pick_attachments(self):
        value=filedialog.askdirectory(title="Choose the shared 1.-attachments folder")
        if value:self.attachments.set(value)
    def pick_site(self):
        value=filedialog.askdirectory(title="Choose the website folder")
        if value:self.site.set(value)
    def log(self,message): self.logbox.insert("end",message+"\n"); self.logbox.see("end")
    def run_refresh(self):
        src=Path(self.src.get()); site=Path(self.site.get())
        attachments=Path(self.attachments.get()) if self.attachments.get().strip() else None
        if not src.is_dir() or not site.is_dir():
            messagebox.showerror("Folders required","Choose the complete Obsidian export folder and the website folder."); return
        if attachments and not attachments.is_dir():
            messagebox.showerror("Attachments folder","Choose an existing attachments folder or leave it blank."); return
        confirm=("This is a full synchronisation.\n\nNew articles will be added, existing articles updated, and previously imported articles missing from the export DELETED.\n\nEvery replaced or deleted article will be backed up first. Custom landing pages and unrelated website files will be preserved.\n\nContinue?")
        if not messagebox.askyesno("Confirm FULL REFRESH",confirm,icon="warning"): return
        try:
            result=run_import_all(src,site,"refresh",attachments)
            self.log("FULL REFRESH COMPLETE")
            self.log(f"Added: {len(result['created'])} | Updated: {len(result['updated'])} | Deleted: {len(result['deleted'])} | Unmapped: {len(result['unmapped'])}")
            self.log(f"Backups: {len(result['backups'])} | Attachments copied: {len(result['assets_copied'])}")
            for item in result['deleted']: self.log(" - DELETED: "+item)
            for item in result['unmapped']: self.log(" ! Could not map: "+item)
            self.log("Report saved in import-reports.")
            messagebox.showinfo("Full refresh complete",f"Added: {len(result['created'])}\nUpdated: {len(result['updated'])}\nDeleted: {len(result['deleted'])}\nUnmapped: {len(result['unmapped'])}\n\nBackups: {len(result['backups'])}")
        except Exception as error:
            messagebox.showerror("Full refresh failed",str(error)); self.log("ERROR: "+str(error))
    def undo(self):
        site=Path(self.site.get())
        if not site.exists(): messagebox.showerror("Website folder","Choose the website folder first."); return
        folder=filedialog.askdirectory(initialdir=str(site/"backups"),title="Choose timestamped backup")
        if folder and messagebox.askyesno("Confirm rollback","Restore backed-up files?"):
            try:self.log("Restored "+str(len(rollback(site,Path(folder))))+" file(s).")
            except Exception as error:messagebox.showerror("Rollback failed",str(error))

if __name__=="__main__":
    parser=argparse.ArgumentParser(description="Full refresh synchronisation of an Obsidian HTML export.")
    parser.add_argument("--source",type=Path); parser.add_argument("--site",type=Path)
    parser.add_argument("--attachments",type=Path,help="Optional shared attachments folder")
    args=parser.parse_args()
    if args.source and args.site:
        print(json.dumps(run_import_all(args.source,args.site,"refresh",args.attachments),indent=2,ensure_ascii=False))
    else:
        window=tk.Tk(); App(window); window.mainloop()
