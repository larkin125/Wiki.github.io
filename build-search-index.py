#!/usr/bin/env python3
"""Build search-index.json for the Stockton Archives static website.
Run this file from anywhere; it scans the settings folder beside this script.
"""
from pathlib import Path
from html.parser import HTMLParser
import json, re, html, sys

ROOT = Path(__file__).resolve().parent
SETTINGS = ROOT / 'settings'
OUTPUT = ROOT / 'search-index.json'

class TitleParser(HTMLParser):
    def __init__(self):
        super().__init__(); self.in_title=False; self.in_h1=False; self.title=[]; self.h1=[]
    def handle_starttag(self, tag, attrs):
        if tag.lower() == 'title': self.in_title=True
        if tag.lower() == 'h1' and not self.h1: self.in_h1=True
    def handle_endtag(self, tag):
        if tag.lower() == 'title': self.in_title=False
        if tag.lower() == 'h1': self.in_h1=False
    def handle_data(self, data):
        if self.in_title: self.title.append(data)
        if self.in_h1: self.h1.append(data)

def clean(parts):
    return re.sub(r'\\s+', ' ', ' '.join(parts)).strip()

def main():
    if not SETTINGS.is_dir():
        print(f'ERROR: Could not find: {SETTINGS}'); return 1
    records=[]
    for setting_dir in sorted(p for p in SETTINGS.iterdir() if p.is_dir()):
        articles=setting_dir/'articles'
        if not articles.is_dir(): continue
        for file in sorted(articles.rglob('*.html')):
            try:
                text=file.read_text(encoding='utf-8', errors='replace')
                parser=TitleParser(); parser.feed(text)
                title=clean(parser.h1) or clean(parser.title) or file.stem.replace('-', ' ').replace('_',' ').title()
                rel=file.relative_to(ROOT).as_posix()
                category=' / '.join(file.parent.relative_to(articles).parts)
                records.append({'title':title,'setting':setting_dir.name.replace('-',' ').title(),'category':category.replace('-',' ').title(),'path':rel})
            except OSError as exc:
                print(f'WARNING: {file}: {exc}')
    OUTPUT.write_text(json.dumps(records,ensure_ascii=False,separators=(',',':')),encoding='utf-8')
    print(f'Created {OUTPUT.name} with {len(records):,} articles.')
    print('Upload/publish search-index.json alongside index.html on GitHub Pages.')
    return 0
if __name__ == '__main__': sys.exit(main())
