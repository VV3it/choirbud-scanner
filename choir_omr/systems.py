"""Split a page into systems with computer vision and stitch homr's per-system results back together."""
import xml.etree.ElementTree as ET


def split_by_groups(analysis, groups):
    """analysis: result of cv_staves.analyze(). groups: lists of staff indices that belong together (they may hold different
    numbers of staves). Returns one cropped image (numpy array) per group, cut halfway through the gaps between groups."""
    staves, page, s = analysis["staves"], analysis["page"], analysis["spacing"]
    if not staves or not groups:
        return None
    h = page.shape[0]
    pad = int(4 * s)
    crops = []
    for gi, g in enumerate(groups):
        top, bot = staves[g[0]][0], staves[g[-1]][1]
        y0 = int(max(0, top - pad)) if gi == 0 else int((staves[groups[gi - 1][-1]][1] + top) / 2)
        y1 = int(min(h, bot + pad)) if gi == len(groups) - 1 else int((bot + staves[groups[gi + 1][0]][0]) / 2)
        crops.append(page[y0:y1, :])
    return crops


def split_systems(analysis, k):
    """k: staves per system (from the user's layout choice). Cuts the staves into consecutive chunks of k.
    Returns a list of cropped system images, or None if the staff count is not a multiple of k."""
    n = len(analysis["staves"])
    if n == 0 or n % k:
        return None
    return split_by_groups(analysis, [list(range(i, i + k)) for i in range(0, n, k)])


def merge_systems(xml_texts):
    """Each text must have the same number of <part>s. Appends each part's measures in order and renumbers them."""
    roots = [ET.fromstring(t) for t in xml_texts]
    base = roots[0]
    base_parts = base.findall("part")
    for r in roots[1:]:
        parts = r.findall("part")
        if len(parts) != len(base_parts):
            return None
        for bp, p in zip(base_parts, parts):
            for m in p.findall("measure"):
                bp.append(m)
    for bp in base_parts:
        for i, m in enumerate(bp.findall("measure"), 1):
            m.set("number", str(i))
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(base, encoding="unicode")
