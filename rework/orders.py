"""改框返工单：按旧缝夹号或新版定点派工，维护解释级占位与已受理实位。

核心不变量：
* 每张单只办一道新版规范接缝；派单缝属于改框的相应版（旧版缝配夹号，
  新版缝为定点）。
* 对当前证据（补标 + 本轮已受理实位）下的每个相容整板解释，每张单都必须
  能投影出唯一实缝；同一解释下所有在办单（以及已完工单固定的实做缝）
  不得共缝。不同解释下的同位置不算冲突。
* 凭夹开工且尚未报位的在办单，其仍可能的实缝不得被新补标排除；无关补标
  照常受理。
"""

import json
import sqlite3
from dataclasses import dataclass, field
from typing import Any

from artwork.editions import read_edition
from remount.correspondence import BoardCorrespondence
from remount.observations import PhysicalObservation
from remount.projection import project_group
from remount.registration import read_fit
from remount.review import FitReview, review_fit
from workshop_db import Conflict, MissingRecord, WorkshopError, number, number_id, pack, write_transaction

ORDER_PREFIX = 'W'
POLICY_CLIP = 'clip'
POLICY_LOCATED = 'located'
POLICIES = (POLICY_CLIP, POLICY_LOCATED)

STATUS_RESERVED = 'reserved'
STATUS_STARTED = 'started'
STATUS_FINISHED = 'finished'
STATUSES = (STATUS_RESERVED, STATUS_STARTED, STATUS_FINISHED)

KIND_CLIP = 'clip'
KIND_FIXED = 'fixed'


class ReworkConflict(Conflict):
    """业务冲突（HTTP 409），可携带回显现况的状态载荷。"""

    status = 409

    def __init__(self, message, *, fit=None, policy=None, action=None, payload=None):
        super().__init__(message)
        self.fit = fit
        self.policy = policy
        self.action = action
        self.payload = payload or {}


class ReworkInputError(WorkshopError):
    """派单/办理输入与改框不匹配（按 422 处理）。"""

    status = 422


@dataclass(frozen=True, slots=True)
class ReworkOrder:
    id: str
    fit: str
    fit_key: int
    key: int
    kind: str
    seam: str
    base_edition: str
    base_edition_key: int
    clip: str | None
    policy: str
    status: str
    start_actual: str | None
    finish_actual: str | None
    basis: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Collision:
    candidate: str
    seam: str
    orders: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RoundEvaluation:
    candidates: tuple[BoardCorrespondence, ...]
    live: tuple[BoardCorrespondence, ...]
    landings: dict[str, dict[str, str | None]]
    possible: dict[str, tuple[str, ...]]
    collisions: tuple[Collision, ...]
    missing: dict[str, tuple[str, ...]]
    inconsistent: dict[str, tuple[str, ...]]


def resolve_policy(raw, default=POLICY_CLIP):
    if raw in POLICIES:
        return raw
    if default in POLICIES:
        return default
    return POLICY_CLIP


def order_number(key):
    return number(ORDER_PREFIX, key)


def read_order(db, identifier):
    key = number_id(ORDER_PREFIX, identifier)
    if key is None:
        return None
    row = db.execute('SELECT * FROM rework_orders WHERE id = ?', (key,)).fetchone()
    return _decode_order(row) if row is not None else None


def list_orders(db, fit_number=None, fit_key=None):
    if fit_key is None and fit_number is not None:
        fit_key = number_id('F', fit_number)
    if fit_key is None:
        rows = db.execute('SELECT * FROM rework_orders ORDER BY id')
    else:
        rows = db.execute(
            'SELECT * FROM rework_orders WHERE fit = ? ORDER BY id', (fit_key,)
        )
    return tuple(_decode_order(row) for row in rows)


def list_actual_events(db, fit_key):
    rows = db.execute(
        'SELECT order_id, phase, seam, position FROM rework_actuals '
        'WHERE fit = ? ORDER BY position, id',
        (fit_key,),
    )
    return tuple(
        {'order': order_number(row['order_id']), 'phase': row['phase'], 'seam': row['seam']}
        for row in rows
    )


def _decode_order(row):
    try:
        basis = json.loads(row['basis'] or '{}')
    except (json.JSONDecodeError, ValueError):
        basis = {}
    return ReworkOrder(
        id=order_number(row['id']),
        fit=number('F', row['fit']),
        fit_key=row['fit'],
        key=row['id'],
        kind=row['kind'],
        seam=row['seam'],
        base_edition=number('E', row['base_edition']),
        base_edition_key=row['base_edition'],
        clip=row['clip'],
        policy=row['policy'],
        status=row['status'],
        start_actual=row['start_actual'],
        finish_actual=row['finish_actual'],
        basis=basis if isinstance(basis, dict) else {},
    )


def seam_belonging(edition, seam_id):
    return any(seam.id == seam_id for seam in edition.seams)


def order_landing(order, source, target, candidate):
    """该单在指定整板解释下落到的新版规范缝；无完整落点时为 None。"""
    if order.kind == KIND_FIXED:
        return order.seam if seam_belonging(target, order.seam) else None
    if not seam_belonging(source, order.seam):
        return None
    projection = project_group(source, target, (order.seam,), candidate)
    if projection.target_group is None:
        return None
    return projection.target_group[0]


def order_accepted_actuals(order):
    result = []
    if order.start_actual:
        result.append(('start', order.start_actual))
    if order.finish_actual:
        result.append(('finish', order.finish_actual))
    return result


def evaluate_round(fit, source, target, candidates, orders):
    """在给定补标相容候选上评估整轮占位与已受理实位的共同成立性。"""
    landings = {order.id: {} for order in orders}
    possible = {order.id: set() for order in orders}
    missing = {order.id: [] for order in orders}
    inconsistent = {order.id: [] for order in orders}
    live = []
    collisions = []
    for candidate in candidates:
        per_order = {}
        candidate_ok = True
        for order in orders:
            landing = order_landing(order, source, target, candidate)
            landings[order.id][candidate.name] = landing
            if landing is None:
                missing[order.id].append(candidate.name)
                candidate_ok = False
                continue
            possible[order.id].add(landing)
            per_order[order.id] = landing
            for phase, actual in order_accepted_actuals(order):
                if landing != actual:
                    inconsistent[order.id].append(candidate.name)
                    candidate_ok = False
        if candidate_ok:
            live.append(candidate)
            by_seam = {}
            for order in orders:
                seam = per_order.get(order.id)
                if seam is None:
                    continue
                by_seam.setdefault(seam, []).append(order.id)
            for seam, order_ids in sorted(by_seam.items()):
                if len(order_ids) > 1:
                    collisions.append(Collision(candidate.name, seam, tuple(sorted(order_ids))))
    return RoundEvaluation(
        candidates=tuple(candidates),
        live=tuple(live),
        landings=landings,
        possible={
            order.id: tuple(sorted({
                landing for candidate in live
                if (landing := landings[order.id].get(candidate.name)) is not None
            }))
            for order in orders
        },
        collisions=tuple(collisions),
        missing={key: tuple(sorted(set(names))) for key, names in missing.items()},
        inconsistent={key: tuple(sorted(set(names))) for key, names in inconsistent.items()},
    )


def _state_payload(db, fit, policy, *, review=None, evaluation=None, orders=None):
    if review is None:
        review = review_fit(db, fit)
    if orders is None:
        orders = list_orders(db, fit_key=number_id('F', fit.id))
    source = read_edition(db, fit.source)
    target = read_edition(db, fit.target)
    if evaluation is None:
        evaluation = evaluate_round(fit, source, target, review.compatible, orders)
    return build_rework_view(db, fit.id, policy, review=review, evaluation=evaluation, orders=orders)


def build_rework_view(db, fit_number, policy, *, review=None, evaluation=None, orders=None):
    fit = read_fit(db, fit_number)
    if fit is None:
        raise MissingRecord('找不到改框记录。')
    policy = resolve_policy(policy)
    if review is None:
        review = review_fit(db, fit)
    if orders is None:
        orders = list_orders(db, fit_number=fit.id)
    source = read_edition(db, fit.source)
    target = read_edition(db, fit.target)
    if evaluation is None:
        evaluation = evaluate_round(fit, source, target, review.compatible, orders)
    order_dicts = [
        serialize_order(order, policy, evaluation) for order in orders
    ]
    return {
        'fit': fit.id,
        'policy': policy,
        'source': fit.source,
        'target': fit.target,
        'candidates': [{'name': c.name, 'mapping': dict(sorted(c.mapping.items()))} for c in fit.candidates],
        'compatible': [c.name for c in review.compatible],
        'observation_compatible': [c.name for c in review.compatible],
        'live_compatible': [c.name for c in evaluation.live],
        'conflict': bool(review.conflict),
        'round_conflict': bool(evaluation.collisions) or not evaluation.live,
        'observations': [_observation_dict(item) for item in review.observations],
        'accepted_actuals': list_actual_events(db, number_id('F', fit.id)),
        'orders': order_dicts,
        'collisions': [
            {'candidate': c.candidate, 'seam': c.seam, 'orders': list(c.orders)}
            for c in evaluation.collisions
        ],
    }


def _observation_dict(item: PhysicalObservation):
    return {
        'id': item.id,
        'fit': item.fit,
        'marker': item.marker,
        'source_cell': item.source_cell,
        'target_cell': item.target_cell,
    }


def start_condition(order: ReworkOrder, policy: str) -> dict[str, Any]:
    effective = resolve_policy(policy or order.policy, order.policy)
    if order.kind == KIND_FIXED:
        return {
            'rule': 'fixed',
            'text': f'定点派工：已固定新版缝 {order.seam}，开工后填报该道实做缝即可完工。',
            'actual_required_at_start': False,
        }
    if effective == POLICY_LOCATED:
        return {
            'rule': POLICY_LOCATED,
            'text': '先凭实夹核位再开工：开工时须填现场读得的新版规范缝 actual，'
                    '该实位须与本轮已受理实位在同一相容整板解释下共同成立；完工再报实做缝。',
            'actual_required_at_start': order.status == STATUS_RESERVED,
        }
    return {
        'rule': POLICY_CLIP,
        'text': f'凭夹开工后报实位：夹号 {order.clip or "—"} 仍在旧缝 {order.seam} 上，'
                '可直接开工且开工不要求报位；完工时以新版规范缝 actual 回报实做位置。',
        'actual_required_at_start': False,
    }


def serialize_order(order: ReworkOrder, policy: str, evaluation: RoundEvaluation | None = None):
    condition = start_condition(order, policy)
    data = {
        'id': order.id,
        'fit': order.fit,
        'kind': order.kind,
        'seam': order.seam,
        'edition': order.base_edition,
        'clip': order.clip,
        'policy': order.policy,
        'workbench_policy': resolve_policy(policy, order.policy),
        'status': order.status,
        'status_label': {
            STATUS_RESERVED: '已领',
            STATUS_STARTED: '已开工',
            STATUS_FINISHED: '已完工',
        }[order.status],
        'start_condition': condition['text'],
        'start_requirements': condition,
        'can_start': order.status in (STATUS_RESERVED, STATUS_STARTED),
        'can_finish': order.status in (STATUS_RESERVED, STATUS_STARTED),
    }
    if order.status == STATUS_FINISHED:
        data.update({
            'actual': order.finish_actual,
            'finish_actual': order.finish_actual,
            'start_actual': order.start_actual,
            'possible': [order.finish_actual] if order.finish_actual else [],
            'basis': order.basis,
            'actual_basis': order.basis,
        })
    else:
        possible = list(evaluation.possible.get(order.id, ())) if evaluation else []
        if order.start_actual and order.start_actual not in possible:
            possible = [order.start_actual] + [s for s in possible if s != order.start_actual]
        data.update({
            'start_actual': order.start_actual,
            'finish_actual': None,
            'possible': possible,
            'possible_seams': possible,
            'basis': {},
            'actual_basis': None,
        })
    return data


def _ensure_seam_in_target(target, actual):
    if not isinstance(actual, str) or not actual or not seam_belonging(target, actual):
        raise ReworkInputError('actual 须为属于该改框新版的规范接缝号。')
    return actual


def _raise_round_conflict(message, db, fit, policy, *, evaluation=None, review=None, action=None):
    error = ReworkConflict(message, fit=fit.id, policy=policy, action=action)
    error.payload = _state_payload(db, fit, policy, review=review, evaluation=evaluation)
    raise error


def assign_rework_order(db, fit_number, seam, clip, policy_raw=POLICY_CLIP):
    policy = resolve_policy(policy_raw)
    fit = read_fit(db, fit_number)
    if fit is None:
        raise MissingRecord('找不到改框记录。')
    fit_key = number_id('F', fit.id)
    if not isinstance(seam, str) or not seam:
        raise ReworkInputError('请填写派单接缝 seam。')
    source = read_edition(db, fit.source)
    target = read_edition(db, fit.target)
    old_seam = seam_belonging(source, seam)
    new_seam = seam_belonging(target, seam)
    if old_seam and new_seam:  # 编号含版号，实际不会发生；保持显式
        kind = KIND_CLIP
    elif old_seam:
        kind = KIND_CLIP
        if not isinstance(clip, str) or not clip.strip():
            raise ReworkInputError('按旧版缝派单须填写仍夹在该旧缝上的编号夹 clip。')
        clip = clip.strip()
    elif new_seam:
        kind = KIND_FIXED
        if clip is not None and str(clip).strip():
            raise ReworkInputError('按新版缝定点派工不填夹号；旧版缝派单才填 clip。')
        clip = None
    else:
        raise ReworkInputError('接缝不属于该改框的相应版（旧版缝或新版缝）。')

    review = review_fit(db, fit)
    if not review.compatible:
        _raise_round_conflict(
            '当前补标已使所有整板解释冲突，没有相容解释可派返工单。',
            db, fit, policy, review=review, action='assign',
        )
    orders = list_orders(db, fit_key=fit_key)
    base_edition_key = number_id('E', fit.source if kind == KIND_CLIP else fit.target)
    prospective = ReworkOrder(
        id=ORDER_PREFIX + '0', fit=fit.id, fit_key=fit_key, key=0, kind=kind, seam=seam,
        base_edition=fit.source if kind == KIND_CLIP else fit.target,
        base_edition_key=base_edition_key,
        clip=clip, policy=policy, status=STATUS_RESERVED, start_actual=None, finish_actual=None,
    )
    evaluation = evaluate_round(fit, source, target, review.compatible, (*orders, prospective))
    if evaluation.missing.get(prospective.id):
        names = '、'.join(evaluation.missing[prospective.id])
        _raise_round_conflict(
            f'该单在相容整板解释 {names} 下没有完整实缝落点，不能派单。',
            db, fit, policy, review=review, evaluation=evaluation, action='assign',
        )
    live_eval = evaluate_round(fit, source, target, evaluation.live, (*orders, prospective))
    if not live_eval.live:
        _raise_round_conflict(
            '该派单与本轮已受理实位没有共同成立的相容整板解释。',
            db, fit, policy, review=review, evaluation=evaluation, action='assign',
        )
    relevant_collisions = [c for c in live_eval.collisions]
    if relevant_collisions:
        c0 = relevant_collisions[0]
        who = '、'.join('本次派单' if order_id == prospective.id else order_id for order_id in c0.orders)
        _raise_round_conflict(
            f'解释「{c0.candidate}」下，{who} 在同一道新版缝 {c0.seam} 上占位冲突；'
            '同一解释下在办单不得共缝（不同解释下的同位置不算冲突）。',
            db, fit, policy, review=review, evaluation=live_eval, action='assign',
        )
    with write_transaction(db):
        try:
            key = db.execute(
                '''INSERT INTO rework_orders
                   (fit, kind, base_edition, seam, clip, policy, status, basis)
                   VALUES (?, ?, ?, ?, ?, ?, ?, '{}')''',
                (fit_key, kind, base_edition_key, seam, clip, policy, STATUS_RESERVED),
            ).lastrowid
        except sqlite3.IntegrityError as error:
            raise ReworkConflict(
                f'同一改框下该夹号与旧缝的派单已存在（{error}）。',
                fit=fit.id, policy=policy, action='assign') from error
    order = read_order(db, order_number(key))
    view = build_rework_view(db, fit.id, policy)
    return order, view


def start_rework_order(db, order_identifier, actual_raw=None, policy_raw=POLICY_CLIP):
    policy = resolve_policy(policy_raw)
    order = read_order(db, order_identifier)
    if order is None:
        raise MissingRecord('找不到返工单。')
    fit = read_fit(db, order.fit)
    fit_key = number_id('F', fit.id)
    source = read_edition(db, fit.source)
    target = read_edition(db, fit.target)
    if order.status == STATUS_FINISHED:
        error = ReworkConflict(f'{order.id} 已完工并固定实做缝 {order.finish_actual}，不能再开工。',
                               fit=fit.id, policy=policy, action='start')
        error.payload = build_rework_view(db, fit.id, policy)
        raise error

    actual = None
    if actual_raw is not None and str(actual_raw).strip():
        actual = str(actual_raw).strip()
        _ensure_seam_in_target(target, actual)
        if order.start_actual and order.start_actual != actual:
            error = ReworkConflict(
                f'{order.id} 开工核位实位已受理为 {order.start_actual}，不能改报为 {actual}。',
                fit=fit.id, policy=policy, action='start')
            error.payload = build_rework_view(db, fit.id, policy)
            raise error

    review = review_fit(db, fit)
    updated = order
    if actual is not None:
        updated = _replace(order, start_actual=actual)
    orders = [o for o in list_orders(db, fit_key=fit_key) if o.key != order.key] + [updated]
    evaluation = evaluate_round(fit, source, target, review.compatible, orders)
    if actual is not None and not evaluation.live:
        _raise_round_conflict(
            f'开工实位 {actual} 与本轮补标及已受理实位不能在任一相容整板解释下共同成立。',
            db, fit, policy, review=review, evaluation=evaluation, action='start',
        )
    if evaluation.collisions:
        c0 = evaluation.collisions[0]
        _raise_round_conflict(
            f'开工实位在解释「{c0.candidate}」下与 {("、".join(c0.orders))} 同占 {c0.seam}。',
            db, fit, policy, review=review, evaluation=evaluation, action='start',
        )

    with write_transaction(db):
        if actual is not None and order.start_actual is None:
            position = db.execute(
                'SELECT COALESCE(MAX(position), 0) + 1 AS next FROM rework_actuals WHERE fit = ?',
                (fit_key,),
            ).fetchone()['next']
            db.execute(
                '''INSERT INTO rework_actuals (fit, order_id, phase, seam, position)
                   VALUES (?, ?, 'start', ?, ?)''',
                (fit_key, order.key, actual, position),
            )
            db.execute(
                "UPDATE rework_orders SET status = 'started', start_actual = ? WHERE id = ?",
                (actual, order.key),
            )
        elif order.status == STATUS_RESERVED:
            db.execute("UPDATE rework_orders SET status = 'started' WHERE id = ?", (order.key,))
    order = read_order(db, order.id)
    view = build_rework_view(db, fit.id, policy)
    return order, view


def finish_rework_order(db, order_identifier, actual_raw, policy_raw=POLICY_CLIP):
    policy = resolve_policy(policy_raw)
    order = read_order(db, order_identifier)
    if order is None:
        raise MissingRecord('找不到返工单。')
    if actual_raw is None or not str(actual_raw).strip():
        raise ReworkInputError('实报完工须填写新版规范接缝号 actual。')
    actual = str(actual_raw).strip()
    fit = read_fit(db, order.fit)
    fit_key = number_id('F', fit.id)
    source = read_edition(db, fit.source)
    target = read_edition(db, fit.target)
    _ensure_seam_in_target(target, actual)

    if order.status == STATUS_FINISHED:
        if order.finish_actual == actual:
            return order, build_rework_view(db, fit.id, policy)
        error = ReworkConflict(
            f'{order.id} 已完工，实做缝固定为 {order.finish_actual}；同单号换缝须按新单办理。',
            fit=fit.id, policy=policy, action='finish')
        error.payload = build_rework_view(db, fit.id, policy)
        raise error

    review = review_fit(db, fit)
    updated = _replace(order, status=STATUS_FINISHED, finish_actual=actual)
    orders = [o for o in list_orders(db, fit_key=fit_key) if o.key != order.key] + [updated]
    evaluation = evaluate_round(fit, source, target, review.compatible, orders)
    if not evaluation.live:
        detail = ''
        inconsistent = evaluation.inconsistent.get(order.id, ())
        if inconsistent:
            detail = f'（相容解释 {("、".join(inconsistent))} 下该单落缝不是 {actual}）'
        _raise_round_conflict(
            f'实做缝 {actual} 与本轮补标及已受理实位不能在同一相容整板解释下共同成立{detail}。'
            '原单仍在办，占位保留。',
            db, fit, policy, review=review, evaluation=evaluation, action='finish',
        )
    if evaluation.collisions:
        c0 = evaluation.collisions[0]
        _raise_round_conflict(
            f'实做缝 {actual} 在解释「{c0.candidate}」下已被 {("、".join(c0.orders))} 占用；'
            '已受理实位本轮持续有效（含已完工单）。原单仍在办，占位保留。',
            db, fit, policy, review=review, evaluation=evaluation, action='finish',
        )

    basis = {
        'rule': order.policy,
        'workbench_policy': policy,
        'dispatch': {
            'kind': order.kind,
            'seam': order.seam,
            'base_edition': order.base_edition,
            'clip': order.clip,
        },
        'start_actual': order.start_actual,
        'finish_actual': actual,
        'adopted_actual': actual,
        'interpretations': [c.name for c in evaluation.live],
        'compatible_candidates': [c.name for c in review.compatible],
        'observations': [item.id for item in review.observations],
        'accepted_actuals': list(list_actual_events(db, fit_key)) + [
            {'order': order.id, 'phase': 'finish', 'seam': actual}
        ],
    }
    with write_transaction(db):
        position = db.execute(
            'SELECT COALESCE(MAX(position), 0) + 1 AS next FROM rework_actuals WHERE fit = ?',
            (fit_key,),
        ).fetchone()['next']
        db.execute(
            '''INSERT INTO rework_actuals (fit, order_id, phase, seam, position)
               VALUES (?, ?, 'finish', ?, ?)''',
            (fit_key, order.key, actual, position),
        )
        db.execute(
            "UPDATE rework_orders SET status = 'finished', finish_actual = ?, basis = ? WHERE id = ?",
            (actual, pack(basis), order.key),
        )
    order = read_order(db, order.id)
    view = build_rework_view(db, fit.id, policy)
    return order, view


def check_observation_round(db, fit_number, before_review: FitReview, after_review: FitReview,
                            policy_raw=POLICY_CLIP, *, marker=None, destination=None):
    """补标写入后的返工轮次校验；冲突时抛 ReworkConflict（外层事务回滚补标）。"""
    policy = resolve_policy(policy_raw)
    fit = read_fit(db, fit_number)
    if fit is None:
        raise MissingRecord('找不到改框记录。')
    orders = list_orders(db, fit_number=fit.id)
    source = read_edition(db, fit.source)
    target = read_edition(db, fit.target)

    protected = [
        order for order in orders
        if order.status == STATUS_STARTED and order.kind == KIND_CLIP and order.start_actual is None
    ]
    for order in protected:
        before_set = {
            landing for candidate in before_review.compatible
            if (landing := order_landing(order, source, target, candidate)) is not None
        }
        after_set = {
            landing for candidate in after_review.compatible
            if (landing := order_landing(order, source, target, candidate)) is not None
        }
        excluded = sorted(before_set - after_set)
        if excluded:
            seam_text = '、'.join(excluded)
            _raise_round_conflict(
                f'补标 {marker or ""} → {destination or ""} 会排除在办单 {order.id} '
                f'凭夹开工后仍可能的新版实缝 {seam_text}；未报位前补标不得排除该单的可能实缝，'
                '请先由该单报实位或改用不收敛该落缝的实物发现。',
                db, fit, policy, review=after_review, action='observation',
            )

    evaluation = evaluate_round(fit, source, target, after_review.compatible, orders)
    if not after_review.compatible or not evaluation.live:
        _raise_round_conflict(
            '该补标与本轮在办单或已受理实位不再有共同成立的相容整板解释，补标未受理。',
            db, fit, policy, review=after_review, evaluation=evaluation, action='observation',
        )
    if evaluation.collisions:
        c0 = evaluation.collisions[0]
        _raise_round_conflict(
            f'补标后解释「{c0.candidate}」下 {("、".join(c0.orders))} 同占缝 {c0.seam}，'
            '与在办占位冲突，补标未受理。',
            db, fit, policy, review=after_review, evaluation=evaluation, action='observation',
        )
    return evaluation


def _replace(order: ReworkOrder, **changes):
    return ReworkOrder(
        id=order.id, fit=order.fit, fit_key=order.fit_key, key=order.key, kind=order.kind,
        seam=order.seam, base_edition=order.base_edition,
        base_edition_key=order.base_edition_key, clip=order.clip, policy=order.policy,
        status=changes.get('status', order.status),
        start_actual=changes.get('start_actual', order.start_actual),
        finish_actual=changes.get('finish_actual', order.finish_actual),
        basis=order.basis,
    )


def rework_orders_for_fit(db, fit_number):
    return list_orders(db, fit_number)
