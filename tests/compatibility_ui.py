"""Exercise the desktop's offline records through the packaged Settings action."""

import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gtk_flow import (
    Adw,
    Gtk,
    app,
    check,
    children,
    click,
    dialog,
    first,
    main,
    page,
    wait,
)


def workflow():
    page("設定")
    with patch.object(app.jobs, "submit") as launch:
        click(app.body, "アプリの動作確認")
        form = dialog()
        search = first(form, Gtk.SearchEntry)

        def visible():
            return [w for w in children(form) if isinstance(w, Gtk.Expander) and w.get_visible()]

        count = len(visible())
        check("The app list loads offline", count >= 13)
        search.set_text("ＤＩＳＣＯＲＤ 1.0.9274")
        yield from wait(lambda: len(visible()) == 1 and visible()[0].get_expanded(), 5)
        entry, = visible()
        rows = [w for w in children(entry) if isinstance(w, Adw.ActionRow)]
        check("Reaching the sign-in screen does not imply successful authentication",
              len(rows) == 6 and "起動" in rows[1].get_title() and "確認済み" in rows[1].get_title()
              and "ログイン" in rows[2].get_title() and "未確認" in rows[2].get_title())
        for extension, name in (("pdf", "SumatraPDF"), ("xlsx", "LibreOffice")):
            for query in (extension, f".{extension}"):
                search.set_text(query)
                yield from wait(lambda name=name: len(visible()) == 1 and name in visible()[0].get_label(), 5)
                check(f"{query} selects {name}", visible()[0].get_expanded())
        # Both games also appear in each other's test notes.
        for query, name in (("ＳＵＰＥＲＴＵＸ", "SuperTux"), ("openttd", "OpenTTD")):
            search.set_text(query)
            yield from wait(lambda name=name: any(
                item.get_expanded() and name in item.get_label() for item in visible()
            ), 5)
            check(f"{query} also finds related records", len(visible()) > 1)
            expanded = [item.get_label() for item in visible() if item.get_expanded()]
            check(f"{query} expands only the matching title", len(expanded) == 1 and name in expanded[0])
        search.set_text("no-such-application")
        yield from wait(lambda: not visible(), 5)
        check("An empty search result is explained",
              any(isinstance(item, Gtk.Label) and item.get_visible() and "該当する記録" in item.get_text()
                  for item in children(form)))
        search.set_text("")
        yield from wait(lambda: len(visible()) == count, 5)
        form.close()
        launch.assert_not_called()


if __name__ == "__main__":
    sys.exit(main(workflow))
