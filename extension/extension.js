// Icon Override: replaces app icons inside GNOME Shell.
// Reads {desktop id: icon file} from the lists written by the Icon Override app.
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Shell from 'gi://Shell';
import St from 'gi://St';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const FILE_NAME = 'shell-overrides.json';
const SYSTEM_DIR = '/etc/icon-override';

const strip = id => id.toLowerCase().replace(/\.desktop$/, '');

export default class IconOverrideExtension extends Extension {
    enable() {
        this._userDir = GLib.build_filenamev([GLib.get_user_config_dir(), 'icon-override']);
        GLib.mkdir_with_parents(this._userDir, 0o755);
        this._icons = new Map();   // icon file -> Gio.FileIcon
        this._monitors = [];
        this._reloadId = 0;
        this._load();

        for (const dir of [SYSTEM_DIR, this._userDir]) {
            try {
                const monitor = Gio.File.new_for_path(dir)
                    .monitor_directory(Gio.FileMonitorFlags.NONE, null);
                monitor.connect('changed', () => this._scheduleReload());
                this._monitors.push(monitor);
            } catch (e) {
                console.warn(`Icon Override: cannot watch ${dir}: ${e.message}`);
            }
        }

        const proto = Shell.App.prototype;
        const self = this;
        this._create = proto.create_icon_texture;
        this._getIcon = proto.get_icon;
        proto.create_icon_texture = function (size) {
            const gicon = self._lookup(this);
            return gicon
                ? new St.Icon({gicon, icon_size: size})
                : self._create.call(this, size);
        };
        proto.get_icon = function () {
            return self._lookup(this) ?? self._getIcon.call(this);
        };
    }

    disable() {
        const proto = Shell.App.prototype;
        if (this._create)
            proto.create_icon_texture = this._create;
        if (this._getIcon)
            proto.get_icon = this._getIcon;
        this._create = this._getIcon = null;
        for (const monitor of this._monitors ?? [])
            monitor.cancel();
        this._monitors = [];
        if (this._reloadId) {
            GLib.source_remove(this._reloadId);
            this._reloadId = 0;
        }
        this._map = this._icons = null;
    }

    _scheduleReload() {
        if (this._reloadId)
            GLib.source_remove(this._reloadId);
        this._reloadId = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 300, () => {
            this._reloadId = 0;
            this._load();
            return GLib.SOURCE_REMOVE;
        });
    }

    _load() {
        // System list first so that the user's list wins.
        const map = new Map();
        for (const dir of [SYSTEM_DIR, this._userDir]) {
            try {
                const path = GLib.build_filenamev([dir, FILE_NAME]);
                const [ok, bytes] = GLib.file_get_contents(path);
                if (!ok)
                    continue;
                const data = JSON.parse(new TextDecoder().decode(bytes));
                for (const [id, file] of Object.entries(data)) {
                    if (typeof file === 'string')
                        map.set(strip(id), file);
                }
            } catch (e) {
                // Missing or unreadable list: nothing to override from it.
            }
        }
        this._map = map;
        this._icons.clear();
    }

    _lookup(app) {
        if (!this._map?.size)
            return null;
        const names = [];
        const id = app.get_id?.();
        if (id)
            names.push(strip(id));
        // Apps without a .desktop file are matched through their windows.
        for (const window of app.get_windows?.() ?? []) {
            const wmClass = window.get_wm_class?.();
            const gtkId = window.get_gtk_application_id?.();
            if (wmClass)
                names.push(strip(wmClass));
            if (gtkId)
                names.push(strip(gtkId));
        }
        for (const name of names) {
            const file = this._map.get(name);
            if (!file)
                continue;
            let icon = this._icons.get(file);
            if (!icon) {
                icon = Gio.FileIcon.new(Gio.File.new_for_path(file));
                this._icons.set(file, icon);
            }
            return icon;
        }
        return null;
    }
}
