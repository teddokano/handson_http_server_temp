#!/usr/bin/env python3
"""ブログ用のHTML（本編）を正として，記事のMarkdown（docs/article_draft.md）に書き戻す．

会場では受講者がMarkdownをVS Codeで読むので，HTMLで直した内容をMarkdownにも反映する必要がある．
このスクリプトは，本編のHTML（0〜6章と付録A）と付録編のHTML（付録B〜G）をMarkdownに変換し，
記事のMarkdownの本文を置き換える．

  - 先頭部分（ドラフト版メモ，<!-- CLAUDE: --> コメント，タイトル，タイトル画像）は，今のMarkdownのものを残す．
    目次（## 目次）は見出しから作り直す
  - 付録編のHTMLを指定しないときは，付録B〜Gは今のMarkdownのものを残す
  - もう一方の記事へのリンク（https://community.nxp.com/…#idx…）は，Markdownの中のリンク（#…）に戻す
  - 付録Bの「コマンド例…」の太字の段落は，Markdownの「#### コマンド例…」に戻す
  - HTMLだけの見た目の指定（✔の緑色，表の見出しの中央揃え・列の幅，URLのリンク化，
    2記事に分けた案内，「▲ 目次に戻る」，末尾の定型文）はMarkdownには入れない
  - 画像（<li-image alt="ファイル名">）は ![図番号 説明](img/ファイル名) と「**図番号** 説明」に戻す
  - コードブロックの言語（powershell，text など）は，今のMarkdownで同じ中身のコードブロックに付いているものを使う
  - 本文中の <!-- CLAUDE: --> コメントは，HTMLに無いので消える

使い方:
  python3 tools/nxp_html2md.py [本編のHTML [付録編のHTML]]
      既定は docs/blog/article_blog_main3.html と docs/blog/article_blog_appendix3.html（公開版）
  python3 tools/nxp_html2md.py --dry-run …   # 書き込まず，結果を標準出力に出す
"""
import html
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MD = ROOT / 'docs' / 'article_draft.md'
DEFAULT_HTML = ROOT / 'docs' / 'blog' / 'article_blog_main3.html'
DEFAULT_APPX = ROOT / 'docs' / 'blog' / 'article_blog_appendix3.html'

VOID = {'br', 'img', 'hr', 'li-image'}


class Node:
    def __init__(self, tag, attrs=None, parent=None):
        self.tag, self.attrs, self.parent = tag, dict(attrs or {}), parent
        self.children = []

    def text(self):
        return ''.join(c if isinstance(c, str) else c.text() for c in self.children)


class Builder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node('root')
        self.cur = self.root

    def handle_starttag(self, tag, attrs):
        n = Node(tag, attrs, self.cur)
        self.cur.children.append(n)
        if tag not in VOID:
            self.cur = n

    def handle_startendtag(self, tag, attrs):
        self.cur.children.append(Node(tag, attrs, self.cur))

    def handle_endtag(self, tag):
        if tag in VOID:
            return
        n = self.cur
        while n is not None and n.tag != tag:
            n = n.parent
        if n is not None and n.parent is not None:
            self.cur = n.parent

    def handle_data(self, data):
        self.cur.children.append(data)


def anchor_from_idx(i):
    a = i[3:] if i.startswith('idx') else i
    if re.fullmatch(r'\d+', a):
        return 'chapter' + a
    if re.fullmatch(r'[A-Z]', a):
        return 'appendix' + a
    return a


class ToMd:
    def __init__(self, code_lang):
        self.code_lang = code_lang  # コードの中身 → 言語

    # -------------------------------------------------------------- inline
    def inline(self, node):
        out = ''
        for c in node.children:
            if isinstance(c, str):
                out += c.replace('\xa0', ' ')
                continue
            t = c.tag
            if t == 'br':
                out += '\n'
            elif t == 'strong':
                inner = self.inline(c)
                m = re.fullmatch(r'(\s*)(.*?)([：:]?)(\s*)', inner, re.S)
                core, tail = m.group(2), m.group(3)
                out += m.group(1) + (f'**{core}**' if core else '') + tail + m.group(4)
            elif t == 'em':
                out += f'*{self.inline(c)}*'
            elif t == 'code':
                out += f'`{c.text()}`'
            elif t == 'a':
                href = c.attrs.get('href')
                label = self.inline(c)
                if not href:
                    out += label
                elif '#idx' in href:
                    out += f'[{label}](#{anchor_from_idx(href.split("#", 1)[1])})'
                else:
                    out += f'[{label}]({href})'
            else:  # font, span など
                out += self.inline(c)
        return out

    # -------------------------------------------------------------- blocks
    def code(self, node, indent=''):
        body = node.text().strip('\n')
        key = body.strip()
        lang = self.code_lang[key] if key in self.code_lang else self.guess_lang(body)
        lines = [f'```{lang}'] + body.split('\n') + ['```']
        return '\n'.join((indent + l) if l else l for l in lines)

    @staticmethod
    def guess_lang(body):
        return 'powershell' if body.startswith('# コマンド例') else 'text'

    def image_para(self, node):
        img = next((c for c in node.children if not isinstance(c, str) and c.tag == 'li-image'), None)
        if img is None:
            for c in node.children:
                if not isinstance(c, str) and c.tag == 'span':
                    img = next((x for x in c.children if not isinstance(x, str) and x.tag == 'li-image'), None)
        em = next((c for c in node.children if not isinstance(c, str) and c.tag == 'em'), None)
        fname = img.attrs.get('alt', '')
        if em is None:
            return f'![]({"img/" + fname})'
        cap = self.inline(em).strip()
        num, _, rest = cap.partition('：')
        alt = re.sub(r'[`*]', '', f'{num} {rest}')
        return f'![{alt}](img/{fname})\n\n**{num}** {rest}'

    def table(self, node):
        rows = []
        for tr in self.find_all(node, 'tr'):
            cells = [c for c in tr.children if not isinstance(c, str) and c.tag in ('td', 'th')]
            rows.append([self.inline(c).strip().replace('|', '\\|') for c in cells])
        if not rows:
            return ''
        # 見出し行の太字は，HTMLだけの見た目の指定なので外す
        if all(re.fullmatch(r'\*\*.*\*\*', c) for c in rows[0] if c):
            rows[0] = [c[2:-2] if c.startswith('**') else c for c in rows[0]]
        out = ['| ' + ' | '.join(rows[0]) + ' |', '|' + '---|' * len(rows[0])]
        out += ['| ' + ' | '.join(r) + ' |' for r in rows[1:]]
        return '\n'.join(out)

    @staticmethod
    def find_all(node, tag):
        res = []
        for c in node.children:
            if isinstance(c, str):
                continue
            if c.tag == tag:
                res.append(c)
            res += ToMd.find_all(c, tag)
        return res

    def lst(self, node, indent=''):
        ordered = node.tag == 'ol'
        n = int(node.attrs.get('start', 1))
        out = []
        last_width = 2
        for c in node.children:
            if isinstance(c, str):
                continue
            if c.tag == 'li':
                marker = f'{n}. ' if ordered else '- '
                n += 1
                w = len(marker)
                last_width = w
                text_parts, extra = [], []
                for x in c.children:
                    if not isinstance(x, str) and x.tag in ('ul', 'ol'):
                        extra.append(self.lst(x, indent + ' ' * w))
                    elif not isinstance(x, str) and x.tag == 'li-code':
                        text_parts.append(('code', x))
                    else:
                        text_parts.append(('inl', x))
                # 行内要素と，途中のコードブロックを順に並べる
                chunks, buf = [], Node('span')
                for kind, x in text_parts:
                    if kind == 'code':
                        if buf.children:
                            chunks.append(('t', self.inline(buf)))
                            buf = Node('span')
                        chunks.append(('c', x))
                    else:
                        buf.children.append(x)
                if buf.children:
                    chunks.append(('t', self.inline(buf)))
                pad = indent + ' ' * w
                lines = []
                first = True
                for kind, val in chunks:
                    if kind == 't':
                        val = val.strip('\n').strip()
                        if not val:
                            continue
                        tl = [l.strip() for l in val.split('\n')]
                        if first:
                            lines.append(indent + marker + tl[0])
                            lines += [pad + l for l in tl[1:]]
                            first = False
                        else:
                            lines.append('')
                            lines += [pad + l for l in tl]
                    else:
                        if first:
                            lines.append(indent + marker.rstrip())
                            first = False
                        lines.append('')
                        lines.append(self.code(val, pad))
                out.append('\n'.join(lines))
                out += extra
            elif c.tag in ('ul', 'ol'):
                # sample.html 形式（入れ子のリストが li の外にある）
                out.append(self.lst(c, indent + ' ' * last_width))
        return '\n'.join(out)

    def blocks(self, nodes):
        out = []
        for c in nodes:
            if isinstance(c, str):
                if c.strip():
                    out.append(c.strip())
                continue
            t = c.tag
            if t == 'p':
                txt = c.text().replace('\xa0', ' ').strip()
                has_img = bool(self.find_all(c, 'li-image'))
                if has_img:
                    out.append(self.image_para(c))
                elif not txt:
                    continue
                else:
                    out.append(self.inline(c).strip())
            elif t == 'li-code':
                out.append(self.code(c))
            elif t in ('ul', 'ol'):
                out.append(self.lst(c))
            elif t == 'table':
                out.append(self.table(c))
            elif t == 'blockquote':
                inner = self.blocks(c.children)
                out.append('\n'.join(('> ' + l) if l else '>' for l in inner.split('\n')))
            elif t in ('div', 'span', 'tbody'):
                out.append(self.blocks(c.children))
            else:
                out.append(self.inline(c))
        return '\n\n'.join(x for x in out if x.strip())


def code_lang_map(md):
    """今のMarkdownのコードブロック（> の中も含む）の中身 → 言語"""
    res = {}
    lines = md.split('\n')
    i = 0
    while i < len(lines):
        m = re.match(r'^(\s*(?:>\s?)?\s*)```(\w*)\s*$', lines[i])
        if m:
            prefix_len = len(m.group(1))
            lang = m.group(2)
            j = i + 1
            body = []
            while j < len(lines) and not re.match(r'^\s*(?:>\s?)?\s*```\s*$', lines[j]):
                l = lines[j]
                l = re.sub(r'^\s*>\s?', '', l) if m.group(1).strip().startswith('>') else l[prefix_len:] if l[:prefix_len].strip() == '' else l
                body.append(l)
                j += 1
            res['\n'.join(body).strip()] = lang
            i = j + 1
            continue
        i += 1
    return res


def html_sections(html_text):
    """HTMLから，章・節ごとの [level, anchor, title, [nodes]] を取り出す（目次・案内・末尾の定型文は除く）"""
    b = Builder()
    b.feed(html_text)
    sections = []
    cur = None
    started = False
    for n in b.root.children:
        if not isinstance(n, str) and n.tag == 'div' and 'pt1' in n.attrs.get('class', ''):
            h = next((x for x in n.children if not isinstance(x, str) and x.tag in ('h1', 'h2')), None)
            did = n.attrs.get('id', '')
            if did == 'idxtoc':
                started = False
                continue
            started = True
            title = ToMd({}).inline(h).strip() if h else ''
            cur = [2 if h is not None and h.tag == 'h1' else 3, anchor_from_idx(did), title, []]
            sections.append(cur)
            continue
        if not started or cur is None:
            continue
        if not isinstance(n, str) and n.tag == 'p':
            t = n.text()
            if '▲ 目次に戻る' in t:
                continue
            if t.startswith('変更履歴') or t.startswith('=====') or t.startswith('本投稿の'):
                started = False
                continue
        cur[3].append(n)
    return sections


def render(sections, conv):
    body = []
    for level, anchor, title, ns in sections:
        if level == 2 and body:
            body.append('---')
        body.append(f'<a id="{anchor}"></a>\n{"##" if level == 2 else "###"} {title}')
        blk = conv.blocks(ns)
        if blk:
            # 付録Bの「**コマンド例… （…）**」は，Markdownでは #### 見出し
            if anchor.startswith('B-') or anchor == 'appendixB':
                blk = re.sub(r'(?m)^\*\*(コマンド例[A-Z0-9.]+-\d+ .+)\*\*$', r'#### \1', blk)
            body.append(blk)
    return '\n\n'.join(body)


def convert(html_text, md_text, appx_html=None):
    conv = ToMd(code_lang_map(md_text))
    new_main = render(html_sections(html_text), conv)
    head = md_text[:md_text.index('## 目次')]
    if appx_html is not None:
        appx = render(html_sections(appx_html), conv) + '\n'
    else:
        appx = md_text[md_text.index('<a id="appendixB"></a>'):]
    full_body = new_main + '\n\n---\n\n' + appx

    # 目次を見出しから作り直す
    toc = ['## 目次', '']
    pending = None
    for l in full_body.split('\n'):
        m = re.fullmatch(r'<a id="([^"]+)"></a>', l.strip())
        if m:
            pending = m.group(1)
            continue
        h = re.match(r'^(##|###) (.+)$', l)
        if h and pending:
            toc.append(('' if h.group(1) == '##' else '  ') + f'- [{h.group(2)}](#{pending})')
        pending = None
    return head + '\n'.join(toc) + '\n\n---\n\n' + full_body


def main():
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    src = Path(args[0]) if args else DEFAULT_HTML
    appx = Path(args[1]) if len(args) > 1 else (DEFAULT_APPX if not args else None)
    md_text = MD.read_text(encoding='utf-8')
    out = convert(src.read_text(encoding='utf-8'), md_text,
                  appx.read_text(encoding='utf-8') if appx else None)
    if '--dry-run' in sys.argv:
        sys.stdout.write(out)
        return
    MD.write_text(out, encoding='utf-8')
    print(f'wrote {MD}（{src.name}{" と " + appx.name if appx else ""} から）')


if __name__ == '__main__':
    main()
