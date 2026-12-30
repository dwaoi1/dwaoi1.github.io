"""Reconstruct complete credit lines using only font-generated glyph slots."""

import re

import cv2
import numpy as np
from artist_letters import decode, enclosed_ink, read_strip


def clean(raw):
    text = re.sub(r'\s+\W+$', '', raw.lstrip("'!.,_- ")).rstrip(' ,_-')
    text = re.sub(r'[-_.]{3,}$', '', text)
    text = re.split(
        r'(?i)(?:ONE.PIECE|Ar[tl].?Design|Art.Director|[LIJ]ayout|Key.Anima[tl]io[nm]|ion.Director)[^a-z0-9]*',
        text,
    )[-1]
    text = re.sub(r"(?<=[a-z])[.,'_\-]+ *(?=[A-Z])", ' ', text)
    text = re.sub(r'(?<=[a-z])\.([0-9])$', r'\1', text)
    text = re.sub(r'(?i)\bco[., ]+[lIt.][., ]*[tIl]di?\.?$', 'Co.Ltd', text)
    text = re.sub(r'(?<=[A-Z])l(?=[A-Z]|\s|$)', 'I', text)
    text = re.sub(r'(?<=[A-Z])[.,](?=[A-Z])', ' ', text)
    return text.strip()


def lattice(strip, groups, inverted, shift):
    ink = np.roll(enclosed_ink(255 - strip if inverted else strip, 6), shift, axis=0)
    ink[:3] = 0
    ink[12:] = 0
    edges = {}
    decode(ink, groups, 6, edges)
    return ink, edges


def pencil(strip):
    icon = np.zeros((10, 16), np.uint8)
    cv2.polylines(icon, [np.int32([(1, 5), (6, 2), (14, 2), (14, 8), (6, 8)])], True, 255)
    icon[2:9, 6] = 255
    icon = cv2.GaussianBlur(icon, (3, 3), 0.55)
    return np.max(np.abs(cv2.matchTemplate(strip[:, 124:147], icon, cv2.TM_CCOEFF_NORMED)))


def read_line(strip, groups, previous=None, refine=False, details=False, joint=False):
    run = (previous or read_strip(strip, groups, 6)).copy()
    if refine:
        run = align(strip, groups, run)
    ink, edges = lattice(strip, groups, run['inverted'], run['shift'])
    slots = []
    for i, (a, b, ch, score) in enumerate(run['slots']):
        width = b - a
        patch = ink[:, a:b]
        # The tail of Q often survives only as one very dark pixel at the
        # bottom right. Test the original contrast, before normalization.
        if (
            ch == 'O'
            and width >= 6
            and patch[9, width // 2 :].max() > 1.18 * patch[4:8].max()
            and (patch[10, width - 2 :].max() >= 26 or refine and slots and a - slots[-1][1] >= 2)
        ):
            ch = 'Q'
        if ch == 'I' and width <= 3 and patch[6].max() < 40 and patch[7].max() > 65:
            ch = '-'
        if i == 0 and ch == '1' and run['text'][1:2].islower():
            ch = 't'
        if slots and slots[-1][2] == 'r' and ch == 'n':
            start = slots[-1][0]
            m = max((float(v[start]) for w, v in edges['m'] if w == b - start), default=0.0)
            if m >= 0.86:
                slots.pop()
                a, ch, score = start, 'm', round(m, 4)
        slots.append((a, b, ch, score))
    if refine:
        slots = refine_slots(ink, slots)
    if details:
        slots = fine_strokes(ink, slots)
        if joint:
            slots = joint_slots(ink, slots, run.get('alternate', ''))
        # Saturated outline fragments can dominate squared residuals.
        ink = np.minimum(ink, 130)
    return reconstruct(run, slots, ink, groups, refine, joint)


def reconstruct(run, slots, ink, groups, refine, joint):
    run['slots'] = slots
    rendered = np.zeros_like(ink, dtype=np.float32)
    # Re-render each selected glyph at the phase with least pixel error.
    # Projecting onto the unit glyph gives the fitted contrast.
    for a, b, ch, _ in run['slots']:
        letters, patterns = groups[b - a]
        patterns = patterns[np.array(letters) == ch]
        if not len(patterns):
            w = min((w for w in groups if ch in groups[w][0]), key=lambda w: abs(w - (b - a)))
            names, source = groups[w]
            glyphs = source[np.array(names) == ch].reshape(-1, 14, w)
            patterns = glyphs[:, :, np.arange(b - a) * w // (b - a)].reshape(len(glyphs), -1)
            patterns /= np.maximum(0.001, np.linalg.norm(patterns, axis=1, keepdims=True))
        projections = patterns @ ink[:, a:b].flatten().astype(np.float32)
        best = projections.argmax()
        rendered[:, a:b] = (patterns[best] * projections[best]).reshape(14, b - a)
    if run['slots']:
        start, end = run['slots'][0][0], run['slots'][-1][1]
        actual = ink[:, start:end].astype(np.float32)
        error = ((actual - rendered[:, start:end]) ** 2).sum()
        run['reconstruction'] = round(1 - float(error) / max(1.0, float((actual**2).sum())), 5)
    run['raw'] = ''.join(
        (' ' if i and a - slots[i - 1][1] >= 2 else '') + c for i, (a, b, c, _) in enumerate(slots)
    )
    raw = run['raw']
    if joint:
        raw = re.sub(r'(?i)^.*(?:\bAnimat[ij]o[nm]|atio[nh] [OD]ir[eo]ctor\w?)[. ]+', '', raw)
        raw = re.sub(r'(?i)\bco[., ]*Ebtd$', 'Co.Ltd', raw)
    run['text'] = clean(raw)
    if refine and len(slots) >= 3:
        run['fit'] = round((end - start) * max(0.0, run['reconstruction'] - 0.66), 4)
    return run


def stroke_letter(ink, a, b, ch, score, following):
    """Check the dot, shoulder, bowl and descender against a shared baseline."""
    p = ink[4:10, a:b]
    if ch == 'i' and following == 'i' and ink[10, a:b].max() >= p[2:].max():
        return 'j'
    if ch == 'r' and b - a <= 4:
        if ink[10, a:b].max() > 130 and following == 't':
            return 't'
        stem = p[2:].min(axis=0).max()
        shoulder = np.max(p[2].astype(int) - p[3:].min(axis=0))
        if following != 'm' and stem > 60 and p[2:].max() < 1.8 * stem and p[1].max() < 70 and shoulder < 65:
            return 'i'
    if ch == 'c' and b - a >= 5 and p[2:5, -2:].max(axis=1).min() > 80:
        return 'o'
    if ch == 'S' and score < 0.90 and p[1:5, -2:].max(axis=1).min() > 100:
        return 'B'
    if ch == 'R' and p[4, 3:].max() < 30 and p[3, 1:].max() > 70:
        return 'P'
    if ch == 'T' and p[-1, 1] > 100 and p[3, 3:].max() > 60 and following.islower():
        return 'F'
    return ch


def joint_slots(ink, slots, alternate):
    """Resolve competing segmentations using the shared cap, x-height and baseline rows."""
    result = []
    skip = 0
    compact = alternate.replace(' ', '')
    letters = ''.join(c for _, _, c, _ in slots)
    # A low baseline can extend every letter into the first descender row.
    if 'v' in letters:
        feet = [ink[10, x:y].max() for x, y, c, _ in slots if c.isalpha() and c not in 'gjpqvy']
        baseline = float(np.median(feet)) if feet else 0.0
    for i, (a, b, ch, score) in enumerate(slots):
        if i < skip:
            continue
        following = slots[i + 1][2] if i + 1 < len(slots) else ''
        p = ink[4:10, a:b]
        # A narrow fragment preceding an otherwise complete alternate line.
        if not i and ch in 'Ij' and following.isupper() and score < 0.91 and compact == letters[1:]:
            continue
        if ch == 'J' and compact.lower() == (letters[:i] + 'i' + letters[i + 1 :]).lower():
            ch = 'i'
        if ch == 'J' and compact == (letters[:i] + 'I' + letters[i + 1 :]).lstrip('.'):
            ch = 'I'
        if (
            i
            and ch in 'xiI'
            and score < 0.9
            and following.isupper()
            and slots[i - 1][2].islower()
            and slots[i + 1][0] == b
        ):
            continue
        ch = stroke_letter(ink, a, b, ch, score, following)
        if ch == 'v' and score < 0.93 and ink[10, a:b].max() > baseline + 75:
            ch = 'y'
        if (
            ch == 'P'
            and score < 0.9
            and following.isupper()
            and p[:, :2].min(axis=0).max() > 65
            and p[0, 2:].max() < 80
        ):
            result.append((a, a + 3, 'I', 0.0))
            if p[3, 3:].max() > 45:
                result.append((a + 3, b, '-', 0.0))
            continue
        if ch == 'I' and following == 'I' and slots[i + 1][1] - a <= 5:
            span = ink[4:10, a : slots[i + 1][1]]
            if np.count_nonzero(span.min(axis=0) > 45) == 2 and span[:, 1:3].min() > 45:
                result.append((a, a + 4, 'I', score))
                skip = i + 2
                continue
        # A tall left stroke and a diagonal leg distinguish k from x or
        # a short horizontal mark followed by a detached dot.
        if ch in 'x-' and following.islower() and b - a == 5 and p[:, 0:2].min(axis=0).max() >= 25:
            ch = 'k'
        if (
            i
            and slots[i - 1][2].isalpha()
            and ch == '-'
            and following == '.'
            and slots[i + 1][1] - a == 5
            and ink[9, a + 3 : a + 5].max() > 90
        ):
            b, ch, skip = a + 5, 'k', i + 2
        if ch == 'x' and ink[11, a:b].max() > 90:
            ch = 'g'
        if ch == 't' and i and a - slots[i - 1][1] >= 2 and p.min(axis=0).max() >= 0.9 * p.max():
            ch = 'I'
        if ch == 'n' and following == 'm' and slots[i + 1][1] - a == 14:
            end = slots[i + 1][1]
            bowl = ink[6:10, end - 6 : end]
            if bowl[1:3, 2:4].max() < 30 and bowl[[0, 3], 2:4].min() > 35:
                result.extend([(a, end - 6, 'm', 0.0), (end - 6, end, 'o', 0.0)])
                skip = i + 2
                continue
        if ch == '.' and following == 'r' and slots[i + 1][1] - a == 5 and ink[9, a : a + 2].max() > 120:
            b, ch, skip = a + 5, 'z', i + 2
        if ch == '.' and not following and a == 126 and ink[7, b : b + 2].max() > 180:
            continue
        if (
            ch == 'V'
            and following == 'h'
            and score < 0.9
            and slots[i + 1][1] - a == 11
            and ink[4:10, a + 6].min() > 45
            and ink[6:10, a + 9].min() > 45
        ):
            result.extend([(a, a + 8, 'M', 0.0), (a + 8, a + 11, 'i', 0.0)])
            skip = i + 2
            continue
        if not i and ch == 'n' and score < 0.85 and p.max() < 90 and p[2:5, 1:4].min() > 30:
            continue
        if not i and ch.islower() and a >= 7:
            before = ink[4:10, a - 7 : a]
            if (
                before[:, 1].min() > 35
                and before[:, -1].min() > 35
                and before[2, 2:-1].max() > 100
                and before[-1, 2:-1].max() < 25
            ):
                result.append((a - 7, a, 'H', 0.0))
        if ch.isdigit() and score < 0.8 and i and slots[i - 1][2].isupper() and following.islower():
            if ch == '9' and p[2:4, 0].min() > 80:
                ch = 'o'
            elif ch == '5' and p[0].max() < 40:
                ch = 'a'
        # An ascender reaches above the bowl. A separate dot on the right
        # distinguishes h+i from a single wide m.
        if ch in 'mn' and score < 0.94 and p[1, :2].max() >= 80 and p[1, 3:].max() < 0.75 * p[1, :2].max():
            if ch == 'n':
                ch = 'h'
            elif b - a >= 8 and following.islower() and slots[i + 1][0] - b < 2:
                result.append((a, b - 3, 'h', 0.0))
                a, ch = b - 3, 'i'
        elif ch == 'm' and p[0, :2].max() >= 40 and p[1, :2].max() < 20 and b - a >= 8:
            result.append((a, a + 3, 'i', 0.0))
            a, ch = a + 3, 'n'
        if ch == 'n' and following == 'n' and p[0, :2].max() > p[1, :2].max() and p[0, :2].max() >= 40:
            end = slots[i + 1][1]
            if 10 <= end - a <= 12:
                result.extend([(a, a + 3, 'i', 0.0), (a + 3, end, 'm', 0.0)])
                skip = i + 2
                continue
        if (
            ch == 'n'
            and following == 'i'
            and i + 2 < len(slots)
            and slots[i + 2][2] == 'i'
            and slots[i + 1][3] < 0.9
            and alternate
        ):
            b, ch = slots[i + 1][1], 'm'
            skip = i + 2
        if ch == 'r' and following == 'm' and i + 2 == len(slots):
            end = slots[i + 1][1]
            if 10 <= end - a <= 12 and ink[4, end - 3 : end].max() > 30 and ink[5, end - 3 : end].max() < 20:
                result.extend([(a, end - 3, 'm', 0.0), (end - 3, end, 'i', 0.0)])
                break
        if ch == 't' and i and b - a <= 4 and p[0].max() >= 45 and p[1].max() < 0.7 * p[2:].max():
            ch = 'i'
        if ch == 'f' and i and following.islower() and p[-2:].max() < 30:
            continue
        if ch == 't' and i and b - a >= 5 and a - slots[i - 1][1] == 1 and p[:, :2].max() < 35:
            a += 1
        if (
            ch == 'T'
            and not following
            and b - a >= 6
            and ink[9, b - 1 : b + 1].max() >= 45
            and ink[8, b - 1 : b + 1].max() < 30
        ):
            result.extend([(a, b - 1, ch, score), (b - 1, b + 1, '.', 0.0)])
            continue
        result.append((a, b, ch, score))
        # Look for an overlooked stem before a word break or the endpoint.
        end = slots[i + 1][0] if following else min((x for x in (126, 143, 183) if x >= b), default=b)
        if ch.islower() and (5 <= end - b <= 7 if following else 2 <= end - b <= 3):
            stem = ink[6:10, b : b + 3].min(axis=0)
            if stem.max() >= 40 and ink[5, b : b + 3].max() < 0.7 * stem.max():
                result.append((b, b + 3, 'i', 0.0))
    return result


def align(strip, groups, initial):
    slots = initial['slots']
    icon = pencil(strip) > 0.42
    end = slots[-1][1] if slots else 0
    uncertain = (
        len(slots) < 4
        or len(set(initial['text'])) < 3
        or initial['fit'] < 2
        or sum(c.isalpha() for c in initial['text']) < 0.65 * len(slots)
    )
    if not uncertain and not (end <= 128 and not icon):
        return initial
    runs = [initial]
    for inverted, g in enumerate((strip, 255 - strip)):
        ink = enclosed_ink(g, 6)
        shifts = (0, -1, 1, -2, -3) if uncertain else (initial['shift'],)
        for shift in shifts:
            aligned = np.roll(ink, shift, axis=0)
            aligned[:3] = 0
            aligned[12:] = 0
            trial = decode(aligned, groups, 6, endpoints=(126,) if icon else (143, 183))
            runs.append(dict(trial, inverted=bool(inverted), shift=shift))

    def quality(r):
        text = r['text']
        value = r['fit'] - 0.5 * sum(c in '.,_-' for c in text)
        if len(text) > 5 and len(set(text)) <= 3:
            value *= 0.2
        if re.search(r'(.)\1{2}', text) or len(text) > 6 and len(set(text)) < len(text) * 0.35:
            value *= 0.1
        if r['slots'] and r['slots'][-1][1] <= 128 and not icon:
            value -= 2.5
        return value

    return max(runs, key=quality)


def refine_slots(ink, slots):
    """Detect isolated stems and small marks that fall between normal slots."""
    # Reject disconnected decorations: the largest run should touch an
    # endpoint. Artwork often produces long rows of dots or strokes.
    runs = [[]]
    for slot in slots:
        if runs[-1] and slot[0] - runs[-1][-1][1] > 6:
            runs.append([])
        runs[-1].append(slot)
    slots = max(runs, key=lambda run: sum((b - a) * (s - 0.8) for a, b, c, s in run if c.isalpha()))
    refined = []
    for i, (a, b, ch, score) in enumerate(slots):
        if refined:
            start = refined[-1][1]
            if 2 <= a - start <= 4:
                gap = ink[:, start:a]
                if gap[7].max() >= 44 and gap[5:7].max() < 40 and gap[9].max() < 40:
                    refined.append((start, a, '-', 0.0))
        if ch == '1' and i + 1 < len(slots) and slots[i + 1][2].islower():
            ch = 't'
        if i == 0 and len(slots) >= 2 and slots[1][2].islower():
            if ch == 'I' and b - a <= 3 and len(slots) <= 5:
                ch = 'l'
            if ch.islower() and a >= 3 and len(slots) <= 4:
                before = ink[4:10, a - 3 : a]
                if np.max(before.min(axis=0)) >= 32 and before.max() < 155:
                    refined.append((a - 3, a, 'l', 0.0))
        # A diagonal through the lower bowl darkens its right corner.
        if (
            ch == 'O'
            and refined
            and b - a >= 6
            and a - refined[-1][1] >= 2
            and ink[9, b - 3 : b - 1].max() >= 0.97 * ink[4:8, a:b].max()
            and ink[8, b - 4 : b - 2].max() > 50
        ):
            ch = 'Q'
        if (
            i
            and ch in 'fxti'
            and score < 0.89
            and i + 1 < len(slots)
            and slots[i + 1][1] - b >= 6
            and slots[i - 1][2].islower()
            and slots[i + 1][2].isupper()
            and b - a <= 4
        ):
            continue
        if i and ch in 'tl' and i + 1 == len(slots) and all(u[2].isupper() for u in slots[:i]) and b - a <= 4:
            ch = 'I'
        if (
            i
            and ch == 'I'
            and i + 2 == len(slots)
            and slots[i + 1][2].islower()
            and slots[i - 1][2].islower()
            and a - slots[i - 1][1] < 2
            and ink[5, a:b].max() >= 0.75 * ink[6:10, a:b].max()
            and ink[4:10, a:b].max(axis=1).min() >= 60
        ):
            ch = 'l'
        if ch in 'hLF' and 5 <= b - a <= 6 and i and slots[i - 1][2].isupper():
            patch = ink[4:10, a:b]
            if patch[:, :3].min(axis=0).max() >= 35 and patch[3, 3:].max() >= 38 and patch[2, 3:].max() < 50:
                refined.extend([(a, a + 3, 'I', 0.0), (a + 3, b, '-', 0.0)])
                continue
        refined.append((a, b, ch, score))
    if refined:
        end = refined[-1][1]
        for anchor in (126, 143, 183):
            if 2 <= anchor - end <= 3 and refined[-1][2].isupper():
                dot = ink[:, end : anchor + 1]
                if dot[9].max() > 48 and dot[8].max() < 48:
                    refined.append((end, anchor, '.', 0.0))
    return check_strokes(ink, refined)


def check_strokes(ink, slots):
    """Resolve junctions, dots and single strokes on the fitted baseline."""
    output = []
    for i, (a, b, ch, score) in enumerate(slots):
        patch = ink[4:10, a:b]
        w = b - a
        following = slots[i + 1][2] if i + 1 < len(slots) else ''
        if ch == 'i' and patch[:2].max() < 55 and patch[2:].min(axis=0).max() > 55:
            if ink[10:12, a:b].max() > 80:
                ch = 'j'
            elif output and output[-1][2].isupper() and following.isupper():
                continue
        if i == 0 and ch == 'O' and w >= 6 and np.max(patch.min(axis=0)[:3]) >= 0.45 * patch.max():
            ch = 'D'
        if ch == 'n' and score < 0.88 and w >= 5 and patch[0, -2:].max() > 30 and patch[1, -2:].max() < 35:
            output.append((a, b - 3, 'r', 0.0))
            a, ch = b - 3, 'i'
        if ch == 'n' and patch[0, :3].max() > 60 and patch[1, :3].max() > 60:
            ch = 'h'
        if ch == 'i' and ink[10:12, a:b].min(axis=0).max() > 52:
            ch = 'j'
        if (
            i == 0
            and ch in 'It'
            and w <= 4
            and following.islower()
            and patch[0, -1] > 55
            and patch[-1, -1] < 35
        ):
            ch = 'f'
        if (
            ch in '.-'
            and score > 0
            and not following
            and i
            and slots[i - 1][2].islower()
            and patch[:3].max() > patch[-1].max()
        ):
            continue
        output.append((a, b, ch, score))
    return output


def fine_strokes(ink, slots):
    """Check narrow strokes against the full height of the adjacent capitals."""
    out = []
    for i, (a, b, ch, score) in enumerate(slots):
        p = ink[4:10, a:b]
        following = slots[i + 1][2] if i + 1 < len(slots) else ''
        if not i and following.islower():
            if ch in 'Itl' and b - a <= 3 and p[0].max() > 55:
                if p[1].sum() > 1.2 * p[-1].sum() and p[0, -1] > 65:
                    ch = 'f'
                elif p.min(axis=0).max() >= 55 and score < 0.965:
                    ch = 'l'
            if ch.islower() and len(slots) <= 4 and a >= 3:
                before = ink[4:10, a - 3 : a]
                if before[1:].min(axis=0).max() > 55 and before[0].max() >= 25:
                    out.append((a - 3, a, 'l', 0.0))
        if (
            ch == 'S'
            and b - a >= 6
            and p[:, :3].min(axis=0).max() >= 40
            and p[1:5, -3:].max(axis=1).min() >= 70
        ):
            ch = 'B'
        if i and not following and ch == 'I' and a in (143, 144) and slots[i - 1][2].islower():
            continue
        if out and ch in 'iI' and out[-1][2] == ch and b - out[-1][0] <= 5:
            start = out[-1][0]
            if (
                ink[6:10, start:b].min(axis=0).max() > 50
                and np.count_nonzero(ink[6:10, start:b].mean(axis=0) > 50) <= 2
            ):
                center = start + int(ink[6:10, start:b].sum(axis=0).argmax())
                out[-1] = (max(start, center - 1), min(b, center + 2), ch, score)
                continue
        if out and out[-1][2].isupper() and following.isupper() and ch in "f'" and score < 0.89:
            continue
        if (
            out
            and out[-1][2].isupper()
            and following.isupper()
            and ch in 'ij'
            and score < 0.84
            and b - a <= 3
            and a - out[-1][0] < 10
        ):
            x, _, letter, quality = out[-1]
            out[-1] = (x, a + 1, letter, quality)
            continue
        if (
            out
            and out[-1][2].isupper()
            and ch in 'il'
            and not following.islower()
            and (following == '-' or p.min(axis=0).max() >= 40)
        ):
            ch = 'I'
        if ch == 'P' and score < 0.82 and b - a == 6 and p[3, 3:].max() > p[1, 3:].max():
            out.extend([(a, a + 3, 'I', 0.0), (a + 3, b, '-', 0.0)])
            continue
        if out and ch.isupper() and out[-1][2].isupper():
            start = out[-1][1]
            if (
                2 <= a - start <= 4
                and out[-1][2] == 'I'
                and ink[7, start:a].max() >= 24
                and ink[8:10, start:a].max() < 40
            ):
                out.append((start, a, '-', 0.0))
        if ch == 'F' and p[-1, 1:-1].max() > 70 and p[-1, 0] < 40 and p[0].sum() > 2 * p[-1].sum():
            ch = 'T'
        if (
            ch == 'O'
            and not following
            and out
            and out[-1][2] in ".'I"
            and out[-1][3] < 0.88
            and p[-1, -4:].max() > p[:4].max()
        ):
            out.pop()
            ch = 'Q'
        out.append((a, b, ch, score))
    if out and out[-1][2].isupper():
        end = out[-1][1]
        for anchor in (126, 143, 183):
            if (
                1 <= anchor - end <= 3
                and ink[9, end : anchor + 2].max() > 40
                and ink[8, end : anchor + 1].max() < 40
            ):
                out.append((end, max(end + 2, anchor), '.', 0.0))
    return out


def line_score(ink, edges, text):
    """Best continuous path spelling text through already recognized letters."""
    n = ink.shape[1]
    # Leading/trailing artwork is allowed; gaps within a name cost ink.
    dp = np.zeros(n + 1)
    strength = np.minimum(1.0, ink.max(axis=0) / 120.0)
    for i, char in enumerate(text):
        nxt = np.full(n + 1, -np.inf)
        if char == ' ':
            for width in (2, 3, 4):
                nxt[width:] = np.maximum(nxt[width:], dp[:-width] - 0.05)
        else:
            for letter in sorted({char.lower(), char.upper()}):
                for w, values in edges.get(letter, ()):
                    nxt[w:] = np.maximum(nxt[w:], dp[:-w] + values)
        if i + 1 < len(text):
            nxt[1:] = np.maximum(nxt[1:], nxt[:-1] - 0.01 - 0.16 * strength)
        dp = nxt
    ends = [215 - y + d for y in (32, 72, 89) for d in range(-2, 3)]
    return round(max(0.0, float(dp[ends].max())) / max(1, len(text.replace(' ', ''))), 5)
