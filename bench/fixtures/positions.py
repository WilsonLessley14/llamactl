def positions_after_move(items, source, target):
    """Move one item in a list of (id, position) pairs and renumber the rest.

    The item at position `source` ends up at `target`. Items in between shift by
    one to close the gap. The order of the returned list matches `items`.
    """
    result = []
    for item_id, position in items:
        if position == source:
            new = target
        elif source < target and source < position < target:
            new = position - 1
        elif source > target and target <= position < source:
            new = position + 1
        else:
            new = position
        result.append((item_id, new))
    return result
