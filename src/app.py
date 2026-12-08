"""Icon Override: GTK 4 + libadwaita interface."""
import os
import subprocess
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, GObject, Gtk, Pango  # noqa: E402

import core  # noqa: E402
import symbolic  # noqa: E402

APP_ID = "io.github.iconoverride"
VERSION = "0.4.1"
HELPER = os.path.join(os.path.dirname(os.path.realpath(__file__)), "helper.py")
SCOPES = ["Only for me", "All users (asks for a password)"]
MODES = [("both", "Launcher and GNOME Shell"),
         ("launcher", "Launcher file only"),
         ("shell", "GNOME Shell only")]


def helper_is_safe():
    """Never run a file as root that an unprivileged user could modify."""
    folder = os.path.dirname(HELPER)
    try:
        return all(os.stat(p).st_uid == 0 and not os.stat(p).st_mode & 0o022
                   for p in (folder, HELPER, os.path.join(folder, "core.py")))
    except OSError:
        return False


def set_icon(image, icon):
    if icon and os.path.isabs(icon):
        image.set_from_file(icon)
    else:
        image.set_from_icon_name(icon or "application-x-executable")


def icon_row(title):
    row = Adw.ActionRow(title=title)
    image = Gtk.Image(pixel_size=48, valign=Gtk.Align.CENTER)
    row.add_suffix(image)
    return row, image


class IconItem(GObject.Object):
    def __init__(self, name, path):
        super().__init__()
        self.name, self.path = name, path


class Window(Adw.ApplicationWindow):
    def __init__(self, application):
        super().__init__(application=application, title="Icon Override",
                         default_width=980, default_height=680)
        self.set_size_request(360, 400)
        self.app_info = None    # selected core.App
        self.new_icon = None    # selected icon file
        self.icons = {}
        self.themes = []
        self.scan_id = 0
        self.busy = False
        self.show_hidden = False

        action = Gio.SimpleAction.new_stateful("show-hidden", None,
                                               GLib.Variant.new_boolean(False))
        action.connect("change-state", self.on_show_hidden)
        self.add_action(action)
        symbolic_action = Gio.SimpleAction.new("symbolic-icons", None)
        symbolic_action.connect("activate", self.on_symbolic_icons)
        self.add_action(symbolic_action)

        self.toasts = Adw.ToastOverlay()
        self.split = Adw.NavigationSplitView()
        self.split.set_sidebar(self._build_sidebar())
        self.split.set_content(self._build_content())
        self.toasts.set_child(self.split)
        self.set_content(self.toasts)

        # Narrow windows show one pane at a time, like a phone.
        breakpoint_ = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 640sp"))
        breakpoint_.add_setter(self.split, "collapsed", True)
        self.add_breakpoint(breakpoint_)

        self.reload_apps()
        self.load_themes()
        self.refresh_extension(first=True)
        self.update_actions()

    # ---- layout ------------------------------------------------------------

    def _build_sidebar(self):
        menu = Gio.Menu()
        view = Gio.Menu()
        view.append("Show Hidden Entries", "win.show-hidden")
        view.append("Symbolic Icons…", "win.symbolic-icons")
        menu.append_section(None, view)
        about = Gio.Menu()
        about.append("About Icon Override", "app.about")
        menu.append_section(None, about)
        header = Adw.HeaderBar()
        header.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu,
                                       primary=True, tooltip_text="Main Menu"))

        self.app_search = Gtk.SearchEntry(placeholder_text="Search apps",
                                          margin_start=12, margin_end=12,
                                          margin_top=6, margin_bottom=6)
        self.app_search.connect("search-changed",
                                lambda *_: self.app_list.invalidate_filter())
        self.app_list = Gtk.ListBox()
        self.app_list.add_css_class("navigation-sidebar")
        self.app_list.set_filter_func(self._filter_app)
        self.app_list.set_placeholder(Adw.StatusPage(
            icon_name="system-search-symbolic", title="No Apps Found"))
        self.app_list.connect("row-selected", self.on_app_selected)
        self.app_list.connect("row-activated",
                              lambda *_: self.split.set_show_content(True))

        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(header)
        toolbar.add_top_bar(self.app_search)
        toolbar.set_content(Gtk.ScrolledWindow(child=self.app_list, vexpand=True))
        return Adw.NavigationPage(title="Apps", child=toolbar)

    def _build_content(self):
        self.spinner = Gtk.Spinner()
        header = Adw.HeaderBar()
        header.pack_end(self.spinner)

        self.banner = Adw.Banner(
            title="The Icon Override extension is installed but turned off",
            button_label="Turn On")
        self.banner.connect("button-clicked", self.on_enable_extension)

        self.stack = Gtk.Stack()
        self.stack.add_named(Adw.StatusPage(
            icon_name="preferences-desktop-theme-symbolic", title="Select an App",
            description="Choose an app in the sidebar to change its icon."), "empty")
        self.stack.add_named(Gtk.ScrolledWindow(child=self._build_details()), "details")

        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(header)
        toolbar.add_top_bar(self.banner)
        toolbar.set_content(self.stack)
        return Adw.NavigationPage(title="Icon", child=toolbar)

    def _build_details(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24,
                      margin_top=24, margin_bottom=24, margin_start=12, margin_end=12)

        # Current state of the selected app.
        self.app_group = Adw.PreferencesGroup(title="App")
        self.default_row, self.default_image = icon_row("Default icon")
        self.current_row, self.current_image = icon_row("Current icon")
        self.file_row = Adw.ActionRow(title="Launcher file", subtitle_selectable=True,
                                      subtitle_lines=2)
        for row in (self.default_row, self.current_row, self.file_row):
            self.app_group.add(row)
        box.append(self.app_group)

        # Picking the new icon.
        picker = Adw.PreferencesGroup(title="New Icon")
        self.theme_row = Adw.ComboRow(title="Icon theme")
        self.theme_handler = self.theme_row.connect("notify::selected",
                                                    self.on_theme_selected)
        open_button = Gtk.Button(icon_name="folder-open-symbolic", valign=Gtk.Align.CENTER,
                                 tooltip_text="Open Folder…")
        open_button.add_css_class("flat")
        open_button.connect("clicked", self.on_open_folder)
        self.theme_row.add_suffix(open_button)
        picker.add(self.theme_row)
        self.new_row, self.new_image = icon_row("Selected icon")
        self.new_row.set_subtitle("Nothing selected")
        picker.add(self.new_row)
        box.append(picker)

        self.icon_search = Gtk.SearchEntry(placeholder_text="Search icons")
        self.icon_search.connect("search-changed", lambda *_: self.filter_icons())
        self.store = Gio.ListStore(item_type=IconItem)
        self.selection = Gtk.SingleSelection(model=self.store, autoselect=False,
                                             can_unselect=True)
        self.selection.connect("notify::selected-item", self.on_icon_selected)
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._setup_cell)
        factory.connect("bind", self._bind_cell)
        grid = Gtk.GridView(model=self.selection, factory=factory,
                            max_columns=12, min_columns=2)
        frame = Gtk.Frame(child=Gtk.ScrolledWindow(
            child=grid, min_content_height=260,
            hscrollbar_policy=Gtk.PolicyType.NEVER))
        self.count_label = Gtk.Label(xalign=0)
        self.count_label.add_css_class("dim-label")
        self.count_label.add_css_class("caption")
        grid_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        for widget in (self.icon_search, frame, self.count_label):
            grid_box.append(widget)
        box.append(grid_box)

        # Where and how to apply it.
        options = Adw.PreferencesGroup(title="Options")
        self.scope_row = Adw.ComboRow(title="Apply to",
                                      model=Gtk.StringList.new(SCOPES))
        if not helper_is_safe():
            self.scope_row.set_model(Gtk.StringList.new(SCOPES[:1]))
            self.scope_row.set_subtitle("Install the package to change icons for all users")
        self.scope_row.connect("notify::selected", lambda *_: self.update_actions())
        self.mode_row = Adw.ComboRow(
            title="Change",
            subtitle="The Shell part also covers Alt+Tab, the overview and Flatpak apps",
            model=Gtk.StringList.new([label for _, label in MODES]))
        options.add(self.scope_row)
        options.add(self.mode_row)
        box.append(options)

        buttons = Gtk.Box(spacing=12, halign=Gtk.Align.CENTER)
        self.restore_button = Gtk.Button(label="Restore Default")
        self.restore_button.add_css_class("pill")
        self.restore_button.connect("clicked", lambda *_: self.run_action(False))
        self.apply_button = Gtk.Button(label="Apply")
        self.apply_button.add_css_class("pill")
        self.apply_button.add_css_class("suggested-action")
        self.apply_button.connect("clicked", lambda *_: self.run_action(True))
        buttons.append(self.restore_button)
        buttons.append(self.apply_button)
        box.append(buttons)

        return Adw.Clamp(maximum_size=720, child=box)

    def _setup_cell(self, _factory, item):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4,
                      margin_top=6, margin_bottom=6, margin_start=6, margin_end=6)
        box.append(Gtk.Image(pixel_size=48))
        box.append(Gtk.Label(ellipsize=Pango.EllipsizeMode.MIDDLE,
                             width_chars=12, max_width_chars=12))
        item.set_child(box)

    def _bind_cell(self, _factory, item):
        icon = item.get_item()
        image = item.get_child().get_first_child()
        image.set_from_file(icon.path)
        image.get_next_sibling().set_label(icon.name)
        item.get_child().set_tooltip_text(icon.path)

    # ---- apps --------------------------------------------------------------

    def reload_apps(self, select=None):
        select = select or (self.app_info and self.app_info.desktop_id)
        while (row := self.app_list.get_row_at_index(0)) is not None:
            self.app_list.remove(row)
        for app in core.list_apps():
            content = Gtk.Box(spacing=12, margin_top=6, margin_bottom=6)
            image = Gtk.Image(pixel_size=32)
            set_icon(image, app.icon)
            content.append(image)
            content.append(Gtk.Label(label=app.name, xalign=0, hexpand=True,
                                     ellipsize=Pango.EllipsizeMode.END))
            row = Gtk.ListBoxRow(child=content, tooltip_text=app.desktop_id)
            row.app = app
            self.app_list.append(row)
            if app.desktop_id == select:
                self.app_list.select_row(row)

    def on_show_hidden(self, action, value):
        action.set_state(value)
        self.show_hidden = value.get_boolean()
        self.app_list.invalidate_filter()

    def _filter_app(self, row):
        if row.app.hidden and not self.show_hidden:
            return False
        query = self.app_search.get_text().casefold()
        return query in f"{row.app.name} {row.app.desktop_id}".casefold()

    def on_app_selected(self, _list, row):
        if row is None:
            return
        previous = self.app_info and self.app_info.desktop_id
        app = self.app_info = row.app
        self.app_group.set_title(GLib.markup_escape_text(app.name))
        self.file_row.set_subtitle(GLib.markup_escape_text(app.path))
        set_icon(self.default_image, app.original_icon)
        set_icon(self.current_image, core.shell_icon(
            app.desktop_id, [core.user_scope(), core.system_scope()]) or app.icon)
        self.stack.set_visible_child_name("details")
        if previous != app.desktop_id:
            self.selection.set_selected(Gtk.INVALID_LIST_POSITION)
            self.new_icon = None
            self.new_image.clear()
            self.new_row.set_subtitle("Nothing selected")
            # Start the search from the app's own icon name.
            name = app.original_icon
            self.icon_search.set_text("" if os.path.isabs(name) else name)
        self.update_actions()

    # ---- themes and icons ----------------------------------------------------

    def load_themes(self):
        self.themes = core.list_themes()
        self._set_theme_model()
        self.on_theme_selected()

    def _set_theme_model(self, selected=0):
        with self.theme_row.handler_block(self.theme_handler):
            self.theme_row.set_model(
                Gtk.StringList.new([name for name, _ in self.themes]))
            if self.themes:
                self.theme_row.set_selected(selected)

    def on_theme_selected(self, *_):
        index = self.theme_row.get_selected()
        if index < len(self.themes):
            self.scan(self.themes[index][1])

    def on_open_folder(self, _button):
        dialog = Gtk.FileDialog(title="Open Icon Theme or Folder")
        dialog.select_folder(self, None, self.on_folder_chosen)

    def on_folder_chosen(self, dialog, result):
        try:
            path = dialog.select_folder_finish(result).get_path()
        except GLib.Error:
            return  # cancelled
        if not path:
            self.show_error("That folder is not on a local disk.")
            return
        self.themes.append((os.path.basename(path) or path, path))
        self._set_theme_model(len(self.themes) - 1)
        self.scan(path)

    def scan(self, path):
        self.scan_id += 1
        scan_id = self.scan_id
        self.icons = {}
        self.filter_icons()
        self.count_label.set_label("Scanning…")

        def done(icons):
            if scan_id == self.scan_id:  # ignore results of an older scan
                self.icons = icons
                self.filter_icons()
            return GLib.SOURCE_REMOVE

        threading.Thread(target=lambda: GLib.idle_add(done, core.scan_icons(path)),
                         daemon=True).start()

    def filter_icons(self):
        names = core.search_icons(self.icons, self.icon_search.get_text())
        self.store.splice(0, self.store.get_n_items(),
                          [IconItem(n, self.icons[n]) for n in names])
        self.count_label.set_label(
            f"{len(names)} of {len(self.icons)} icons"
            + ("" if names or not self.icons else ". Try a shorter search."))

    def on_icon_selected(self, *_):
        item = self.selection.get_selected_item()
        if item is None:
            return  # keep the previous choice while the search changes
        self.new_icon = item.path
        self.new_image.set_from_file(item.path)
        self.new_row.set_subtitle(GLib.markup_escape_text(item.name))
        self.update_actions()

    # ---- GNOME Shell extension ---------------------------------------------------

    def refresh_extension(self, first=False):
        state = core.extension_state()
        self.banner.set_revealed(state == "disabled")
        self.mode_row.set_sensitive(state != "missing")
        if state == "missing":
            self.mode_row.set_selected(1)  # launcher only
            self.mode_row.set_subtitle(
                "The GNOME Shell extension is not installed, so only the launcher file changes")

    def on_enable_extension(self, _banner):
        def work():
            try:
                done = subprocess.run(["gnome-extensions", "enable", core.EXT_UUID],
                                      capture_output=True, text=True)
                error = None if done.returncode == 0 else done.stderr.strip()
            except OSError as e:
                error = str(e)
            GLib.idle_add(finished, error)

        def finished(error):
            if error:
                self.show_error(
                    "GNOME Shell has not loaded the extension yet. Log out and back in, "
                    f"then try again.\n\n{error}")
            else:
                self.toasts.add_toast(Adw.Toast(title="Extension turned on"))
            self.refresh_extension()
            return GLib.SOURCE_REMOVE

        threading.Thread(target=work, daemon=True).start()

    # ---- symbolic icon theme (title bar buttons, menus, toolbars) -----------

    def on_symbolic_icons(self, *_):
        self.sym_themes = [(name, path) for name, path in core.list_themes()
                           if not os.path.basename(path).startswith(symbolic.OWN_PREFIX)]
        self.sym_group = Adw.PreferencesGroup(
            title="Symbolic Icons",
            description="Use the single-colour icons of a theme you like for title bar "
                        "buttons, menus and toolbars. All other icons stay as they are.")
        self.sym_row = Adw.ComboRow(title="Symbolic icons from",
                                    model=Gtk.StringList.new([n for n, _ in self.sym_themes]))
        current = symbolic.source()
        for index, (name, _path) in enumerate(self.sym_themes):
            if name == current:
                self.sym_row.set_selected(index)
        self.sym_row.connect("notify::selected", lambda *_: self.refresh_symbolic())
        self.sym_group.add(self.sym_row)
        self.sym_keep = Adw.SwitchRow(
            title="Keep File and Folder Icons",
            subtitle="Folders, file types and emblems, for example in the Files app, "
                     "stay as they are",
            active=symbolic.keeps_file_icons())
        self.sym_group.add(self.sym_keep)

        preview_row = Adw.ActionRow(title="Preview")
        strip = Gtk.Box(spacing=12, valign=Gtk.Align.CENTER)
        self.sym_previews = []
        for _name in symbolic.PREVIEW:
            image = Gtk.Image(pixel_size=24)
            strip.append(image)
            self.sym_previews.append(image)
        preview_row.add_suffix(strip)
        self.sym_group.add(preview_row)

        self.sym_apply = Gtk.Button(label="Apply")
        self.sym_apply.add_css_class("pill")
        self.sym_apply.add_css_class("suggested-action")
        self.sym_apply.connect("clicked", self.on_apply_symbolic)
        self.sym_reset = Gtk.Button(label="Use Default")
        self.sym_reset.add_css_class("pill")
        self.sym_reset.connect("clicked", self.on_reset_symbolic)
        buttons = Gtk.Box(spacing=12, halign=Gtk.Align.CENTER)
        buttons.append(self.sym_reset)
        buttons.append(self.sym_apply)

        note = Gtk.Label(
            label="Works for apps that use the GNOME icon theme (GTK and libadwaita). Apps "
                  "that draw their own icons, such as Qt, Electron and Firefox, keep theirs. "
                  "Open apps update after a few seconds; restart one that does not.",
            wrap=True, xalign=0)
        note.add_css_class("dim-label")
        note.add_css_class("caption")

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18,
                      margin_top=12, margin_bottom=24, margin_start=12, margin_end=12)
        for widget in (self.sym_group, buttons, note):
            box.append(widget)
        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(Adw.HeaderBar())
        toolbar.set_content(Gtk.ScrolledWindow(child=Adw.Clamp(maximum_size=560, child=box),
                                               vexpand=True))
        dialog = Adw.Dialog(title="Symbolic Icons", content_width=520, content_height=480)
        dialog.set_child(toolbar)
        self.refresh_symbolic()
        dialog.present(self)

    def _selected_symbolic_theme(self):
        index = self.sym_row.get_selected()
        return self.sym_themes[index] if index < len(self.sym_themes) else None

    def refresh_symbolic(self):
        chosen = self._selected_symbolic_theme()
        found = {}
        if chosen:
            try:
                found = symbolic.preview(chosen[1])
            except symbolic.SymbolicError:
                pass
        for name, image in zip(symbolic.PREVIEW, self.sym_previews):
            if name in found:
                image.set_from_gicon(Gio.FileIcon.new(Gio.File.new_for_path(found[name])))
            else:
                image.clear()
        using = symbolic.source()
        try:
            inactive = using and not symbolic.is_active(symbolic.DesktopSettings())
        except symbolic.SymbolicError:
            inactive = False
        text = "" if not using else f"Currently using the symbolic icons of {using}."
        if inactive:
            text += " Your icon theme was changed in Settings, so they are not in use. Apply to turn them back on."
        self.sym_group.set_description(GLib.markup_escape_text(
            ("Use the single-colour icons of a theme you like for title bar buttons, "
             "menus and toolbars. All other icons stay as they are. ") + text))
        self.sym_apply.set_sensitive(bool(chosen) and bool(found))
        self.sym_reset.set_sensitive(bool(using))

    def on_apply_symbolic(self, _button):
        chosen = self._selected_symbolic_theme()
        keep = self.sym_keep.get_active()
        try:
            settings = symbolic.DesktopSettings()
        except symbolic.SymbolicError as e:
            self.show_error(str(e))
            return
        self.sym_apply.set_sensitive(False)
        self.sym_apply.set_label("Applying…")

        def work():
            try:
                symbolic.apply(chosen[1], settings, keep_file_icons=keep)
                error = None
            except (symbolic.SymbolicError, OSError, GLib.Error) as e:
                error = str(e)
            GLib.idle_add(finished, error)

        def finished(error):
            self.sym_apply.set_label("Apply")
            if error:
                self.show_error(error)
            else:
                self.toasts.add_toast(Adw.Toast(title=f"Using the symbolic icons of {chosen[0]}"))
            self.refresh_symbolic()
            return GLib.SOURCE_REMOVE

        threading.Thread(target=work, daemon=True).start()

    def on_reset_symbolic(self, _button):
        try:
            symbolic.reset(symbolic.DesktopSettings())
        except (symbolic.SymbolicError, OSError, GLib.Error) as e:
            self.show_error(str(e))
            return
        self.toasts.add_toast(Adw.Toast(title="Default symbolic icons restored"))
        self.refresh_symbolic()

    # ---- apply / restore -----------------------------------------------------

    def scope(self):
        return core.system_scope() if self.scope_row.get_selected() == 1 else core.user_scope()

    def mode(self):
        return MODES[self.mode_row.get_selected()][0]

    def update_actions(self):
        ready = self.app_info is not None and not self.busy
        self.apply_button.set_sensitive(ready and self.new_icon is not None)
        self.restore_button.set_sensitive(
            ready and core.is_any_overridden(self.scope(), self.app_info.desktop_id))
        self.spinner.set_spinning(self.busy)

    def show_error(self, message):
        dialog = Adw.AlertDialog(heading="Couldn’t Change the Icon", body=message)
        dialog.add_response("close", "Close")
        dialog.present(self)

    def run_action(self, applying):
        desktop_id = self.app_info.desktop_id
        system = self.scope_row.get_selected() == 1
        scope, mode = self.scope(), self.mode()
        try:
            data, ext = None, None
            if applying:
                with open(self.new_icon, "rb") as f:
                    data = f.read(core.MAX_ICON_BYTES + 1)
                ext = self.new_icon.rsplit(".", 1)[-1].lower()
            if not system:
                if applying:
                    core.apply_with_mode(scope, desktop_id, data, ext, mode)
                else:
                    core.restore_all(scope, desktop_id)
                self.finish(desktop_id, system, applying, None)
                return
        except (core.OverrideError, OSError) as e:
            self.show_error(str(e))
            return

        command = ["pkexec", "/usr/bin/python3", "-I", "-B", HELPER]
        command += (["apply", desktop_id, ext, mode] if applying
                    else ["restore", desktop_id])
        self.busy = True
        self.update_actions()

        def work():
            try:
                done = subprocess.run(command, input=data, capture_output=True)
                error = None if done.returncode == 0 else (
                    done.stderr.decode(errors="replace").strip()
                    or "Authorization was cancelled.")
            except OSError as e:
                error = str(e)
            GLib.idle_add(self.finish, desktop_id, system, applying, error)

        threading.Thread(target=work, daemon=True).start()

    def finish(self, desktop_id, system, applying, error):
        self.busy = False
        if error:
            self.show_error(error)
        else:
            message = "Icon applied" if applying else "Default restored"
            own = os.path.join(core.user_scope().apps_dir, "")
            effective = core.find_file(desktop_id, core.user_scope().source_dirs)
            if system and effective and effective[1].startswith(own):
                message += ". Your own copy of this file still takes priority for your account"
            message += ". If the Shell shows the old icon, log out and back in."
            self.toasts.add_toast(Adw.Toast(title=message, timeout=8))
            self.reload_apps(select=desktop_id)
        self.refresh_extension()
        self.update_actions()
        return GLib.SOURCE_REMOVE


class Application(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID,
                         flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        about = Gio.SimpleAction.new("about", None)
        about.connect("activate", self.on_about)
        self.add_action(about)
        quit_ = Gio.SimpleAction.new("quit", None)
        quit_.connect("activate", lambda *_: self.quit())
        self.add_action(quit_)
        self.set_accels_for_action("app.quit", ["<Control>q"])

    def do_activate(self):
        window = self.get_active_window() or Window(self)
        window.present()

    def on_about(self, *_):
        Adw.AboutDialog(
            application_name="Icon Override", application_icon=APP_ID,
            version=VERSION, developer_name="https://github.com/xtocdra/icon-override",
            comments="Change the Application Icons and Select the Symbolic Themes in GNOME.",
            license_type=Gtk.License.MIT_X11).present(self.get_active_window())


if __name__ == "__main__":
    sys.exit(Application().run(sys.argv))
