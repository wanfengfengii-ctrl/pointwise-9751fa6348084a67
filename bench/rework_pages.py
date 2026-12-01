"""返工页 HTML 渲染：派单表单、在办单状态、开工/完工办理与冲突现况。"""

from bench.forms import hidden, link, page, text


def _seam_label(edition, seam_id):
    seam = next((item for item in edition.seams if item.id == seam_id), None)
    if seam is None:
        return seam_id
    names = {cell.coordinate: cell.name for cell in edition.cells}
    first, second = seam.endpoints
    return f'{names.get(first, first)} ↔ {names.get(second, second)}'


def _seam_options(edition):
    return ''.join(
        f'<option value="{text(seam.id)}">{text(_seam_label(edition, seam.id))} · {text(seam.id)}</option>'
        for seam in edition.seams
    )


def _all_seam_options(source, target):
    return (
        '<optgroup label="旧版缝：按旧缝与编号夹派单（须填夹号）">'
        + _seam_options(source) + '</optgroup>'
        '<optgroup label="新版缝：按新版位置定点派工（不填夹号）">'
        + _seam_options(target) + '</optgroup>'
    )


def _seam_datalist(edition, list_id):
    options = ''.join(f'<option value="{text(seam.id)}"></option>' for seam in edition.seams)
    return f'<datalist id="{text(list_id)}">{options}</datalist>'


def _policy_switch(fit, policy):
    items = []
    for value, label in (('clip', '凭夹开工后报实位'), ('located', '先核位再开工')):
        if value == policy:
            items.append(f'<strong>当前规则：{label}（{value}）</strong>')
        else:
            items.append(link(f'切换到：{label}（{value}）', '/rework', fit=fit, policy=value))
    return '<p class="policy-switch">' + '　｜　'.join(items) + '</p>'


def _order_card(order, view, source, target, *, index=0):
    oid = order['id']
    status_class = 'status' if order['status'] != 'finished' else ''
    kind_text = '旧缝 + 编号夹' if order['kind'] == 'clip' else '新版缝定点'
    if order['kind'] == 'clip':
        basis_dispatch = (
            f'原夹 <code>{text(order["clip"])}</code> 仍在旧缝 '
            f'{text(order["seam"])}（{text(_seam_label(source, order["seam"]))}）'
        )
    else:
        basis_dispatch = (
            f'按新版缝定点派工 <code>{text(order["seam"])}</code>'
            f'（{text(_seam_label(target, order["seam"]))}）'
        )
    parts = [
        f'<section class="rework-order" id="order-{text(oid)}">',
        f'<h3>{link(oid, "/rework", order=oid)} · '
        f'<span class="{status_class}">{text(order["status_label"])}</span> · {kind_text}</h3>',
        f'<p>派工依据：{basis_dispatch}</p>',
    ]
    if order['status'] != 'finished':
        possible = order.get('possible') or []
        if possible:
            codes = ''.join(f'<li><code>{text(seam)}</code>（{text(_seam_label(target, seam))}）</li>'
                            for seam in possible)
            parts.append(f'<p>当前可能的新版落缝（按本轮相容解释）：</p><ul>{codes}</ul>')
        else:
            parts.append('<p class="status">当前没有共同相容的新版落缝，请先处理证据冲突。</p>')
        parts.append(f'<p>开工条件：{text(order["start_condition"])}</p>')
        policy = view['policy']
        start_form = [
            f'<form id="rework-start-{text(oid)}" method="post" action="/rework/start">',
            hidden('order', oid), hidden('policy', policy),
        ]
        if order['kind'] == 'clip':
            required = ' required' if order['start_requirements'].get('actual_required_at_start') else ''
            hint = '先核位规则下必填现场读得的新版缝号；凭夹规则可留空，完工时再报。'
            start_form.append(
                f'<label>开工实位 actual（可选/先核位时必填）<input name="actual" list="rework-actual-seams" '
                f'placeholder="新版规范接缝号" {required} spellcheck="false"></label>'
                f'<p class="hint">{text(hint)}</p>'
            )
        start_form.append('<button type="submit">开工</button></form>')
        parts.append(''.join(start_form))
        finish_form = [
            f'<form id="rework-finish-{text(oid)}" method="post" action="/rework/finish">',
            hidden('order', oid), hidden('policy', policy),
            '<label>实做缝 actual（新版规范接缝号，整道缝）'
            '<input name="actual" list="rework-actual-seams" required spellcheck="false" '
            'placeholder="例如 E2:0,3~1,3"></label>',
            '<button type="submit">实报完工</button></form>',
        ]
        parts.append(''.join(finish_form))
    else:
        parts.append(
            f'<p>实做缝：<code>{text(order["actual"])}</code>'
            f'（{text(_seam_label(target, order["actual"]))}）</p>'
        )
        basis = order.get('basis') or {}
        interp = basis.get('interpretations') or order.get('basis', {}).get('interpretations') or []
        obs = basis.get('observations') or []
        accepted = basis.get('accepted_actuals') or []
        basis_lines = []
        if order.get('start_actual'):
            basis_lines.append(f'开工核位实位：<code>{text(order["start_actual"])}</code>')
        basis_lines.append('采用实位依据（完工时共同成立的整板解释）：'
                           + '、'.join(f'<code>{text(name)}</code>' for name in interp) or '—')
        if obs:
            basis_lines.append('纳入补标：' + '、'.join(f'<code>{text(item)}</code>' for item in obs))
        if accepted:
            events = '；'.join(
                f'{text(event["order"])} {text(event["phase"])} → <code>{text(event["seam"])}</code>'
                for event in accepted
            )
            basis_lines.append(f'本轮已受理实位链：{events}')
        dispatch_basis = basis.get('dispatch') or {}
        if dispatch_basis:
            if dispatch_basis.get('clip'):
                basis_lines.append(f'固定原夹：夹号 <code>{text(dispatch_basis["clip"])}</code> '
                                    f'旧缝 <code>{text(dispatch_basis.get("seam"))}</code>')
            else:
                basis_lines.append(f'固定定点缝：<code>{text(dispatch_basis.get("seam"))}</code>')
        parts.append('<h4>实位依据（完工固定，重开可按单号查回）</h4><ul>'
                     + ''.join(f'<li>{line}</li>' for line in basis_lines) + '</ul>')
    parts.append('</section>')
    return ''.join(parts)


def render_rework_page(view, source, target, *, notice=None, focus=None):
    fit = view['fit']
    policy = view['policy']
    body = [
        f'<p>改框 {link(fit, "/remount", fit=fit)} · '
        f'旧校样 {link(view["source"], "/worksheet", edition=view["source"])} → '
        f'新校样 {link(view["target"], "/worksheet", edition=view["target"])}</p>',
        _policy_switch(fit, policy),
        '<section><h2>开工规则</h2>',
        '<p>本返工台采用 <strong>' + text(policy) + '</strong> 规则：'
        '「clip」凭原夹在旧缝上开工，开工后由台手报新版实做缝；'
        '「located」先凭实夹在现场核定新版缝，以整道缝为单位填 <code>actual</code> 开工，'
        '完工再核回实做缝。可在上方切换本页采用的规则。</p>',
        '<p>每单只办一道缝；派单缝须有相容整板解释，且每个相容解释都给出实缝。'
        '同一解释下在办单不得共缝，不同解释下的同位置不算冲突。'
        '冲突返回 409 并保留在办占位；完工才释放占位并固定原夹或定点、实做缝与实位依据。</p>',
        '</section>',
    ]
    if notice:
        body.append(f'<p class="status" id="rework-notice">{text(notice)}</p>')
    if view.get('conflict') or view.get('round_conflict'):
        body.append('<p class="status">当前证据存在冲突或无共同相容解释，请先在改框审阅页处理补标。</p>')
    body.append(f'''<section><h2>派返工单</h2>
<form id="rework-assign" method="post" action="/rework/assign">
{hidden('fit', fit)}{hidden('policy', policy)}
<label>派单接缝 <select name="seam" required>{_all_seam_options(source, target)}</select></label>
<label>编号夹 clip（仅选旧版缝时填写仍夹在该旧缝上的夹号；选新版定点缝时留空）
<input name="clip" placeholder="如 J-甲" spellcheck="false"></label>
<button type="submit">派返工单</button>
<p class="hint">旧版缝按「旧缝 + 夹号」派单，新版缝按定点派工；每单一道缝。
冲突时返回 409 并回显现况与原因。</p></form></section>''')
    body.append(_seam_datalist(target, 'rework-actual-seams'))
    orders = view.get('orders', [])
    body.append(f'<section><h2>返工单（{len(orders)}）</h2>')
    if not orders:
        body.append('<p>尚无返工单。请按旧缝夹号或新版定点派单。</p>')
    for index, order in enumerate(orders):
        body.append(_order_card(order, view, source, target, index=index))
    body.append('</section>')
    body.append(f'<p>{link("返回改框审阅与补标", "/remount", fit=fit)}</p>')
    title = f'返工页 {fit}' + (f' · 单号 {focus}' if focus else '')
    return page(title, ''.join(body))


def render_rework_conflict_page(error, view, source, target):
    fit = view.get('fit') or getattr(error, 'fit', None) or ''
    policy = view.get('policy') or getattr(error, 'policy', None) or 'clip'
    body = [
        '<section><h2>办理冲突（409）</h2>',
        f'<p class="status">{text(str(error))}</p>',
        '<p>在办占位已保留，未受理本次变更。当前改框现况如下：</p>',
        _policy_switch(fit, policy) if fit else '',
    ]
    if view.get('observations'):
        obs = ''.join(
            f'<li>{text(item["id"])} · {text(item["marker"])} → {text(item["target_cell"])}</li>'
            for item in view['observations']
        )
        body.append(f'<h3>已受理补标</h3><ul>{obs}</ul>')
    if view.get('collisions'):
        cols = ''.join(
            f'<li>解释 {text(c["candidate"])}：缝 <code>{text(c["seam"])}</code> '
            f'被 {"、".join(text(o) for o in c["orders"])} 同占</li>'
            for c in view['collisions']
        )
        body.append(f'<h3>占位冲突明细</h3><ul>{cols}</ul>')
    orders = view.get('orders', [])
    if orders:
        body.append('<h3>当前返工单</h3>')
        for order in orders:
            body.append(_order_card(order, view, source, target))
    body.append('<p>' + link('返回返工页继续办理', '/rework', fit=fit) + ' '
                + link('打开改框审阅', '/remount', fit=fit) + '</p>')
    return page('办理冲突', ''.join(body))


def render_order_detail(view, order, source, target):
    card = _order_card(order, view, source, target)
    body = [
        f'<p>改框 {link(view["fit"], "/remount", fit=view["fit"])} · '
        f'{link("返回整框返工页", "/rework", fit=view["fit"])}</p>',
        card,
    ]
    return page(f'返工单 {order["id"]}', ''.join(body))
