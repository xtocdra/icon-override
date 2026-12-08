"""Use the symbolic icons of another icon theme.

Symbolic icons are the single-colour icons in title bars, menus and toolbars
(window-close-symbolic, open-menu-symbolic, ...). We build a small theme that
holds only the symbolic icons of the theme the user picked, and that inherits
from the theme the user already uses. All other icons stay exactly as they are.
"""
import os
import re
import shutil
import tempfile

from gi.repository import Gio, GLib

THEME = "IconOverride-Symbolic"
LEGACY = "IconOverride-Buttons"      # made by version 0.3.0
OWN_PREFIX = "IconOverride-"
FALLBACK_BASE = "Adwaita"
SYMBOLIC = re.compile(r"(-symbolic(-(rtl|ltr))?\.svg|\.symbolic\.png)$")
MAX_FILE = 1024 * 1024
SECTION_KEYS = ("Size", "Type", "MinSize", "MaxSize", "Scale", "Context", "Threshold")
# Symbolic icons that stand for files and folders (Files shows these in its main
# view and as emblems). They are skipped by default so those keep the user's own icons.
FILE_ICONS = re.compile(
    r"^(folder(?!-new$)(-.*)?|inode-.*|text-x-.*|image-x-.*|audio-x-.*|video-x-.*|font-x-.*"
    r"|package-x-.*|x-office-.*|x-content-.*|application-x-.*|application-vnd.*|application-pdf"
    r"|application-zip|application-rtf|application-octet-stream|emblem-.*|unknown)$")
SAFE_VALUE = re.compile(r"^[A-Za-z0-9_.-]+$")
SAFE_DIR = re.compile(r"^[\w.@+-]+(/[\w.@+-]+)*$")
PREVIEW = ["window-close-symbolic", "window-minimize-symbolic",
           "window-maximize-symbolic", "open-menu-symbolic", "edit-find-symbolic"]


class SymbolicError(Exception):
    pass


class DesktopSettings:
    """The user's icon theme setting (org.gnome.desktop.interface)."""

    def __init__(self):
        source = Gio.SettingsSchemaSource.get_default()
        if source is None or source.lookup("org.gnome.desktop.interface", True) is None:
            raise SymbolicError("GNOME desktop settings are not available here")
        self._settings = Gio.Settings.new("org.gnome.desktop.interface")

    def get_theme(self):
        return self._settings.get_string("icon-theme")

    def set_theme(self, name):
        self._settings.set_string("icon-theme", name)
        Gio.Settings.sync()


def default_icons_dir():
    return os.path.join(GLib.get_user_data_dir(), "icons")


def search_dirs():
    return [default_icons_dir(), os.path.expanduser("~/.icons"),
            *[os.path.join(d, "icons") for d in GLib.get_system_data_dirs()]]


def _load_index(path):
    kf = GLib.KeyFile()
    try:
        kf.load_from_file(os.path.join(path, "index.theme"), GLib.KeyFileFlags.NONE)
        kf.get_string("Icon Theme", "Name")
    except GLib.Error as e:
        raise SymbolicError(f"{path} is not an icon theme") from e
    return kf


def _list(kf, key):
    try:
        return [x.strip() for x in kf.get_string("Icon Theme", key).split(",") if x.strip()]
    except GLib.Error:
        return []


def _chain(theme_path, dirs):
    """The theme followed by the themes it inherits from (hicolor excluded)."""
    chain, seen, queue = [], set(), [theme_path]
    while queue:
        path = queue.pop(0)
        real = os.path.realpath(path)
        if real in seen:
            continue
        seen.add(real)
        try:
            kf = _load_index(path)
        except SymbolicError:
            if not chain:
                raise
            continue
        chain.append((path, kf))
        for parent in _list(kf, "Inherits"):
            if parent == "hicolor" or parent.startswith(OWN_PREFIX):
                continue
            for base in dirs:
                candidate = os.path.join(base, parent)
                if os.path.isfile(os.path.join(candidate, "index.theme")):
                    queue.append(candidate)
                    break
    return chain


def _is_file_icon(filename):
    return bool(FILE_ICONS.match(SYMBOLIC.sub("", filename)))


def _symbolic_dirs(chain, keep_file_icons=False):
    """Yield (relative dir, section values, [file names]) for dirs holding symbolic icons.

    With keep_file_icons, file type and folder icons are left out."""
    for path, kf in chain:
        for rel in _list(kf, "Directories") + _list(kf, "ScaledDirectories"):
            if not SAFE_DIR.match(rel) or ".." in rel.split("/"):
                continue
            folder = os.path.join(path, rel)
            if not os.path.isdir(folder) or not kf.has_group(rel):
                continue
            section = {}
            for key in SECTION_KEYS:
                try:
                    value = kf.get_string(rel, key)
                except GLib.Error:
                    continue
                if SAFE_VALUE.match(value):
                    section[key] = value
            if "Size" not in section:
                continue
            if keep_file_icons and (section.get("Context", "").lower() == "mimetypes"
                                    or "mimetypes" in rel.lower().split("/")):
                continue
            files = [f for f in sorted(os.listdir(folder))
                     if SYMBOLIC.search(f) and os.path.isfile(os.path.join(folder, f))
                     and os.path.getsize(os.path.join(folder, f)) <= MAX_FILE
                     and not (keep_file_icons and _is_file_icon(f))]
            if files:
                yield rel, folder, section, files


def preview(theme_path, names=PREVIEW, dirs=None):
    """{icon name: file} for some symbolic icons of the theme (for a preview)."""
    found = {}
    for _rel, folder, _section, files in _symbolic_dirs(_chain(theme_path, dirs or search_dirs())):
        for name in names:
            if name not in found and name + ".svg" in files:
                found[name] = os.path.join(folder, name + ".svg")
    return found


def _read_key(index, key):
    try:
        with open(index, encoding="utf-8") as f:
            m = re.search(rf"^{re.escape(key)}=(.+)$", f.read(), re.M)
    except OSError:
        return None
    return m.group(1).strip() if m else None


def _base_for(current, icons_dir):
    if current in (THEME, LEGACY):
        return _read_key(os.path.join(icons_dir, current, "index.theme"),
                         "X-IconOverride-Base") or FALLBACK_BASE
    return current or FALLBACK_BASE


def source(icons_dir=None):
    """Name of the theme the symbolic icons come from, or None."""
    icons_dir = icons_dir or default_icons_dir()
    return _read_key(os.path.join(icons_dir, THEME, "index.theme"), "X-IconOverride-SourceName")


def keeps_file_icons(icons_dir=None):
    """Whether the applied theme leaves file and folder icons alone (default True)."""
    icons_dir = icons_dir or default_icons_dir()
    return _read_key(os.path.join(icons_dir, THEME, "index.theme"),
                     "X-IconOverride-KeepFiles") != "false"


def is_active(settings, icons_dir=None):
    """True when our theme is in use (or nothing is overridden)."""
    return source(icons_dir) is None or settings.get_theme() == THEME


def _remove(path):
    if os.path.basename(path).startswith((OWN_PREFIX, ".IconOverride-")) \
            and os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path, ignore_errors=True)


def _index_text(base, source_id, source_name, sections, keep_file_icons):
    plain = [d for d, s in sections.items() if s.get("Scale", "1") == "1"]
    scaled = [d for d in sections if d not in plain]
    lines = ["[Icon Theme]", "Name=Icon Override Symbolic",
             "Comment=Symbolic icons chosen in Icon Override",
             f"Inherits={base}", f"Directories={','.join(plain)}"]
    if scaled:
        lines.append(f"ScaledDirectories={','.join(scaled)}")
    lines += [f"X-IconOverride-Base={base}", f"X-IconOverride-Source={source_id}",
              f"X-IconOverride-SourceName={source_name}",
              f"X-IconOverride-KeepFiles={'true' if keep_file_icons else 'false'}", ""]
    for rel, section in sections.items():
        lines.append(f"[{rel}]")
        lines += [f"{k}={v}" for k, v in section.items()]
        lines.append("")
    return "\n".join(lines)


def apply(theme_path, settings, icons_dir=None, dirs=None, keep_file_icons=True):
    """Use the symbolic icons of theme_path. Returns how many icons were copied.

    keep_file_icons leaves folder, file type and emblem icons to the user's own theme."""
    icons_dir = icons_dir or default_icons_dir()
    theme_path = os.path.abspath(theme_path)
    source_id = os.path.basename(theme_path)
    if source_id.startswith(OWN_PREFIX):
        raise SymbolicError("Pick one of your own icon themes")
    chain = _chain(theme_path, dirs or search_dirs())
    try:
        name = chain[0][1].get_string("Icon Theme", "Name")
    except GLib.Error:
        name = source_id
    name = re.sub(r"[^\w .+()-]", "", name) or source_id
    source_id = re.sub(r"[^\w .+()-]", "", source_id) or "theme"

    current = settings.get_theme()
    base = _base_for(current, icons_dir)
    os.makedirs(icons_dir, exist_ok=True)
    new = tempfile.mkdtemp(prefix=".IconOverride-new-", dir=icons_dir)
    try:
        sections, count = {}, 0
        for rel, folder, section, files in _symbolic_dirs(chain, keep_file_icons):
            target = os.path.join(new, rel)
            os.makedirs(target, exist_ok=True)
            for filename in files:
                destination = os.path.join(target, filename)
                if not os.path.exists(destination):  # the chosen theme wins over its parents
                    shutil.copyfile(os.path.join(folder, filename), destination)
                    count += 1
            sections.setdefault(rel, section)
        if not count:
            raise SymbolicError("This theme has no symbolic icons")
        with open(os.path.join(new, "index.theme"), "w", encoding="utf-8") as f:
            f.write(_index_text(base, source_id, name, sections, keep_file_icons))
        os.chmod(new, 0o755)
        final = os.path.join(icons_dir, THEME)
        old = None
        if os.path.exists(final):
            old = os.path.join(icons_dir, ".IconOverride-old-")
            _remove(old)
            os.rename(final, old)
        os.rename(new, final)
        new = None
        if old:
            _remove(old)
    finally:
        if new:
            _remove(new)
    if current != THEME:
        settings.set_theme(THEME)
    _remove(os.path.join(icons_dir, LEGACY))
    return count


def reset(settings, icons_dir=None):
    """Go back to the user's own icon theme and delete our theme."""
    icons_dir = icons_dir or default_icons_dir()
    current = settings.get_theme()
    if current in (THEME, LEGACY):
        settings.set_theme(_base_for(current, icons_dir))
    _remove(os.path.join(icons_dir, THEME))
    _remove(os.path.join(icons_dir, LEGACY))
