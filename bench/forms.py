from dataclasses import dataclass
from html import escape
from urllib.parse import urlencode

from workshop_db import WorkshopError


@dataclass(frozen=True, slots=True)
class InspectionForm:
    inspection: str | None
    edition: str
    members: tuple[str, ...]


def field(fields, name, *, required=True):
    values = fields.get(name, [])
    if not values and not required:
        return None
    if len(values) != 1 or not values[0]:
        raise WorkshopError(f'请填写一项 {name}。')
    return values[0]


def parse_inspection_form(fields, *, submitting=False):
    return InspectionForm(
        field(fields, 'inspection', required=submitting),
        field(fields, 'edition'),
        tuple(fields.get('seam', ())),
    )


def text(value):
    return escape(str(value), quote=True)


def link(label, path, **query):
    suffix = '?' + urlencode(query) if query else ''
    return f'<a href="{text(path + suffix)}">{text(label)}</a>'


def page(title, body):
    return f'''<!doctype html>
<html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{text(title)} · 方片工坊</title>
<style>
:root {{color-scheme:light; font-family:system-ui,sans-serif; color:#29211b; background:#f7f1e7}}
body {{margin:0}} main {{width:min(52rem,calc(100% - 2.5rem)); margin:2rem auto 4rem}}
nav {{padding-block:.8rem; border-bottom:1px solid #baaa95}} h1 {{font-size:clamp(1.8rem,5vw,2.8rem)}}
section,fieldset {{background:#fffaf2; border:1px solid #cbbba6; border-radius:.5rem; padding:1rem; margin:1rem 0; min-width:0}}
a {{color:#075954; text-underline-offset:.2em}} label {{display:block; margin:.5rem 0}}
input,textarea,button {{font:inherit}} input:not([type=checkbox]),textarea {{box-sizing:border-box; width:100%; padding:.45rem}}
textarea {{min-height:8rem; font-family:monospace}} button {{padding:.6rem 1rem; margin:.45rem 0; border:0; border-radius:.3rem; background:#075954; color:#fff}}
table {{border-collapse:collapse; width:100%}} td,th {{padding:.45rem; text-align:left; border-bottom:1px solid #dfd3c2}}
li {{margin:.3rem 0}} code {{overflow-wrap:anywhere}} .status {{border-left:.3rem solid #a45c31; padding-left:.8rem}}
</style>
<main><nav>{link('方片工坊', '/')}</nav><h1>{text(title)}</h1>{body}</main></html>'''


def hidden(name, value):
    return f'<input type="hidden" name="{text(name)}" value="{text(value)}">'


def render_grid(cells):
    rows = []
    for cell in cells:
        tile = '空槽' if cell.tile is None else cell.tile
        rows.append(
            f'<tr><th scope="row">{text(cell.name)}</th><td>{cell.row}, {cell.column}</td>'
            f'<td>{text(tile)}</td><td>{text(cell.marker or "—")}</td></tr>'
        )
    return (
        '<table><thead><tr><th>格位</th><th>行、列</th><th>方片</th><th>标记</th></tr></thead>'
        '<tbody>' + ''.join(rows) + '</tbody></table>'
    )


def render_members(members):
    return '<ul>' + ''.join(f'<li><code>{text(member)}</code></li>' for member in members) + '</ul>'


def render_worksheet(view, banner=''):
    edition = view.edition
    draft = view.draft
    selected = set(draft.seams) if draft else set()
    parts = [banner, f'<p>板号 {link(edition.board, "/boards", board=edition.board)}</p>', render_grid(edition.cells)]
    if not edition.seams:
        parts.append('<p>这张校样没有可核接缝。</p>')
        return page(f'校样 {edition.id}', ''.join(parts))
    names = {cell.coordinate: cell.name for cell in edition.cells}
    controls = []
    for seam in edition.seams:
        first, second = seam.endpoints
        checked = ' checked' if seam.id in selected else ''
        controls.append(
            f'<label><input type="checkbox" name="seam" value="{text(seam.id)}"{checked}> '
            f'{text(names[first])} ↔ {text(names[second])} <code>{text(seam.id)}</code></label>'
        )
    parts.append('<form id="preview" method="post" action="/worksheet/preview"><fieldset><legend>同次实核</legend>')
    parts.append(hidden('edition', edition.id))
    if draft:
        parts.append(hidden('inspection', draft.id))
    parts.extend(controls)
    parts.append('</fieldset><button type="submit">预览所选接缝</button></form>')
    return page(f'校样 {edition.id}', ''.join(parts))


def _original_group(draft):
    return (
        f'<p>实核 {text(draft.id)} · {link(draft.edition, "/worksheet", edition=draft.edition)}</p>'
        '<h2>原实核组</h2>' + render_members(draft.seams)
    )


def _submit_form(draft, label):
    fields = hidden('inspection', draft.id) + hidden('edition', draft.edition)
    fields += ''.join(hidden('seam', seam) for seam in draft.seams)
    return (
        '<form id="submit" method="post" action="/submit">' + fields
        + f'<button type="submit">{text(label)}</button></form>'
    )


def render_inspection_preview(view):
    draft = view.draft
    body = _original_group(draft) + _submit_form(draft, '正式提交')
    body += link('调整本笔预览', '/worksheet', edition=draft.edition, inspection=draft.id)
    return page('实核预览', body)


def render_pending_form(view):
    body = _original_group(view.draft) + f'<p class="status">{text(view.message)}</p>'
    if view.target_groups:
        groups = ''.join(f'<li>{render_members(group)}</li>' for group in view.target_groups)
        body += f'<h2>可能的完整目标组</h2><ul id="target-groups">{groups}</ul>'
    body += _submit_form(view.draft, '按原组续交')
    body += link('保存此办理页', '/inspection', inspection=view.draft.id)
    title = '待核' if view.status == 'pending' else '拒签'
    return page(title, body)
