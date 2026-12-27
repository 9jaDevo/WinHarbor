"""Read-only test records shared by the website and the offline desktop."""

import json
import os
from importlib.resources import files

# Keep citations on the version that contains the original observations.
RECORDS = "https://github.com/AtsukiMC/WinHarbor/blob/v3.5.1/docs/"


def catalog(language):
    data = json.loads(files("winharbor").joinpath("assets", "compatibility.json").read_bytes())
    labels = {key: value[language] for key, value in data["labels"].items()}
    apps = []
    for entry in data["apps"]:
        name = entry.get("name_en", entry["name"]) if language == "en" else entry["name"]
        environment = entry["environment"][language]
        # Include both names, so a Japanese search can also find an English product name.
        keywords = [entry["name"], entry.get("name_en", ""), entry["version"], environment]
        keywords.extend(entry.get("extensions", ()))
        results = []
        for key, task in data["tasks"].items():
            result = entry["results"].get(key)
            status = result["status"] if result else "untested"
            note = result[language] if result else ""
            if result:
                keywords.extend((task[language], note))
            results.append({
                "task": task[language], "status": status,
                "label": data["statuses"][status][language], "note": note,
            })
        apps.append({
            "name": name, "version": entry["version"], "environment": environment,
            "source": RECORDS + entry["source"], "results": results, "keywords": " ".join(keywords),
        })
    return {"labels": labels, "apps": apps}


def show(app):
    # The website needs neither GTK nor access to the user's settings.
    from . import i18n
    from .common import search_key
    from .widgets import Gtk, details, listing, row, text

    records = catalog(i18n.language(os.environ, i18n.preference()))
    labels = records["labels"]
    form = app.dialogs.form(labels["title"], width=620, height=620)
    search = Gtk.SearchEntry(placeholder_text=labels["search"])
    empty = text(labels["empty"], "dim-label", visible=False)
    form.append(text(labels["intro"]), search, empty)
    sections = []
    for entry in records["apps"]:
        rows = listing()
        for result in entry["results"]:
            item = row(result["task"] + "  ·  " + result["label"], result["note"])
            item.set_subtitle_lines(0)
            rows.append(item)
        link = Gtk.LinkButton.new_with_label(entry["source"], labels["source"])
        link.set_halign(Gtk.Align.START)
        section = details(text(entry["environment"], "dim-label"), rows, link,
                          title=f'{entry["name"]}  {entry["version"]}'.strip())
        form.append(section)
        sections.append((section, search_key(entry["name"]), search_key(entry["keywords"])))

    def filter_results(field):
        query = search_key(field.get_text())
        terms = query.split()
        matches = []
        exact = None
        for section, name, keywords in sections:
            match = all(term in keywords for term in terms)
            section.set_visible(match)
            section.set_expanded(False)
            if match:
                matches.append(section)
                if name == query:
                    exact = section
        empty.set_visible(not matches)
        if exact is not None:
            exact.set_expanded(True)
        elif len(matches) == 1:
            matches[0].set_expanded(True)

    search.connect("search-changed", filter_results)
    form.present()
    search.grab_focus()
