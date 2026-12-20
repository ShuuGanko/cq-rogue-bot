# -*- coding: utf-8 -*-
"""Buff/debuff knowledge base and classifiers for the CQ Pantheon event.

OCR text comes from Windows OCR, which puts spaces between Chinese characters;
everything is normalized before matching.
"""
import re
from difflib import SequenceMatcher


def norm(s: str) -> str:
    s = (s or '').replace('％', '%').replace('（', '(').replace('）', ')')
    # Windows OCR sometimes splits 法 into its components and confuses a few
    # stylised glyphs in this pixel font.  Normalise the variants we have seen.
    s = s.replace('氵去', '法').replace('砗', '碎').replace('伤害量', '伤害')
    s = re.sub(r'[\s\u3000]+', '', s)
    return s


def _mk(kind, ident, name, aliases, keywords):
    return {
        'kind': kind, 'id': ident, 'name': name,
        'aliases': aliases, 'keywords': keywords,
    }


BUFFS = [
    _mk('buff', 'block_count', '方块生成数量增加',
        ['方块生成数量增加', '方块数量增加'],
        ['方块生成数量增加', '每个队员方块增加', '队员方块增加', '方块数量增加']),
    _mk('buff', 'block_speed', '方块生成速度增加',
        ['方块生成速度增加'],
        ['方块生成速度增加', '方块重新生成时间缩短', '重新生成时间缩短']),
    _mk('buff', 'infinite_blocks', '无限方块',
        ['无限方块'],
        ['无限方块', '方块数量限制消失', '数量限制消失', '重新生成时间缩短80']),
    _mk('buff', 'regen', '我方持续恢复',
        ['我方持续恢复', '持续恢复'],
        ['我方持续恢复', '持续恢复', '回复最大生命值', '每4秒回复', '每3秒回复', '每2秒回复']),
    _mk('buff', 'damage_immune', '伤害免疫',
        ['伤害免疫', '防护罩生成'],
        ['伤害免疫', '防护罩生成', '免疫一次伤害', '免疫伤害1次']),
    _mk('buff', 'with_light', '与光同行',
        ['与光同行'],
        ['与光同行', '致命伤害时', '恢复100%的体力', '每秒恢复最大体力15']),
    _mk('buff', 'attack_speed', '攻速增加',
        ['攻速增加'],
        ['攻速增加', '攻速提高', '攻击速度提高']),
    _mk('buff', 'spear', '保护之矛',
        ['保护之矛'],
        ['保护之矛', '生成长矛', '长矛', '最前方我方勇士身边']),
    _mk('buff', 'with_shadow', '与影子一起',
        ['与影子一起'],
        ['与影子一起', '分身', '基本能力值为本体200', '本体200%']),
    _mk('buff', 'filial', '孝心增加',
        ['孝心增加'],
        ['孝心增加', '沈青', '出拳']),
    _mk('buff', 'phys_def', '强化物理防御',
        ['强化物理防御'],
        ['强化物理防御', '受到的物理伤害减少', '我方物理防御增加']),
    _mk('buff', 'magic_def', '强化魔法防御',
        ['强化魔法防御'],
        ['强化魔法防御', '受到的魔法伤害减少', '我方魔法防御增加']),
    _mk('buff', 'special_archer', '特殊射手',
        ['特殊射手', '特殊弓手'],
        ['特殊射手', '特殊弓手', '植物发芽', '射手勇士']),
    _mk('buff', 'special_knight', '特殊骑士',
        ['特殊骑士'],
        ['特殊骑士', '龙卷风', '骑士勇士']),
    _mk('buff', 'special_priest', '特殊祭司',
        ['特殊祭司'],
        ['特殊祭司', '疼痛注射', '祭司勇士']),
    _mk('buff', 'special_mage', '特殊法师',
        ['特殊法师'],
        ['特殊法师', '流星坠落', '法师勇士']),
    _mk('buff', 'special_hunter', '特殊猎人',
        ['特殊猎人'],
        ['特殊猎人', '激光灯', '猎人勇士']),
    _mk('buff', 'special_sword', '特殊剑士',
        ['特殊剑士'],
        ['特殊剑士', '召唤剑', '剑士勇士']),
    _mk('buff', 'special_crit', '特殊暴击',
        ['特殊暴击'],
        ['特殊暴击', '物体坠落', '自身暴击', '触发30次自身暴击']),
    _mk('buff', 'normal_attack_special', '普攻特殊',
        ['普攻特殊', '特殊普攻', '魔法剑技'],
        ['普攻特殊', '特殊普攻', '魔法剑技', '生成冰块', '冰块']),
    _mk('buff', 'magic_attack', '强化魔法攻击',
        ['强化魔法攻击', '魔法攻击强化'],
        ['强化魔法攻击', '魔法伤害增加', '魔法穿透', '我方魔法伤害增加']),
    _mk('buff', 'physical_attack', '强化物理攻击',
        ['强化物理攻击', '物理攻击强化'],
        ['强化物理攻击', '物理伤害增加', '物理穿透', '我方物理伤害增加']),
    _mk('buff', 'special_evasion', '特殊回避',
        ['特殊回避'],
        ['特殊回避', '水蛇', '回避增加', '召唤水蛇']),
]

DEBUFFS = [
    _mk('debuff', 'enemy_attack', '敌方攻击力提升',
        ['敌方攻击力提升'],
        ['敌方攻击力提升', '敌方攻击力增加', '敌方攻击力']),
    _mk('debuff', 'enemy_hp', '敌方体力提升',
        ['敌方体力提升'],
        ['敌方体力提升', '敌方体力增加', '体力增加20000', '体力增加40000', '体力增加60000']),
    _mk('debuff', 'enemy_phys_def', '敌方防御力提升',
        ['敌方防御力提升'],
        ['敌方防御力提升', '敌方防御力增加', '敌方防御力']),
    _mk('debuff', 'enemy_magic_res', '敌方抵抗力提升',
        ['敌方抵抗力提升', '敌方魔法抵抗提升'],
        ['敌方抵抗力提升', '敌方抵抗力增加', '敌方抵抗力', '敌方魔抗']),
    _mk('debuff', 'enemy_damage_down', '敌方伤害减少',
        ['敌方伤害减少'],
        ['敌方伤害减少', '受到的伤害减少']),
    _mk('debuff', 'enemy_damage_up', '敌方伤害提升',
        ['敌方伤害提升'],
        ['敌方伤害提升', '造成伤害增加', '敌方造成伤害增加']),
    _mk('debuff', 'enemy_attack_speed', '敌方攻速提升',
        ['敌方攻速提升'],
        ['敌方攻速提升', '敌方攻速增加', '敌方攻速']),
    _mk('debuff', 'enemy_crit_res', '敌方暴击抵抗提升',
        ['敌方暴击抵抗提升'],
        ['敌方暴击抵抗提升', '暴击抵抗增加', '敌方暴击抵抗', '暴击抵抗']),
    _mk('debuff', 'our_action_speed_down', '我方运动速度降低',
        ['我方运动速度降低'],
        ['我方运动速度降低', '运动速度降低', '我方动作速度', '动作速度减少']),
    _mk('debuff', 'our_dot', '我方持续伤害',
        ['我方持续伤害'],
        ['我方持续伤害', '受到1000固定伤害', '固定伤害', '每3秒受到1000', '每2秒受到1000', '每1秒受到1000']),
    _mk('debuff', 'enemy_hit', '敌方命中增加',
        ['敌方命中增加'],
        ['敌方命中增加', '敌方命中', '命中增加']),
    _mk('debuff', 'enemy_evasion', '敌方回避提升',
        ['敌方回避提升'],
        ['敌方回避提升', '敌方回避增加', '敌方回避', '回避增加']),
]

BY_ID = {e['id']: e for e in BUFFS + DEBUFFS}
KINDS = {'buff': BUFFS, 'debuff': DEBUFFS}

# ---------------------------------------------------------------------------
# Decision rules, based on the BWIKI guide for the 美狄亚 / 艾丽丝(信使) / 亚历山大(国王)
# team.  Scores here are "higher is better" for buffs and "lower is better"
# (badness) for debuffs.
# ---------------------------------------------------------------------------

MAX_LEVEL = {
    'block_count': 3, 'block_speed': 1, 'infinite_blocks': 1,
    'regen': 3, 'damage_immune': 1, 'with_light': 1,
    'attack_speed': 1, 'spear': 3, 'with_shadow': 1,
    'filial': 3, 'phys_def': 3, 'magic_def': 3,
    'special_archer': 3, 'special_knight': 3, 'special_priest': 3,
    'special_mage': 3, 'special_hunter': 3, 'special_sword': 3,
    'special_crit': 3, 'normal_attack_special': 3,
    'magic_attack': 3, 'physical_attack': 3, 'special_evasion': 3,
}

# Recipes: if every requirement is met, components merge into the set buff.
RECIPES = [
    ({'block_count': 3, 'block_speed': 1}, 'infinite_blocks'),
    ({'regen': 3, 'damage_immune': 1}, 'with_light'),
    ({'spear': 3, 'attack_speed': 1}, 'with_shadow'),
]
SET_IDS = {s for _, s in RECIPES}

BUFF_TIER = {
    # top
    'infinite_blocks': 1100, 'with_light': 1100, 'with_shadow': 1100,
    'block_count': 1000, 'block_speed': 1001, 'magic_attack': 1002,
    # excellent
    'special_mage': 803, 'special_archer': 802, 'special_crit': 800,
    'normal_attack_special': 400, 'filial': 499,
    # okay
    'damage_immune': 504, 'regen': 503, 'attack_speed': 500,
    # better than nothing
    'spear': 300, 'special_evasion': 149, 'phys_def': 250, 'magic_def': 502,
    # other class specials / weak stuff
    'special_knight': 150, 'physical_attack': 100,
    'special_priest': 50, 'special_hunter': 50, 'special_sword': 50,
}

# level-indexed (index 0 = LV1) badness for debuffs
_DEBUFF_BADNESS = {
    'enemy_phys_def': [1, 5, 7],
    'enemy_hp': [0, 1, 2],
    'enemy_hit': [3, 4, 6],
    'enemy_crit_res': [18, 26, 35],
    'our_dot': [30, 60, 80],
    'enemy_attack_speed': [15, 25, 41],
    'our_action_speed_down': [26, 56, 70],
    'enemy_attack': [8, 17, 80],
    'enemy_damage_up': [30, 50, 80],
    'enemy_damage_down': [40, 80, 100],
    'enemy_magic_res': [95, 100, 110],
    'enemy_evasion': [60, 110, 130],
}


def apply_merges(buffs):
    """Apply automatic set-buff merges in place; returns set of newly formed sets."""
    formed = set()
    changed = True
    while changed:
        changed = False
        for req, set_id in RECIPES:
            if all(buffs.get(k, 0) >= v for k, v in req.items()):
                for k in req:
                    buffs.pop(k, None)
                if set_id not in buffs:
                    buffs[set_id] = 1
                    formed.add(set_id)
                changed = True
                break
    return formed


def next_buff_level(buffs, bid):
    cur = buffs.get(bid, 0)
    if bid in SET_IDS:
        return 1
    return min(cur + 1, MAX_LEVEL.get(bid, 3))


def next_debuff_level(debuffs, did):
    return min(debuffs.get(did, 0) + 1, 3)


def score_buff(bid, buffs, resulting_level=None):
    """Return (score, resulting_buffs, reason) for picking bid now."""
    if resulting_level is None:
        resulting_level = next_buff_level(buffs, bid)
    nb = dict(buffs)
    if bid in SET_IDS:
        nb[bid] = 1
        level = 1
    else:
        level = min(max(1, resulting_level), MAX_LEVEL.get(bid, 3))
        nb[bid] = level
    formed = apply_merges(nb)
    score = BUFF_TIER.get(bid, 0) + 15 * level
    reason = f"tier={BUFF_TIER.get(bid, 0)}, lv={level}"
    if formed:
        score += 1500
        reason += f", completes={','.join(sorted(formed))}"
    return score, nb, reason


def debuff_penalty(did, debuffs, buffs, resulting_level=None):
    """Return (badness, reason) for taking debuff did at resulting_level."""
    if resulting_level is None:
        resulting_level = next_debuff_level(debuffs, did)
    level = min(max(1, resulting_level), 3)
    table = _DEBUFF_BADNESS.get(did)
    if table is None:
        return 100, f"unknown debuff {did}"
    score = table[level - 1]
    reason = f"base={score}"

    if did == 'our_dot':
        if buffs.get('regen', 0) or buffs.get('with_light', 0):
            score = [5, 10, 35][level - 1]
            reason = f"healing owned ({score})"
    elif did == 'enemy_magic_res':
        ma = buffs.get('magic_attack', 0)
        offset = max(0, ma - 1)
        eff = max(0, level - offset)
        if eff <= 0:
            score = 15
            reason = f"magic_attack lv{ma} fully offsets lv{level} ({score})"
        elif eff == 1:
            score = 65
            reason = f"magic_attack lv{ma} offsets, effective lv1 ({score})"
        elif eff == 2:
            score = 100
            reason = f"magic_attack lv{ma} offsets, effective lv2 ({score})"
        else:
            score = 115
            reason = f"magic_attack lv{ma} offsets, effective lv{eff} ({score})"
    elif did in ('enemy_attack', 'enemy_damage_up'):
        # Defensive buffs are not the priority for this team, but they do blunt
        # incoming damage.  Small adjustment only.
        if buffs.get('with_light', 0):
            score = max(5, score - 20)
            reason = f"with_light mitigates ({score})"
    return score, reason


def choose_option(ids_levels, kind, buffs, debuffs):
    """ids_levels: list of two (id_or_None, level_or_None, ocr_score).

    Returns index (0/1) of the preferred option and a dict of diagnostics.
    """
    diag = {'scores': [], 'reason': []}
    if kind == 'buff':
        for bid, lv, oscore in ids_levels:
            if bid is None:
                diag['scores'].append((None, -1))
                diag['reason'].append('unclassified')
            else:
                sc, nb, why = score_buff(bid, buffs, lv)
                diag['scores'].append((bid, sc))
                diag['reason'].append(why)
        # choose the higher score; unclassified = -1.  Tie -> prefer option 0
        idx = 0 if diag['scores'][0][1] >= diag['scores'][1][1] else 1
    else:
        for did, lv, oscore in ids_levels:
            if did is None:
                diag['scores'].append((None, 999))
                diag['reason'].append('unclassified')
            else:
                sc, why = debuff_penalty(did, debuffs, buffs, lv)
                diag['scores'].append((did, sc))
                diag['reason'].append(why)
        idx = 0 if diag['scores'][0][1] <= diag['scores'][1][1] else 1
    return idx, diag


# Buffs in the first three priority tiers have a base score of at least 500:
#   1) 方块生成数量/速度、无限方块、魔法强化 (+sets)
#   2) 特殊法师、特殊射手、特殊暴击、普攻特殊、孝心增加
#   3) 伤害免疫、我方持续恢复、攻速增加
# A lower-tier card that would immediately complete a set gets the +1500 merge
# bonus from score_buff(), so it also qualifies as a keeper for reroll purposes.
REROLL_TOP3_MIN_SCORE = 500


def is_reroll_target(ident, buffs):
    if ident is None:
        return False
    score, _, _ = score_buff(ident, buffs)
    return score >= REROLL_TOP3_MIN_SCORE



def classify_lines(lines, kind, debug=False):
    """Classify one option card.

    lines: list of dicts with at least 'text' (Windows OCR lines, top to bottom).
    Returns (id, score, ranked [(id, score), ...]) with id None if uncertain.
    """
    text = norm(''.join(l.get('text', '') for l in lines or []))
    title = norm(lines[0].get('text', '')) if lines else ''
    entries = KINDS.get(kind, [])
    ranked = []
    for e in entries:
        score = 0.0
        for kw in e['keywords']:
            k = norm(kw)
            if k and k in text:
                score += 3.0 + 0.35 * len(k)
        # also check each alias against every line (title should match one)
        for alias in e['aliases']:
            a = norm(alias)
            for ln in lines or []:
                t = norm(ln.get('text', ''))
                if not t:
                    continue
                r = SequenceMatcher(None, t, a).ratio()
                if r >= 0.6:
                    score += 5.0 * r
        ranked.append((e['id'], round(score, 1)))
    ranked.sort(key=lambda x: -x[1])
    best_id, best_score = ranked[0] if ranked else (None, 0)
    if best_score < 5.0:
        best_id = None
    if debug:
        return best_id, best_score, ranked
    return best_id, best_score, ranked
