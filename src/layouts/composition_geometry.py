"""Pure geometry helpers for the image-first gallery compositions.

Keep layout calculations independent of GTK so responsive bounds and
non-overlap invariants can be exercised in the dependency-light test suite.
"""


def layout_rects(mode, width, height, count, focus=0):
    """Return (x, y, width, height, wallpaper_index) rectangles.

    Hero and editorial layouts stay within the canvas. Cinematic cards may
    intentionally extend beyond its horizontal edges to create depth; the
    canvas clips those neighboring cards.
    """
    if count <= 0 or width < 1 or height < 1:
        return []

    focus = max(0, min(count - 1, focus))
    # Keep gutters proportional on compact allocations. A fixed 8px minimum
    # made the cards start outside very narrow canvases and could leave the
    # Hero thumbnail rail taller than the entire remaining viewport.
    gap = min(16.0, width / 16.0, height / 16.0,
              max(0.5, min(width, height) * 0.012))
    rects = []

    if mode == "hero":
        hero_h = max(height * 0.56, height - 190)
        rects.append((gap, gap, width - 2 * gap, hero_h - gap, focus))
        strip_y = hero_h + gap
        candidates = [index for index in range(count) if index != focus]
        visible_count = min(6, len(candidates))
        thumb_w = (width - gap * (visible_count + 1)) / max(1, visible_count)
        start = max(0, min(focus - visible_count // 2,
                           len(candidates) - visible_count))
        for slot in range(visible_count):
            index = candidates[start + slot]
            rects.append((
                gap + slot * (thumb_w + gap),
                strip_y,
                thumb_w,
                max(0.0, height - strip_y - gap),
                index,
            ))
    elif mode == "editorial":
        lead_w = width * 0.57
        lead_h = height * 0.64
        rects.append((gap, gap, lead_w - gap, lead_h - gap, focus))

        right_x = lead_w + gap
        right_w = width - right_x - gap
        top_h = height * 0.36
        if count > 1:
            rects.append((right_x, gap, right_w, top_h,
                          (focus + 1) % count))

        # The lower row begins below the lead image, not below the smaller
        # upper-right tile. Using top_h here made both lower tiles extend
        # 28% beyond the canvas and be clipped at the bottom.
        lower_y = lead_h + gap
        lower_h = max(1.0, height - lower_y - gap)
        left_w = (width - 3 * gap) * 0.42
        if count > 2:
            rects.append((gap, lower_y, left_w, lower_h,
                          (focus + 2) % count))
        if count > 3:
            rects.append((left_w + gap * 2, lower_y,
                          width - left_w - 3 * gap, lower_h,
                          (focus + 3) % count))
        if count > 4:
            # A fifth image is a compact accent tile in the right column.
            accent_y = top_h + gap * 2
            accent_h = min(lower_h * 0.36, lower_y - accent_y - gap)
            if accent_h > 0:
                rects.append((right_x, accent_y, right_w * 0.48, accent_h,
                              (focus + 4) % count))
    elif mode == "cinematic":
        card_w = min(width * 0.54, height * 1.05)
        card_h = min(height * 0.78, card_w * 0.68)
        center_x, center_y = width / 2, height / 2
        for relative in (2, -2, 1, -1, 0):
            index = focus + relative
            if 0 <= index < count:
                scale = 0.58 if abs(relative) == 2 else (
                    0.78 if abs(relative) == 1 else 1
                )
                card_width, card_height = card_w * scale, card_h * scale
                x = center_x + relative * card_w * 0.43 - card_width / 2
                y = center_y - card_height / 2 + abs(relative) * 8
                rects.append((x, y, card_width, card_height, index))

    return rects
