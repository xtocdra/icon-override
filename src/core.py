"""Override logic for Icon Override. Depends on GLib only, not on GTK."""
import glob
import hashlib
import json
import os
import re
import tempfile
from dataclasses import dataclass

from gi.repository import Gio, GLib

GROUP = "Desktop Entry"
CREATED = "X-IconOverride-Created"    # we made this file: restore deletes it
ORIGINAL = "X-IconOverride-Original"  # we edited this file: restore puts Icon back
ICON_SUBDIR = "icon-override"
ICON_EXTS = ("svg", "png")
MAX_ICON_BYTES = 5 * 1024 * 1024
ID_RE = re.compile(r"^[\w][\w.+@ ()-]*\.desktop$")


class OverrideError(Exception):
    pass


@dataclass
class Scope:
    """Where one kind of override is written."""
    data_dir: str        # e.g. ~/.local/share or /usr/local/share
    source_dirs: list    # data dirs searched for the file, highest priority first
    system: bool = False
    config_dir: str = ""  # holds the GNOME Shell override list

    @property
    def apps_dir(self):
        return os.path.join(self.data_dir, "applications")


def user_data_dirs():
    return [GLib.get_user_data_dir(), *GLib.get_system_data_dirs()]


def user_scope():
    dirs = _unique(user_data_dirs())
    return Scope(dirs[0], dirs,
                 config_dir=os.path.join(GLib.get_user_config_dir(), "icon-override"))


def system_scope():
    # Fixed list on purpose: the root helper must not trust the environment.
    return Scope("/usr/local/share",
                 ["/var/lib/flatpak/exports/share", "/usr/local/share",
                  "/usr/share", "/var/lib/snapd/desktop"], system=True,
                 config_dir="/etc/icon-override")


def _unique(paths):
    return list(dict.fromkeys(os.path.normpath(p) for p in paths))


def desktop_files(data_dir):
    """Map desktop ID -> path for one data dir (subdirectories become 'a-b')."""
    base = os.path.join(data_dir, "applications")
    found = {}
    for root, dirs, files in os.walk(base):
        dirs.sort()
        for name in sorted(files):
            if name.endswith(".desktop"):
                path = os.path.join(root, name)
                found.setdefault(os.path.relpath(path, base).replace(os.sep, "-"), path)
    return found


def find_file(desktop_id, data_dirs):
    """Return (data_dir, path) of the file that wins for this ID, or None."""
    for data_dir in data_dirs:
        path = desktop_files(data_dir).get(desktop_id)
        if path and os.path.exists(path):
            return data_dir, path
    return None


def load(path):
    kf = GLib.KeyFile()
    try:
        kf.load_from_file(path, GLib.KeyFileFlags.KEEP_COMMENTS
                          | GLib.KeyFileFlags.KEEP_TRANSLATIONS)
        if not kf.has_group(GROUP):
            raise OverrideError(f"{path} has no [{GROUP}] section")
    except GLib.Error as e:
        raise OverrideError(f"Cannot read {path}: {e.message}") from e
    return kf


def get(kf, key):
    try:
        return kf.get_string(GROUP, key)
    except GLib.Error:
        return None


def _keys(kf):
    return kf.get_keys(GROUP)[0]


def _is_true(kf, key):
    return get(kf, key) == "true"


@dataclass
class App:
    desktop_id: str
    name: str
    path: str            # the file that is currently in effect
    icon: str            # icon currently in effect
    original_icon: str   # icon before any override by this app
    hidden: bool


def list_apps(data_dirs=None):
    data_dirs = _unique(data_dirs or user_data_dirs())
    chains = {}
    for data_dir in data_dirs:
        for desktop_id, path in desktop_files(data_dir).items():
            if os.path.exists(path):
                chains.setdefault(desktop_id, []).append(path)
    apps = []
    for desktop_id, paths in chains.items():
        try:
            kf = load(paths[0])
        except OverrideError:
            continue
        if get(kf, "Type") != "Application":
            continue
        try:
            name = kf.get_locale_string(GROUP, "Name", None)
        except GLib.Error:
            name = desktop_id
        apps.append(App(desktop_id, name, paths[0], get(kf, "Icon") or "",
                        _original_icon(paths),
                        _is_true(kf, "NoDisplay") or _is_true(kf, "Hidden")))
    return sorted(apps, key=lambda a: a.name.casefold())


def _original_icon(paths):
    for path in paths:
        try:
            kf = load(path)
        except OverrideError:
            continue
        if _is_true(kf, CREATED):
            continue
        saved = get(kf, ORIGINAL)
        return saved if saved is not None else (get(kf, "Icon") or "")
    return ""


def _check_icon(icon_bytes, ext):
    ext = ext.lower()
    if ext not in ICON_EXTS:
        raise OverrideError("The icon must be an SVG or PNG file")
    if not 0 < len(icon_bytes) <= MAX_ICON_BYTES:
        raise OverrideError("The icon file is empty or larger than 5 MB")
    return ext


def _check_id(desktop_id):
    if not ID_RE.match(desktop_id):
        raise OverrideError(f"Unsupported desktop file name: {desktop_id!r}")


def _atomic_write(path, data, mode):
    fd, tmp = tempfile.mkstemp(prefix=".icon-override-", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _makedirs(path):
    """Like makedirs, but new directories are readable by everyone."""
    if not os.path.isdir(path):
        _makedirs(os.path.dirname(path))
        os.mkdir(path)
        os.chmod(path, 0o755)


def _icon_files(scope, desktop_id):
    stem = glob.escape(desktop_id[:-len(".desktop")])
    pattern = os.path.join(glob.escape(scope.data_dir), ICON_SUBDIR,
                           stem + "-" + "[0-9a-f]" * 10 + ".*")
    return glob.glob(pattern)


def _target(scope, desktop_id):
    """Existing file in the scope's own directory, else the new flat path."""
    existing = desktop_files(scope.data_dir).get(desktop_id)
    return existing or os.path.join(scope.apps_dir, desktop_id)


def apply(scope, desktop_id, icon_bytes, ext):
    """Point desktop_id at a private copy of the icon. Returns the written file."""
    _check_id(desktop_id)
    ext = _check_icon(icon_bytes, ext)

    found = find_file(desktop_id, scope.source_dirs)
    if not found:
        raise OverrideError(f"No {desktop_id} that can be overridden here")
    source_dir, source = found
    # A system override only works if our directory outranks the source.
    order = scope.source_dirs
    if order.index(source_dir) < order.index(scope.data_dir):
        raise OverrideError(
            f"{source} takes priority over {scope.data_dir} (Flatpak apps do "
            "this). Use 'GNOME Shell only' or 'Only for me' instead.")

    target = _target(scope, desktop_id)
    in_place = os.path.exists(target)
    kf = load(target if in_place else source)

    if in_place:
        if not _is_true(kf, CREATED) and get(kf, ORIGINAL) is None:
            kf.set_string(GROUP, ORIGINAL, get(kf, "Icon") or "")
            for key in _keys(kf):
                if key.startswith("Icon["):
                    kf.set_value(GROUP, f"X-IconOverride-{key[5:-1]}",
                                 kf.get_value(GROUP, key))
        mode = os.stat(target).st_mode & 0o777
    else:
        for key in _keys(kf):
            if key.startswith("X-IconOverride-"):
                kf.remove_key(GROUP, key)
        kf.set_string(GROUP, CREATED, "true")
        mode = 0o644
    if scope.system:
        mode = 0o644

    # The hash in the name makes GNOME Shell notice that the icon changed.
    digest = hashlib.sha256(icon_bytes).hexdigest()[:10]
    icon_dir = os.path.join(scope.data_dir, ICON_SUBDIR)
    icon_path = os.path.join(icon_dir,
                             f"{desktop_id[:-len('.desktop')]}-{digest}.{ext}")
    _makedirs(icon_dir)
    _makedirs(os.path.dirname(target))
    old_icons = _icon_files(scope, desktop_id)
    _atomic_write(icon_path, icon_bytes, 0o644)

    for key in _keys(kf):
        if key.startswith("Icon["):  # localized icons would win over ours
            kf.remove_key(GROUP, key)
    kf.set_string(GROUP, "Icon", icon_path)
    _atomic_write(target, kf.to_data()[0].encode(), mode)

    for old in old_icons:
        if old != icon_path:
            os.unlink(old)
    return target


def is_overridden(scope, desktop_id):
    path = desktop_files(scope.data_dir).get(desktop_id)
    if not path:
        return False
    try:
        kf = load(path)
    except OverrideError:
        return False
    return _is_true(kf, CREATED) or get(kf, ORIGINAL) is not None


def restore(scope, desktop_id):
    _check_id(desktop_id)
    if not is_overridden(scope, desktop_id):
        raise OverrideError("There is no override to restore here")
    target = _target(scope, desktop_id)
    kf = load(target)
    if _is_true(kf, CREATED):
        os.unlink(target)
    else:
        original = get(kf, ORIGINAL)
        if original:
            kf.set_string(GROUP, "Icon", original)
        elif get(kf, "Icon") is not None:
            kf.remove_key(GROUP, "Icon")
        kf.remove_key(GROUP, ORIGINAL)
        for key in _keys(kf):
            if key.startswith("X-IconOverride-"):
                locale = key[len("X-IconOverride-"):]
                kf.set_value(GROUP, f"Icon[{locale}]", kf.get_value(GROUP, key))
                kf.remove_key(GROUP, key)
        _atomic_write(target, kf.to_data()[0].encode(),
                      os.stat(target).st_mode & 0o777)
    for old in _icon_files(scope, desktop_id):
        os.unlink(old)


# ---- icon themes -----------------------------------------------------------

def list_themes(base_dirs=None):
    """Return [(name, path)] for installed icon themes (cursor themes skipped)."""
    if base_dirs is None:
        base_dirs = [os.path.join(GLib.get_user_data_dir(), "icons"),
                     os.path.expanduser("~/.icons"),
                     *[os.path.join(d, "icons") for d in GLib.get_system_data_dirs()]]
    themes = {}
    for base in _unique(base_dirs):
        for index in sorted(glob.glob(os.path.join(glob.escape(base), "*", "index.theme"))):
            path = os.path.dirname(index)
            kf = GLib.KeyFile()
            try:
                kf.load_from_file(index, GLib.KeyFileFlags.NONE)
                kf.get_value("Icon Theme", "Directories")
                name = kf.get_string("Icon Theme", "Name")
            except GLib.Error:
                continue
            themes.setdefault(os.path.basename(path), (name, path))
    return sorted(themes.values(), key=lambda t: t[0].casefold())


def _rank(path, root):
    parts = os.path.relpath(path, root).split(os.sep)[:-1]
    sizes = [int(m.group(1)) for p in parts
             if (m := re.match(r"^(\d+)(x\d+)?(@\d+x?)?$", p))]
    return ("apps" in parts,
            "symbolic" not in parts,
            path.lower().endswith(".svg"),
            max(sizes, default=0))


def scan_icons(root):
    """Return {icon name: best file} for every SVG/PNG below root."""
    best, seen = {}, set()
    for folder, dirs, files in os.walk(root, followlinks=True):
        real = os.path.realpath(folder)
        if real in seen:  # themes are full of symlinked directories
            dirs[:] = []
            continue
        seen.add(real)
        dirs.sort()
        for filename in sorted(files):
            name, dot, ext = filename.rpartition(".")
            path = os.path.join(folder, filename)
            if not dot or ext.lower() not in ICON_EXTS or not os.path.isfile(path):
                continue
            rank = _rank(path, root)
            if name not in best or rank > best[name][0]:
                best[name] = (rank, path)
    return {name: path for name, (_, path) in best.items()}


def search_icons(icons, query):
    """Names matching every word; exact and prefix matches first."""
    q = query.casefold().strip()
    words = q.split()
    hits = [n for n in icons if all(w in n.casefold() for w in words)]
    return sorted(hits, key=lambda n: (n.casefold() != q,
                                       not n.casefold().startswith(q),
                                       n.casefold()))


# ---- GNOME Shell overrides (dock, Alt+Tab, overview, top bar) ----------------
# The Shell extension reads a JSON list {desktop id: icon file}. It does not
# touch .desktop files, so it also works for apps whose files cannot be changed.

EXT_UUID = "icon-override@iconoverride.github.io"
SHELL_FILE = "shell-overrides.json"
MODES = ("both", "launcher", "shell")


def _shell_path(scope):
    return os.path.join(scope.config_dir, SHELL_FILE)


def _shell_icon_dir(scope):
    return os.path.join(scope.data_dir, ICON_SUBDIR, "shell")


def _read_shell(scope):
    path = _shell_path(scope)
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        raise OverrideError(f"Cannot read {path}: {e}") from e
    if not isinstance(data, dict):
        raise OverrideError(f"{path} is not a valid override list")
    return {k: v for k, v in data.items()
            if isinstance(k, str) and isinstance(v, str)}


def _write_shell(scope, data):
    _makedirs(scope.config_dir)
    text = json.dumps(data, indent=2, sort_keys=True) + "\n"
    _atomic_write(_shell_path(scope), text.encode(), 0o644)


def _remove_shell_icon(scope, path):
    """Delete an icon copy, but only one that lives in our own folder."""
    folder = os.path.realpath(_shell_icon_dir(scope))
    if os.path.dirname(os.path.realpath(path)) == folder and not os.path.islink(path):
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass


def apply_shell(scope, desktop_id, icon_bytes, ext):
    _check_id(desktop_id)
    ext = _check_icon(icon_bytes, ext)
    config = _read_shell(scope)
    folder = _shell_icon_dir(scope)
    digest = hashlib.sha256(icon_bytes).hexdigest()[:10]
    icon_path = os.path.join(folder, f"{desktop_id[:-len('.desktop')]}-{digest}.{ext}")
    old = config.get(desktop_id)
    _makedirs(folder)
    _atomic_write(icon_path, icon_bytes, 0o644)
    config[desktop_id] = icon_path
    _write_shell(scope, config)
    if old and old != icon_path:
        _remove_shell_icon(scope, old)
    return icon_path


def is_shell_overridden(scope, desktop_id):
    try:
        return desktop_id in _read_shell(scope)
    except OverrideError:
        return False


def restore_shell(scope, desktop_id):
    _check_id(desktop_id)
    config = _read_shell(scope)
    if desktop_id not in config:
        raise OverrideError("There is no Shell override to restore here")
    path = config.pop(desktop_id)
    _write_shell(scope, config)
    _remove_shell_icon(scope, path)


def shell_icon(desktop_id, scopes):
    """The Shell icon in effect: the first scope (user before system) that has one."""
    for scope in scopes:
        try:
            path = _read_shell(scope).get(desktop_id)
        except OverrideError:
            continue
        if path and os.path.exists(path):
            return path
    return None


def apply_with_mode(scope, desktop_id, icon_bytes, ext, mode):
    """mode: 'both', 'launcher' (.desktop file) or 'shell'. The other part is removed."""
    if mode not in MODES:
        raise OverrideError(f"Unknown mode: {mode!r}")
    if mode != "shell":
        apply(scope, desktop_id, icon_bytes, ext)
    elif is_overridden(scope, desktop_id):
        restore(scope, desktop_id)
    if mode != "launcher":
        apply_shell(scope, desktop_id, icon_bytes, ext)
    elif is_shell_overridden(scope, desktop_id):
        restore_shell(scope, desktop_id)


def is_any_overridden(scope, desktop_id):
    return is_overridden(scope, desktop_id) or is_shell_overridden(scope, desktop_id)


def restore_all(scope, desktop_id):
    _check_id(desktop_id)
    if not is_any_overridden(scope, desktop_id):
        raise OverrideError("There is no override to restore here")
    if is_overridden(scope, desktop_id):
        restore(scope, desktop_id)
    if is_shell_overridden(scope, desktop_id):
        restore_shell(scope, desktop_id)


def extension_state():
    """'missing' (not installed or not GNOME), 'disabled' or 'enabled'."""
    if not any(os.path.isdir(os.path.join(d, "gnome-shell", "extensions", EXT_UUID))
               for d in user_data_dirs()):
        return "missing"
    source = Gio.SettingsSchemaSource.get_default()
    if source is None or source.lookup("org.gnome.shell", True) is None:
        return "missing"
    try:
        enabled = Gio.Settings.new("org.gnome.shell").get_strv("enabled-extensions")
    except GLib.Error:
        return "disabled"
    return "enabled" if EXT_UUID in enabled else "disabled"
