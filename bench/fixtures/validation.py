MAX_TITLE_LENGTH = 200
MAX_COLUMN_NAME_LENGTH = 40


class ValidationError(ValueError):
    pass


def validate_title(title):
    """Return the title if it is acceptable, else raise ValidationError."""
    if not title:
        raise ValidationError("title is empty")
    if len(title) > MAX_TITLE_LENGTH:
        raise ValidationError(f"title is longer than {MAX_TITLE_LENGTH} characters")
    return title


def validate_column_name(name, existing):
    """Return the name if it is acceptable and unused, else raise ValidationError."""
    if not name:
        raise ValidationError("column name is empty")
    if len(name) > MAX_COLUMN_NAME_LENGTH:
        raise ValidationError(f"column name is longer than {MAX_COLUMN_NAME_LENGTH} characters")
    if name in existing:
        raise ValidationError(f"column '{name}' already exists")
    return name


def validate_position(position, count):
    """Return the position if it is within a list of `count` items."""
    if not 0 <= position < count:
        raise ValidationError(f"position {position} is out of range")
    return position
