# OPTION / CORE_OPTION values parsing
# ────────────────────────────────────
# Both transports carry an option's accepted values as a single
# `|`-separated field — absent when the reply is the plain listing.


def parse_option_values(raw: str) -> tuple[str, ...]:
    """The values an option takes, split from its `|`-separated field.

    An empty field means the listing form: the option was not asked for
    by key, so no values are listed.
    """
    return tuple(raw.split("|")) if raw else ()
