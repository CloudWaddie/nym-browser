import json
import re
from pathlib import Path
from zipfile import ZipFile


def add_settings(files, edits, content, replace, toolkit):
    source = Path(__file__)
    with ZipFile(toolkit) as archive:
        regions = archive.read(
            "localization/en-US/toolkit/intl/regionNames.ftl"
        ).decode()
    countries = sorted(
        set(re.findall(r"^region-name-([a-z]{2})(?:-\d+)? =", regions, re.MULTILINE))
    )
    groups = json.loads((source.parents[1] / "proxy/options.json").read_text())
    files[content + "nym/options.js"] = (
        f"const groups = {json.dumps(groups)};\nconst countries = {json.dumps(countries)};"
    ).encode()
    for name in (
        "advanced.xhtml",
        "advanced.js",
        "advanced.css",
        "settings.css",
        "connection-log.xhtml",
        "connection-log.js",
        "connection-log.css",
    ):
        files[content + "nym/" + name] = (source.parent / name).read_bytes()
    for ext in (".mjs", ".svg"):
        files[content + "nym/settings" + ext] = source.with_suffix(ext).read_bytes()
    files["localization/en-US/browser/preferences/nym.ftl"] = source.with_suffix(
        ".ftl"
    ).read_bytes()

    def preferences_page(text):
        text = replace(
            text,
            "</head>",
            '<link rel="localization" href="browser/preferences/nym.ftl"/>\n'
            '<link rel="stylesheet" href="chrome://browser/content/nym/settings.css"/>\n</head>',
        )
        anchor = '<html:moz-page-nav-button id="category-privacy"'
        return replace(
            text,
            anchor,
            """<html:moz-page-nav-button id="category-nym" view="paneNym"
        iconsrc="chrome://browser/content/nym/settings.svg"
        data-l10n-id="nym-pane-title"/>
      """
            + anchor,
        )

    def preferences_script(text):
        anchor = "const CONFIG_PANES = Object.freeze({"
        return replace(
            text,
            anchor,
            anchor
            + """
  nym: {
    l10nId: "nym-pane-header",
    iconSrc: "chrome://browser/content/nym/settings.svg",
    groupIds: ["nymConnection", "nymModes", "nymAppearance", "nymUpdates"],
    module: "chrome://browser/content/nym/settings.mjs",
  },""",
        )

    edits[content + "preferences/preferences.xhtml"] = preferences_page
    edits[content + "preferences/preferences.js"] = preferences_script
