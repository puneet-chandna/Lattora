"""A report as one self-contained HTML page: no script, no network, readable in light and dark."""
from html import escape
import re

from report_markdown import source

LIGHT = {'page': '#f9f9f9', 'card': '#ffffff', 'ink': '#191919', 'ink2': '#5c5c5c', 'grid': '#e7e7e7', 'axis': '#a8a8a8', 'link': '#1b64be',
         's1': '#257de0', 's2': '#f47230', 's3': '#00b894', 's4': '#f2a600', 's5': '#ee7fac'}
DARK = {'page': '#0b0b0b', 'card': '#191919', 'ink': '#efefef', 'ink2': '#a6a6a6', 'grid': '#303030', 'axis': '#5c5c5c', 'link': '#6aabf1',
        's1': '#338ced', 's2': '#e76624', 's3': '#00a888', 's4': '#d28e05', 's5': '#e24d8b'}
SERIES = range(1, 6)


def variables(colours):
    return ''.join(f'--{name}:{value};' for name, value in colours.items())


STYLE = (f':root{{color-scheme:light;{variables(LIGHT)}}}\n@media(prefers-color-scheme:dark){{:root{{color-scheme:dark;{variables(DARK)}}}}}\n'
         + '''*{box-sizing:border-box}
body{margin:0;background:var(--page);color:var(--ink);font:16px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:860px;margin:0 auto;padding:32px 20px 64px}
h1{font-size:1.7rem;line-height:1.25;margin:0 0 4px}
h2{font-size:1.25rem;margin:44px 0 10px}
p,li{max-width:74ch;overflow-wrap:anywhere}
li{margin:4px 0}
a{color:var(--link)}
code{font:.88em ui-monospace,Menlo,Consolas,monospace;overflow-wrap:anywhere}
pre{background:var(--card);border:1px solid var(--grid);border-radius:6px;padding:12px;overflow-x:auto}
pre code{overflow-wrap:normal}
.run,.source{color:var(--ink2);font-size:.86rem}
.from{color:var(--ink2);font-size:.82em}
.scroll{overflow-x:auto;border:1px solid var(--grid);border-radius:6px;background:var(--card);margin-top:16px}
table{border-collapse:collapse;width:100%;font-size:.86rem;font-variant-numeric:tabular-nums}
th,td{padding:6px 10px;text-align:left;border-bottom:1px solid var(--grid);vertical-align:bottom}
td{vertical-align:top}
th{font-weight:600}
tr:last-child td{border-bottom:0}
.right{text-align:right}
td{white-space:nowrap}.long{white-space:normal;overflow-wrap:anywhere;min-width:26ch}
figure{margin:22px 0;background:var(--card);border:1px solid var(--grid);border-radius:6px;padding:14px 14px 10px}
figcaption{font-weight:600;margin-bottom:8px}
figure p{margin:8px 0 0;color:var(--ink2);font-size:.86rem}
svg{display:block;width:100%;height:auto;font-family:system-ui,-apple-system,"Segoe UI",sans-serif;font-size:12px}
.ink{fill:var(--ink)}.ink2{fill:var(--ink2)}.small{fill:var(--ink2);font-size:11px}
.grid{stroke:var(--grid)}.axis{stroke:var(--axis)}
.reference{stroke:var(--ink2);stroke-width:1.5;stroke-dasharray:6 4}
.range{stroke:var(--axis);stroke-width:2}.interval{stroke:var(--ink);stroke-width:2}.mean{stroke:var(--ink);stroke-width:2}
.meanmark{fill:var(--ink);stroke:var(--card);stroke-width:1.5}
.dot{stroke:var(--card);stroke-width:1.5}.hit{fill:transparent}
.curve{fill:none;stroke-width:2;stroke-linejoin:round}.leader{fill:none;stroke-width:1}
.curve.thin{stroke-width:1.25}.between{fill:var(--s2);fill-opacity:.16}.band{fill:var(--ink2);fill-opacity:.28;stroke:var(--ink2);stroke-width:1}
''' + ''.join(f'.s{index}{{fill:var(--s{index})}}.l{index}{{stroke:var(--s{index})}}' for index in SERIES)
         + '\n@media print{body{background:#fff}main{max-width:none;padding:0}figure,tr{break-inside:avoid}}')


def inline(text):
    """Escaped text; **bold** and `code` are the only markup the statements use."""
    parts = re.split(r'(`[^`]+`)', text)
    return ''.join(f'<code>{escape(part[1:-1])}</code>' if part.startswith('`') and len(part) > 2
                   else re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>', escape(part)) for part in parts)


def link(file):
    return f'<a href="{escape(file, quote=True)}">{escape(file)}</a>'


def entry(value):
    if isinstance(value, str):
        return inline(value)
    files = dict.fromkeys(cell.table for cell in value.cells)
    return inline(value.text) + (f' <span class="from">({", ".join(map(link, files))})</span>' if files else '')


def below(value, left_out):
    """The Markdown source line with a link instead of the file name."""
    return f'<p class="source">{escape(source(value, left_out).split("`")[0])}{link(value.file)}</p>'


def style(cell, right):
    return ' class="right"' if right else ' class="long"' if len(cell) > 40 else ''


def table(value, shown=None):
    labels, numeric, rows, left_out = value.printed(shown)
    head = ''.join(f'<th scope="col"{style("", right)}>{escape(name)}</th>' for name, right in zip(labels, numeric))
    body = ''.join('<tr>' + ''.join(f'<td{style(cell, right)}>{escape(cell)}</td>' for cell, right in zip(row, numeric)) + '</tr>\n' for row in rows)
    return (f'<div class="scroll" tabindex="0" role="region" aria-label="{escape(value.title, quote=True)}"><table><thead><tr>{head}</tr></thead>\n'
            f'<tbody>{body}</tbody></table></div>\n{below(value, left_out)}')


def block(kind, value):
    if kind in ('text', 'fact'):
        return f'<p>{entry(value)}</p>'
    if kind == 'list':
        return '<ul>' + ''.join(f'<li>{entry(item)}</li>' for item in value) + '</ul>'
    if kind == 'code':
        return f'<pre><code>{escape(value)}</code></pre>'
    if kind == 'table':
        return table(value)
    if kind == 'columns':
        return table(*value)
    if kind == 'data':
        return below(value, 0)
    return (f'<figure><figcaption>{escape(value.title)}</figcaption>{value.svg}'
            + (f'<p>{escape(value.note)}</p>' if value.note else '') + f'<p>Data: {link(value.table.file)}</p></figure>')


def page(report):
    body = [f'<h1>{escape(report.title)}</h1>', f'<p class="run">Run <code>{escape(report.run_id)}</code></p>']
    for section in report.sections:
        body.append(f'<h2>{escape(section.title)}</h2>')
        body += [block(kind, value) for kind, value in section.blocks]
    return ('<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n<meta name="viewport" content="width=device-width, initial-scale=1">\n'
            f'<title>{escape(report.title)}</title>\n<style>\n{STYLE}\n</style>\n</head>\n<body>\n<main>\n' + '\n'.join(body)
            + '\n</main>\n</body>\n</html>\n')
