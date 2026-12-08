import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import symbolic  # noqa: E402
import core  # noqa: E402

ENTRY = """# keep me
[Desktop Entry]
Type=Application
Name=Foo
Name[id]=Fu
Exec=foo %U
Icon=foo
Icon[id]=foo-id

[Desktop Action new]
Name=New
Exec=foo --new
Icon=action-icon
"""


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


def read(path):
    with open(path) as f:
        return f.read()


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.home, self.flatpak, self.local, self.usr = (
            os.path.join(self.root, n) for n in ("home", "flatpak", "local", "usr"))
        self.user = core.Scope(self.home, [self.home, self.flatpak, self.local, self.usr],
                               config_dir=os.path.join(self.root, "cfg-user"))
        self.system = core.Scope(self.local, [self.flatpak, self.local, self.usr], True,
                                 config_dir=os.path.join(self.root, "cfg-system"))

    def entry(self, base, text=ENTRY, name="foo.desktop"):
        path = os.path.join(base, "applications", name)
        write(path, text)
        return path

    def icons(self, scope):
        folder = os.path.join(scope.data_dir, core.ICON_SUBDIR)
        if not os.path.isdir(folder):
            return []
        return [n for n in os.listdir(folder) if os.path.isfile(os.path.join(folder, n))]


class OverrideTests(Base):
    def test_user_override_of_system_file(self):
        source = self.entry(self.usr)
        target = core.apply(self.user, "foo.desktop", b"<svg/>", "svg")
        self.assertEqual(read(source), ENTRY)
        text = read(target)
        for kept in ("# keep me", "Name[id]=Fu", "Exec=foo %U", "Icon=action-icon"):
            self.assertIn(kept, text)
        self.assertNotIn("Icon[id]", text)
        app, = core.list_apps(self.user.source_dirs)
        self.assertEqual(app.original_icon, "foo")
        self.assertTrue(app.icon.endswith(".svg"))
        core.restore(self.user, "foo.desktop")
        self.assertFalse(os.path.exists(target))
        self.assertEqual(self.icons(self.user), [])

    def test_own_user_file_is_edited_and_restored(self):
        path = self.entry(self.home)
        os.chmod(path, 0o755)
        core.apply(self.user, "foo.desktop", b"one", "png")
        core.apply(self.user, "foo.desktop", b"two", "png")
        self.assertEqual(len(self.icons(self.user)), 1)
        self.assertEqual(core.list_apps(self.user.source_dirs)[0].original_icon, "foo")
        core.restore(self.user, "foo.desktop")
        text = read(path)
        self.assertIn("Icon=foo\n", text)
        self.assertIn("Icon[id]=foo-id", text)
        self.assertNotIn("X-IconOverride", text)
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o755)

    def test_file_without_icon_restores_without_icon(self):
        path = self.entry(self.home, "[Desktop Entry]\nType=Application\nName=A\n")
        core.apply(self.user, "foo.desktop", b"x", "png")
        core.restore(self.user, "foo.desktop")
        self.assertNotIn("Icon", read(path))

    def test_system_override(self):
        source = self.entry(self.usr)
        target = core.apply(self.system, "foo.desktop", b"x", "png")
        self.assertTrue(target.startswith(self.local))
        self.assertEqual(os.stat(target).st_mode & 0o777, 0o644)
        self.assertEqual(read(source), ENTRY)
        # A user override made on top still reports the real default.
        core.apply(self.user, "foo.desktop", b"y", "png")
        self.assertEqual(core.list_apps(self.user.source_dirs)[0].original_icon, "foo")
        core.restore(self.system, "foo.desktop")
        self.assertFalse(os.path.exists(target))

    def test_system_override_refused_when_it_would_be_shadowed(self):
        self.entry(self.flatpak)
        with self.assertRaises(core.OverrideError):
            core.apply(self.system, "foo.desktop", b"x", "png")
        self.assertEqual(self.icons(self.system), [])

    def test_subdirectory_id(self):
        self.entry(self.usr, name="kde/foo.desktop")
        target = core.apply(self.user, "kde-foo.desktop", b"x", "png")
        self.assertEqual(os.path.basename(target), "kde-foo.desktop")

    def test_cleanup_leaves_similarly_named_apps_alone(self):
        self.entry(self.usr)
        self.entry(self.usr, name="foo-bar.desktop")
        core.apply(self.user, "foo-bar.desktop", b"x", "png")
        core.apply(self.user, "foo.desktop", b"y", "png")
        core.restore(self.user, "foo.desktop")
        self.assertEqual(len(self.icons(self.user)), 1)

    def test_bad_input_rejected(self):
        self.entry(self.usr)
        for args in (("../foo.desktop", b"x", "png"), (".x.desktop", b"x", "png"),
                     ("foo.desktop", b"x", "sh"), ("foo.desktop", b"", "png"),
                     ("foo.desktop", b"x" * (core.MAX_ICON_BYTES + 1), "png"),
                     ("missing.desktop", b"x", "png")):
            with self.assertRaises(core.OverrideError):
                core.apply(self.user, *args)
        with self.assertRaises(core.OverrideError):
            core.restore(self.user, "foo.desktop")


class ThemeTests(Base):
    def test_scan_prefers_apps_svg_and_survives_symlink_loops(self):
        theme = os.path.join(self.root, "icons", "T")
        write(os.path.join(theme, "index.theme"),
              "[Icon Theme]\nName=Tee\nDirectories=48x48/apps\n")
        for rel in ("48x48/apps/foo.png", "256x256/apps/foo.png",
                    "scalable/apps/foo.svg", "256x256/apps/bar.png",
                    "48x48/apps/bar.png", "scalable/mimetypes/bar.svg",
                    "48x48/apps/org.x.App.png"):
            write(os.path.join(theme, rel), "x")
        os.symlink(theme, os.path.join(theme, "loop"))
        icons = core.scan_icons(theme)
        self.assertTrue(icons["foo"].endswith("scalable/apps/foo.svg"))
        self.assertTrue(icons["bar"].endswith("256x256/apps/bar.png"))
        self.assertIn("org.x.App", icons)
        self.assertEqual(core.search_icons(icons, "org app"), ["org.x.App"])
        self.assertEqual(core.list_themes([os.path.join(self.root, "icons")]),
                         [("Tee", theme)])


class ShellTests(Base):
    def shell_dir(self, scope):
        folder = os.path.join(scope.data_dir, core.ICON_SUBDIR, "shell")
        return os.listdir(folder) if os.path.isdir(folder) else []

    def test_shell_override_roundtrip(self):
        path = core.apply_shell(self.user, "foo.desktop", b"one", "png")
        self.assertEqual(core._read_shell(self.user), {"foo.desktop": path})
        self.assertTrue(core.is_shell_overridden(self.user, "foo.desktop"))
        self.assertEqual(core.shell_icon("foo.desktop", [self.user, self.system]), path)
        core.apply_shell(self.user, "foo.desktop", b"two", "png")
        self.assertEqual(len(self.shell_dir(self.user)), 1)
        core.restore_shell(self.user, "foo.desktop")
        self.assertEqual(core._read_shell(self.user), {})
        self.assertEqual(self.shell_dir(self.user), [])
        with self.assertRaises(core.OverrideError):
            core.restore_shell(self.user, "foo.desktop")

    def test_shell_only_works_where_launcher_override_cannot(self):
        self.entry(self.flatpak)
        with self.assertRaises(core.OverrideError):
            core.apply_with_mode(self.system, "foo.desktop", b"x", "png", "both")
        core.apply_with_mode(self.system, "foo.desktop", b"x", "png", "shell")
        self.assertTrue(core.is_shell_overridden(self.system, "foo.desktop"))
        self.assertFalse(core.is_overridden(self.system, "foo.desktop"))

    def test_modes_remove_the_other_part(self):
        self.entry(self.usr)
        core.apply_with_mode(self.user, "foo.desktop", b"x", "png", "both")
        self.assertTrue(core.is_overridden(self.user, "foo.desktop"))
        self.assertTrue(core.is_shell_overridden(self.user, "foo.desktop"))
        core.apply_with_mode(self.user, "foo.desktop", b"x", "png", "launcher")
        self.assertFalse(core.is_shell_overridden(self.user, "foo.desktop"))
        core.apply_with_mode(self.user, "foo.desktop", b"x", "png", "shell")
        self.assertFalse(core.is_overridden(self.user, "foo.desktop"))
        self.assertEqual(self.icons(self.user), [])
        core.restore_all(self.user, "foo.desktop")
        self.assertEqual(self.shell_dir(self.user), [])
        with self.assertRaises(core.OverrideError):
            core.restore_all(self.user, "foo.desktop")
        with self.assertRaises(core.OverrideError):
            core.apply_with_mode(self.user, "foo.desktop", b"x", "png", "bogus")

    def test_restore_never_deletes_outside_the_icon_folder(self):
        victim = os.path.join(self.root, "precious.png")
        write(victim, "keep")
        core._write_shell(self.user, {"foo.desktop": victim})
        core.restore_shell(self.user, "foo.desktop")
        self.assertTrue(os.path.exists(victim))

    def test_broken_list_is_reported_not_overwritten(self):
        write(os.path.join(self.user.config_dir, core.SHELL_FILE), "{nope")
        with self.assertRaises(core.OverrideError):
            core.apply_shell(self.user, "foo.desktop", b"x", "png")
        self.assertFalse(core.is_shell_overridden(self.user, "foo.desktop"))


class FakeSettings:
    def __init__(self, theme):
        self.theme = theme

    def get_theme(self):
        return self.theme

    def set_theme(self, name):
        self.theme = name


class SymbolicTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.icons = os.path.join(tmp.name, "icons")
        self.settings = FakeSettings("Base")
        self.make("Base", "Name=Base", "scalable/actions",
                  ["go-next-symbolic.svg", "base-only-symbolic.svg", "go-next.svg"])
        self.make("Fancy", "Name=Fancy Theme\nInherits=Base", "symbolic/actions",
                  ["window-close-symbolic.svg", "go-next-symbolic.svg", "edit.svg",
                   "pic.symbolic.png"])
        self.fancy = os.path.join(self.icons, "Fancy")

    def make(self, folder, head, rel, files, size="16"):
        base = os.path.join(self.icons, folder)
        write(os.path.join(base, "index.theme"),
              f"[Icon Theme]\n{head}\nDirectories={rel}\n\n[{rel}]\nSize={size}\n"
              "Type=Scalable\nContext=Actions\n")
        for f in files:
            write(os.path.join(base, rel, f), f"{folder}:{f}")

    def apply(self, path=None, **kw):
        return symbolic.apply(path or self.fancy, self.settings, self.icons, [self.icons], **kw)

    def ours(self, *parts):
        return os.path.join(self.icons, symbolic.THEME, *parts)

    def test_only_symbolic_icons_are_copied_and_theme_inherits_the_users_theme(self):
        self.assertEqual(self.apply(), 5)  # 3 from Fancy, 2 from its parent Base
        self.assertEqual(self.settings.theme, symbolic.THEME)
        self.assertEqual(read(self.ours("symbolic/actions/go-next-symbolic.svg")),
                         "Fancy:go-next-symbolic.svg")
        self.assertFalse(os.path.exists(self.ours("symbolic/actions/edit.svg")))
        self.assertTrue(os.path.exists(self.ours("scalable/actions/base-only-symbolic.svg")))
        self.assertFalse(os.path.exists(self.ours("scalable/actions/go-next.svg")))
        index = read(self.ours("index.theme"))
        self.assertIn("Inherits=Base\n", index)
        self.assertEqual(symbolic.source(self.icons), "Fancy Theme")
        kf = symbolic.GLib.KeyFile()
        kf.load_from_file(self.ours("index.theme"), symbolic.GLib.KeyFileFlags.NONE)
        self.assertEqual(kf.get_string("Icon Theme", "Directories"),
                         "symbolic/actions,scalable/actions")
        self.assertEqual(os.stat(self.ours()).st_mode & 0o777, 0o755)

    def test_choosing_another_theme_replaces_the_first_and_keeps_the_base(self):
        self.apply()
        self.make("Other", "Name=Other", "scalable/actions", ["open-menu-symbolic.svg"])
        self.apply(os.path.join(self.icons, "Other"))
        self.assertEqual(os.listdir(self.ours("scalable/actions")), ["open-menu-symbolic.svg"])
        self.assertFalse(os.path.exists(self.ours("symbolic")))
        self.assertIn("Inherits=Base\n", read(self.ours("index.theme")))
        self.assertEqual(symbolic.source(self.icons), "Other")
        self.assertEqual([n for n in os.listdir(self.icons) if n.startswith(".")], [])

    def test_reset_gives_the_users_theme_back(self):
        self.apply()
        symbolic.reset(self.settings, self.icons)
        self.assertEqual(self.settings.theme, "Base")
        self.assertFalse(os.path.exists(self.ours()))
        self.assertTrue(symbolic.is_active(self.settings, self.icons))

    def test_theme_changed_by_user_becomes_the_new_base(self):
        self.apply()
        self.settings.theme = "Yaru"
        self.assertFalse(symbolic.is_active(self.settings, self.icons))
        self.apply()
        self.assertIn("Inherits=Yaru\n", read(self.ours("index.theme")))
        self.assertTrue(symbolic.is_active(self.settings, self.icons))
        self.settings.theme = "Yaru"
        symbolic.reset(self.settings, self.icons)
        self.assertEqual(self.settings.theme, "Yaru")

    def test_version_0_3_theme_is_migrated(self):
        write(os.path.join(self.icons, symbolic.LEGACY, "index.theme"),
              "[Icon Theme]\nX-IconOverride-Base=Papirus\n")
        self.settings.theme = symbolic.LEGACY
        self.apply()
        self.assertIn("Inherits=Papirus\n", read(self.ours("index.theme")))
        self.assertFalse(os.path.exists(os.path.join(self.icons, symbolic.LEGACY)))

    def test_theme_without_symbolic_icons_changes_nothing(self):
        self.make("Plain", "Name=Plain", "scalable/apps", ["a.svg"])
        with self.assertRaises(symbolic.SymbolicError):
            self.apply(os.path.join(self.icons, "Plain"))
        with self.assertRaises(symbolic.SymbolicError):
            self.apply(os.path.join(self.icons, "missing"))
        self.assertEqual(self.settings.theme, "Base")
        self.assertFalse(os.path.exists(self.ours()))
        self.assertEqual([n for n in os.listdir(self.icons) if n.startswith(".")], [])

    def test_hostile_directory_names_and_values_are_ignored(self):
        base = os.path.join(self.icons, "Evil")
        write(os.path.join(base, "index.theme"),
              "[Icon Theme]\nName=Evil\nDirectories=../Fancy/symbolic/actions,ok\n\n"
              "[../Fancy/symbolic/actions]\nSize=16\n\n[ok]\nSize=16\nContext=A\\nB=c\n")
        write(os.path.join(base, "ok", "x-symbolic.svg"), "x")
        self.apply(base)
        self.assertEqual(sorted(os.listdir(self.ours())), ["index.theme", "ok"])
        self.assertNotIn("Fancy", read(self.ours("index.theme")))
        self.assertNotIn("Context", read(self.ours("index.theme")))

    def make_files_theme(self):
        base = os.path.join(self.icons, "Files")
        write(os.path.join(base, "index.theme"),
              "[Icon Theme]\nName=Files\nDirectories=symbolic/actions,symbolic/mimetypes\n\n"
              "[symbolic/actions]\nSize=16\nContext=Actions\n\n"
              "[symbolic/mimetypes]\nSize=16\nContext=MimeTypes\n")
        kept = ["folder-new-symbolic.svg", "application-exit-symbolic.svg",
                "open-menu-symbolic.svg", "go-next-symbolic.svg"]
        dropped = ["folder-symbolic.svg", "folder-documents-symbolic.svg",
                   "inode-directory-symbolic.svg", "text-x-generic-symbolic.svg",
                   "emblem-symbolic-link-symbolic.svg", "application-x-executable-symbolic.svg"]
        for name in kept + dropped:
            write(os.path.join(base, "symbolic/actions", name), name)
        write(os.path.join(base, "symbolic/mimetypes", "anything-symbolic.svg"), "m")
        return base, kept, dropped

    def test_file_and_folder_icons_are_left_alone_by_default(self):
        base, kept, dropped = self.make_files_theme()
        self.apply(base)
        self.assertEqual(sorted(os.listdir(self.ours("symbolic/actions"))), sorted(kept))
        self.assertFalse(os.path.exists(self.ours("symbolic/mimetypes")))
        self.assertTrue(symbolic.keeps_file_icons(self.icons))

    def test_file_icons_can_be_included(self):
        base, kept, dropped = self.make_files_theme()
        self.apply(base, keep_file_icons=False)
        self.assertEqual(len(os.listdir(self.ours("symbolic/actions"))), len(kept + dropped))
        self.assertTrue(os.path.exists(self.ours("symbolic/mimetypes/anything-symbolic.svg")))
        self.assertFalse(symbolic.keeps_file_icons(self.icons))

    def test_preview_finds_icons(self):
        found = symbolic.preview(self.fancy, ["window-close-symbolic", "nope-symbolic"],
                                 [self.icons])
        self.assertEqual(list(found), ["window-close-symbolic"])


if __name__ == "__main__":
    unittest.main()
