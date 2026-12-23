# MENU menu operations — the shared menu domain
# ──────────────────────────────────────────────
# Both transports answer `MENU` with the same facts — the NCI line reply and
# the built-in MCP tool's structuredContent differ only in how the rows and
# fields arrive — so the action set, the row/view types, the `value` decoding
# and the named operations plus list search helpers both clients inherit all
# live here. Observed behaviour is documented in
# docs/retroarch-nci/menu-operations.md.

import re
from dataclasses import dataclass
from enum import Enum
from typing import Literal

# The MENU action set — the actions both transports accept.
MenuAction = Literal["show", "open", "close", "select", "up", "down", "left", "right", "a", "b", "type"]

# The two `value` shapes a `MENU` row carries (docs/retroarch-nci/menu-operations.md):
# `...` marks a row that opens a submenu, `checked` the row's current choice.
MENU_VALUE_SUBMENU = "..."
MENU_VALUE_CHECKED = "checked"


class MenuEntryKind(Enum):
    """What a row does, read from its `value`: `...` makes it a submenu, any other
    value a single action — so callers need not decode the wire shape themselves."""

    SUBMENU = "submenu"
    ACTION = "action"


@dataclass
class MenuEntry:
    """One `MENU` row: an entry's index, label and value — `...` opens a list,
    `checked` is the current choice, empty when the entry is a plain action."""

    index: str
    label: str
    value: str = ""

    @property
    def kind(self) -> MenuEntryKind:
        """SUBMENU only for the `...` marker; every other value reads as one action."""
        return MenuEntryKind.SUBMENU if self.value == MENU_VALUE_SUBMENU else MenuEntryKind.ACTION

    @property
    def checked(self) -> bool:
        """True when `value` marks the row as the current choice."""
        return self.value == MENU_VALUE_CHECKED


@dataclass
class MenuView:
    """What `MENU` answers after an action: where the menu stands and what it shows.

    A closed menu is `closed` with nothing else set; a menu waiting on text
    carries `keyboard`, one waiting on a confirmation carries `message`.
    `more`/`next` page a cut-short list — they come from the MCP tool's
    structuredContent; the line reply just stops at its last entry.
    """

    closed: bool = False
    title: str = ""
    path: str | None = None
    entries: tuple[MenuEntry, ...] = ()
    selected: int | None = None
    count: int | None = None
    keyboard: str | None = None
    message: str | None = None
    more: bool = False
    next: int | None = None


def find_menu_entry(view: MenuView, pattern: str | re.Pattern[str]) -> MenuEntry | None:
    """The first entry whose label matches: a str is a case-insensitive literal
    substring, a compiled Pattern a regex search.
    """
    if isinstance(pattern, re.Pattern):
        return next((entry for entry in view.entries if pattern.search(entry.label)), None)
    needle = pattern.casefold()
    return next((entry for entry in view.entries if needle in entry.label.casefold()), None)


@dataclass(frozen=True)
class MenuSearchResult:
    """Where a list search ended: the match (None when no level held one), the view
    it sits in (the last searched level's when nothing matched), every level walked
    with the starting list first, and whether that last level was the top one."""

    match: MenuEntry | None
    view: MenuView
    walked: tuple[MenuView, ...]
    reached_top: bool


class MenuNavigationMixin:
    """Named `MENU` operations and list helpers, shared by both clients.

    Each client keeps its own transport in `menu()`; everything else here is the
    documented surface (docs/retroarch-nci/menu-operations.md) under intent-named
    calls, so neither client re-declares it.
    """

    async def menu(
        self,
        action: MenuAction,
        *,
        text: str | None = None,
        index: int | None = None,
        from_: int | None = None,
    ) -> MenuView:
        """Declared here as the contract the operations below drive; each client
        implements it over its own transport.
        """
        raise NotImplementedError

    async def menu_show(self, from_: int | None = None) -> MenuView:
        """The menu as it stands, read-only; `from_` starts a long list at that entry."""
        return await self.menu("show", from_=from_)

    async def menu_open(self) -> MenuView:
        """Open the menu and answer the view it opens on."""
        return await self.menu("open")

    async def menu_close(self) -> MenuView:
        """Close the menu; the answer is the closed view."""
        return await self.menu("close")

    async def menu_back(self) -> MenuView:
        """One level up along `path`."""
        return await self.menu("b")

    async def menu_up(self) -> MenuView:
        """Move the cursor up one row."""
        return await self.menu("up")

    async def menu_down(self) -> MenuView:
        """Move the cursor down one row."""
        return await self.menu("down")

    async def menu_left(self, index: int | None = None) -> MenuView:
        """Step the selected row's value back; `index` acts on another row."""
        return await self.menu("left", index=index)

    async def menu_right(self, index: int | None = None) -> MenuView:
        """Step the selected row's value forward; `index` acts on another row."""
        return await self.menu("right", index=index)

    async def menu_select(self, index: int) -> MenuView:
        """Move the cursor to `index` in one step."""
        return await self.menu("select", index=index)

    async def menu_confirm(self, index: int | None = None) -> MenuView:
        """Activate the selected row (or `index`); a row of kind SUBMENU opens its list."""
        return await self.menu("a", index=index)

    async def menu_type(self, text: str) -> MenuView:
        """Enter `text` whole into the open keyboard prompt and submit it."""
        return await self.menu("type", text=text)

    async def menu_find(
        self,
        pattern: str | re.Pattern[str],
        *,
        view: MenuView | None = None,
    ) -> MenuSearchResult:
        """Search one list — the current one unless `view` gives another — for the first
        label matching `pattern`, following the `more`/`next` pages of a long list.
        """
        view = view if view is not None else await self.menu_show()
        if view.closed:
            raise RuntimeError("the menu is closed — open it before searching its lists")
        entry, page = await self._menu_find_page(view, pattern)
        return MenuSearchResult(match=entry, view=page, walked=(view,), reached_top=view.path is None)

    async def menu_find_up(
        self,
        pattern: str | re.Pattern[str],
        *,
        view: MenuView | None = None,
    ) -> MenuSearchResult:
        """Search the current list (or `view`), then each list above it, until a label
        matches or the top level is reached; `walked` is the route taken upward.
        """
        view = view if view is not None else await self.menu_show()
        if view.closed:
            raise RuntimeError("the menu is closed — open it before searching its lists")
        walked: list[MenuView] = []
        while True:
            walked.append(view)
            entry, page = await self._menu_find_page(view, pattern)
            if entry is not None:
                return MenuSearchResult(
                    match=entry,
                    view=page,
                    walked=tuple(walked),
                    reached_top=view.path is None,
                )
            # No PATH means the top level — nothing above it left to search.
            if view.path is None:
                return MenuSearchResult(match=None, view=page, walked=tuple(walked), reached_top=True)
            up = await self.menu_back()
            if up.closed:
                # The menu went away mid-walk (closed elsewhere): end short of the top.
                return MenuSearchResult(match=None, view=page, walked=tuple(walked), reached_top=False)
            view = up

    async def _menu_find_page(
        self,
        view: MenuView,
        pattern: str | re.Pattern[str],
    ) -> tuple[MenuEntry | None, MenuView]:
        """Search one level's pages in order, answering the match and the page it sat on.

        A line reply never carries `more`/`next`, so a list cut short there is all
        the search can see on that transport.
        """
        page = view
        while True:
            entry = find_menu_entry(page, pattern)
            if entry is not None:
                return entry, page
            next_from = page.next
            if not page.more or next_from is None:
                return None, page
            page = await self.menu_show(from_=next_from)
            if page.closed:
                return None, page
