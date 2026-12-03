"""Classical computer vision: find the page, count staves, and group them into systems. No AI model, no network.

analyze(img_bgr) -> {"page": rectified image, "staves": [(top, bottom)], "systems": [[stave indices]], "spacing": float}
"""
import cv2
import numpy as np


def rectify_page(img):
    """Find the bright paper quadrilateral and warp it flat. Falls back to the whole image."""
    g = cv2.GaussianBlur(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), (9, 9), 0)
    _, th = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    th = cv2.morphologyEx(th, cv2.MORPH_CLOSE, np.ones((25, 25), np.uint8))
    cnts, _ = cv2.findContours(th, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not cnts:
        return img
    c = max(cnts, key=cv2.contourArea)
    if cv2.contourArea(c) < 0.25 * img.shape[0] * img.shape[1]:
        return img
    hull = cv2.convexHull(c)
    peri = cv2.arcLength(hull, True)
    quad = None
    for eps in (0.02, 0.03, 0.05, 0.08):
        approx = cv2.approxPolyDP(hull, eps * peri, True)
        if len(approx) == 4:
            quad = approx.reshape(4, 2).astype(np.float32)
            break
    if quad is None:
        return img
    s = quad.sum(1)
    d = np.diff(quad, axis=1).ravel()
    tl, br = quad[np.argmin(s)], quad[np.argmax(s)]
    tr, bl = quad[np.argmin(d)], quad[np.argmax(d)]
    w = int(max(np.linalg.norm(tr - tl), np.linalg.norm(br - bl)))
    h = int(max(np.linalg.norm(bl - tl), np.linalg.norm(br - tr)))
    if w < 200 or h < 200:
        return img
    M = cv2.getPerspectiveTransform(np.float32([tl, tr, br, bl]), np.float32([[0, 0], [w, 0], [w, h], [0, h]]))
    return cv2.warpPerspective(img, M, (w, h), borderValue=(255, 255, 255))


def _binary(img):
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    g = cv2.GaussianBlur(g, (3, 3), 0)
    return cv2.adaptiveThreshold(g, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 41, 14)


def _deskew(bin_img):
    """Pick the small rotation that makes horizontal line projections sharpest."""
    best, best_a = -1, 0.0
    h, w = bin_img.shape
    small = cv2.resize(bin_img, (w // 2, h // 2), interpolation=cv2.INTER_AREA)
    for a in np.arange(-4, 4.01, 0.5):
        R = cv2.getRotationMatrix2D((small.shape[1] / 2, small.shape[0] / 2), a, 1.0)
        r = cv2.warpAffine(small, R, (small.shape[1], small.shape[0]))
        score = np.var(r.sum(1).astype(np.float64))
        if score > best:
            best, best_a = score, a
    return best_a


def _line_rows(line_mask, min_fill):
    prof = line_mask.sum(1) / 255.0
    rows = np.where(prof >= min_fill * line_mask.shape[1])[0]
    lines, start = [], None
    prev = None
    for r in rows:
        if start is None:
            start = prev = r
        elif r - prev <= 2:
            prev = r
        else:
            lines.append((start + prev) / 2)
            start = prev = r
    if start is not None:
        lines.append((start + prev) / 2)
    return lines


def _find_staves(line_mask):
    """Template search on the row profile: five lines one spacing apart. Tolerates one faint line,
    short staves (last system) and noise. Returns ([(top, bottom)], spacing)."""
    h, w = line_mask.shape
    prof = line_mask.sum(1).astype(np.float64) / 255.0
    prof = np.convolve(prof, np.ones(3) / 3, mode="same")
    p0 = prof - prof.mean()
    ac = np.correlate(p0, p0, mode="full")[len(p0) - 1:]
    lo, hi = 6, min(110, len(ac) - 1)
    if hi <= lo or ac[lo:hi].max() <= 0:
        return [], 0.0
    s = int(lo + np.argmax(ac[lo:hi]))
    # refine: the autocorrelation can lock onto 2x spacing; check s/2 too
    half = s // 2
    if half >= lo and ac[half] > 0.6 * ac[s]:
        s = half
    t = max(30.0, 0.03 * w)
    n = h - 4 * s - 3
    if n <= 0:
        return [], float(s)
    score = np.zeros(n)
    hits = np.zeros(n, int)
    for y in range(1, n):
        vals = [prof[y + k * s - 1: y + k * s + 2].max() for k in range(5)]
        hits[y] = sum(v >= t for v in vals)
        score[y] = sum(min(v, 0.9 * w) for v in vals)
    cand = [y for y in range(1, n) if hits[y] == 5 or (hits[y] == 4 and score[y] >= 4 * 0.12 * w)]
    cand.sort(key=lambda y: -score[y])
    taken, staves = [], []
    for y in cand:
        if all(abs(y - z) > 3.2 * s for z in taken):
            taken.append(y)
            staves.append((float(y), float(y + 4 * s)))
    staves.sort()
    return staves, float(s)


def _group_staves(lines):
    """Group detected line rows into staves of 5 lines with consistent spacing."""
    if len(lines) < 5:
        return [], 0.0
    gaps = np.diff(lines)
    spacing = float(np.median(gaps[gaps < 3 * np.median(gaps)])) if len(gaps) else 0.0
    # the within-staff spacing is the smallest typical gap
    spacing = float(np.percentile(gaps, 30))
    staves, i = [], 0
    while i + 4 < len(lines):
        seg = lines[i:i + 5]
        d = np.diff(seg)
        if np.all(np.abs(d - spacing) <= 0.35 * spacing):
            staves.append((seg[0], seg[-1]))
            i += 5
        else:
            i += 1
    return staves, spacing


def analyze(img):
    page = rectify_page(img)
    b = _binary(page)
    ang = _deskew(b)
    if abs(ang) > 0.01:
        h, w = page.shape[:2]
        R = cv2.getRotationMatrix2D((w / 2, h / 2), ang, 1.0)
        page = cv2.warpAffine(page, R, (w, h), borderValue=(255, 255, 255))
        b = _binary(page)
    h, w = b.shape
    hk = max(30, w // 20)
    line_mask = cv2.morphologyEx(b, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (hk, 1)))
    staves, spacing = _find_staves(line_mask)
    # systems: adjacent staves joined by a vertical barline/brace in the gap between them,
    # looked for only near the left end of the staff (ignores the dark page border)
    vk = max(20, int(spacing * 3)) if spacing else 40
    vmask = cv2.morphologyEx(b, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, vk)))
    extents = []
    for top, bot in staves:
        region = line_mask[max(0, int(top) - 2):int(bot) + 3, :]
        xs = np.where(region.sum(0) > 0)[0]
        extents.append((int(xs.min()), int(xs.max())) if len(xs) else (0, w - 1))
    systems = []
    for i, (top, bot) in enumerate(staves):
        if i == 0:
            systems.append([0])
            continue
        gap_top, gap_bot = int(staves[i - 1][1]) + 2, int(top) - 2
        joined = False
        if gap_bot > gap_top:
            x0 = max(extents[i - 1][0], extents[i][0])
            x1 = x0 + max(12, int(0.2 * (min(extents[i - 1][1], extents[i][1]) - x0)))
            band = vmask[gap_top:gap_bot, max(0, x0 - 6):x1]
            if band.size:
                cols = np.where(band.sum(0) >= 0.55 * 255 * (gap_bot - gap_top))[0]
                joined = len(cols) > 0
        if joined:
            systems[-1].append(i)
        else:
            systems.append([i])
    systems_join = systems
    systems_gap = _systems_by_gaps(staves)
    sizes_join = {len(s) for s in systems_join}
    flags = []
    if len(sizes_join) == 1:
        final, method = systems_join, "barline"
        if systems_gap is not None and [len(s) for s in systems_gap] != [len(s) for s in systems_join]:
            flags.append("barline and spacing methods disagree")
    elif systems_gap is not None:
        final, method = systems_gap, "spacing"
        flags.append("barline grouping inconsistent; used spacing")
    else:
        final, method = systems_join, "barline (unsure)"
        flags.append("systems have different staff counts; cannot confirm")
    if not staves:
        flags.append("no staves found")
    return {"page": page, "staves": staves, "systems": final, "spacing": spacing, "deskew": ang,
            "method": method, "flags": flags, "systems_barline": systems_join, "systems_spacing": systems_gap,
            "extent": ((min(e[0] for e in extents), max(e[1] for e in extents)) if extents else None)}


def _clef_side_score(a):
    """Positive when the left end of the staves carries more ink than the right end (clef and key signature are on the left)."""
    if not a["staves"] or not a.get("extent"):
        return 0.0
    gray = cv2.cvtColor(a["page"], cv2.COLOR_BGR2GRAY)
    x0, x1 = a["extent"]
    band = max(8, int(0.08 * (x1 - x0)))
    rows = np.zeros(gray.shape[0], bool)
    for top, bot in a["staves"]:
        rows[max(0, int(top) - 3):int(bot) + 4] = True
    dark = gray[rows] < 110
    return float(dark[:, x0:x0 + band].mean() - dark[:, max(x0, x1 - band):x1].mean())


def auto_orient(img, max_side=1400):
    """Find which of the four rotations puts the page upright. Returns (rotated_full_size_image, degrees_clockwise).
    CONSERVATIVE on purpose: a wrong rotation ruins a page that would have read fine, a missed one does not.
    Step 1, sideways: upright and upside-down pages show their staves as long horizontal lines; a sideways page shows almost none.
      Only when the sideways pair (90, 270) clearly beats the upright pair (0, 180) is the page turned. Which of the two is picked
      by the clef side (clef and key signature are on the LEFT of each staff, so the correct view has more ink there).
    Step 2, upside down: the same cue is weak (it pointed the wrong way on a real hymn page), so a page is flipped 180 degrees only
      when BOTH views saw at least 4 staves and agree strongly (left ink minus right ink at least 0.12 in magnitude, opposite signs).
      Upside-down photos are therefore usually NOT corrected."""
    h, w = img.shape[:2]
    s = min(1.0, max_side / max(h, w))
    small = cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_AREA) if s < 1 else img
    codes = {0: None, 90: cv2.ROTATE_90_CLOCKWISE, 180: cv2.ROTATE_180, 270: cv2.ROTATE_90_COUNTERCLOCKWISE}
    found = {}
    for deg, code in codes.items():
        try:
            a = analyze(small if code is None else cv2.rotate(small, code))
        except Exception:
            continue
        found[deg] = (len(a["staves"]), a)
    if not found:
        return img, 0
    count = lambda pair: max((found[d][0] for d in pair if d in found), default=0)
    pa, pb = count((0, 180)), count((90, 270))
    best = 0
    if pb >= 5 and pb >= 3 * pa:  # clearly sideways
        present = [d for d in (90, 270) if d in found]
        ref = max(present, key=lambda d: found[d][0])
        other = 270 if ref == 90 else 90
        best = ref if _clef_side_score(found[ref][1]) >= 0 else other
    elif 0 in found and 180 in found and found[0][0] >= 4 and found[180][0] >= 4:
        s0, s180 = _clef_side_score(found[0][1]), _clef_side_score(found[180][1])
        # 0.12, not 0.08: on 70 upright test pages the strongest false "upside-down" evidence reached 0.079, and one page was turned
        # 180 degrees by mistake (read upside-down, 0% right). A missed flip costs far less than a wrong one.
        if s0 <= -0.12 and s180 >= 0.12:
            best = 180
    return (img if codes[best] is None else cv2.rotate(img, codes[best])), best


def _systems_by_gaps(staves):
    """Prior: systems on a page usually hold the same number of staves. Choose the equal split whose
    between-system gaps are clearly larger than its within-system gaps. Returns None when unclear."""
    n = len(staves)
    if n < 2:
        return [list(range(n))] if n else None
    gaps = [staves[i][0] - staves[i - 1][1] for i in range(1, n)]
    best, best_ratio = None, 1.25
    for k in range(1, n):
        if n % k:
            continue
        between = [gaps[j - 1] for j in range(k, n, k)]
        within = [g for idx, g in enumerate(gaps, 1) if idx % k]
        if not between:
            continue
        ratio = (np.mean(between) / np.mean(within)) if within else 0
        if within and ratio > best_ratio:
            best, best_ratio = k, ratio
    if best is None:
        return None
    return [list(range(i, i + best)) for i in range(0, n, best)]
