# Icon Override for GNOME

A lot of users found that custom theme icon's name is sometimes different from the original app.desktop file.
icon-override app is to override the icons to your liking and match with your chosen theme.

Here are the screenshot from the app:
#### Change app icons on GNOME 51.

<img width="957" height="1044" alt="Screenshot From 2026-12-07 15-28-00" src="https://github.com/user-attachments/assets/c74e3288-9df4-4138-8146-06e1789cf447" />


#### Change symbolic icons on window top bar icons such as minimize, close, menu etc

<img width="957" height="1044" alt="Screenshot From 2026-12-07 15-28-34" src="https://github.com/user-attachments/assets/4aa483c1-c0e8-48b2-ae80-34124b0d59e6" />


## Use

1. Pick an app. You see its default and current icon.
2. Pick an installed icon theme, or "Open folder…" for any directory.
3. Search (pre-filled with the app's icon name; shorten it for more results).
4. Choose "Apply to" (only you, or all users) and "Change" (see below), then Apply.

On a narrow window the app shows the app list and the icon page one at a time.

## What "Change" does

| Choice | Effect |
|---|---|
| Launcher and GNOME Shell | Edits the launcher file and also tells the Shell extension |
| Launcher file only | Edits the `.desktop` file (app grid, dock, search) |
| GNOME Shell only | Leaves every `.desktop` file alone; the extension swaps the icon in the dash, dock, Alt+Tab, overview and top bar. Works for Flatpak apps with "All users" too |

The extension ships in the package. Turn it on from the banner in the app or with
`gnome-extensions enable icon-override@iconoverride.github.io`. On Wayland, log out
and back in once after installing so GNOME Shell finds it. Its lists are
`~/.config/icon-override/shell-overrides.json` and `/etc/icon-override/shell-overrides.json`
(your list wins). Icons already on screen update the next time they are redrawn.

GNOME draws no app icon in window title bars, so there is nothing for the extension to
change there. An app that draws its own title-bar icon has to be changed in that app.

## Symbolic icons

Main menu > "Symbolic Icons…" lets you pick an installed icon theme and use only its
symbolic icons (the single-colour icons in title bar buttons such as close, minimize and
maximize, in menus and in toolbars). Your own icon theme keeps providing every other icon.

By default the file and folder icons (folders, file types, emblems) are left out, so the
main view of Files keeps your own theme. Turn off "Keep File and Folder Icons" to include them.

Technically the app creates a small theme `IconOverride-Symbolic` in
`~/.local/share/icons`. It contains copies of the chosen theme's symbolic icons and
inherits from the icon theme you use now, and it becomes the active icon theme. "Use
Default" gives your own theme back and deletes it. If you later pick another icon theme in
Settings, the symbolic icons stop applying until you press Apply again. This is per user,
and apps that draw their own icons (Qt, Electron, Firefox) are not affected.

## Tested on

Arch Linux with GNOME 51. With a symbolic theme applied, the file and folder icons in the
main view of Files (Nautilus) stay on your own icon theme, and the sidebar uses the chosen
theme's symbolic icons.

## What gets written

| Case | File written |
|---|---|
| Only for me, system app | copy in `~/.local/share/applications` |
| Only for me, your own .desktop | edited in place, old Icon remembered |
| All users | `/usr/local/share/applications` (`/usr/share` is not modified) |
| Shell part | icon copy under `icon-override/shell/` and an entry in `shell-overrides.json` |

The chosen icon is copied to `<data dir>/icon-override/`, so removing the theme
later does not break it.

## Limits

- A copied .desktop file does not follow package updates. If an update changes
  how the app launches, "Restore default" and apply again.
- System-installed Flatpak apps cannot get a launcher override for all users; use "GNOME Shell only" or "Only for me".
- The Shell extension is untested on real GNOME Shell by the author; report problems with the extension's journal output (`journalctl -b /usr/bin/gnome-shell | grep -i 'icon override'`).
- Restore "All users" overrides before uninstalling; removing the package does
  not undo them.


## Things to know

- Qt, Electron and Firefox keep their own icons.
- If you later change your icon theme in Settings, the override stops applying. The dialog says so, and pressing Apply again turns it back on.
- Open apps may take a few seconds to update, or need a restart.
- A theme with no symbolic icons is rejected without changing anything.
- If you don't wish to override the existing default icon's on gnome-shell, you might disable the gnome extension.


## Testing the App before installing to system

    sudo pacman -S --needed python python-gobject gtk4 libadwaita librsvg polkit
    git clone https://github.com/xtocdra/icon-override.git
    cd icon-override
    # first test the integrity of the app
    python3 tests/test_core.py
    # then run the app from the source directory
    python3 src/app.py

"All users" is disabled when run from source: the app only runs a root-owned
helper as root. Install the package to enable it.


## Manual Install

    git clone https://github.com/xtocdra/icon-override.git
    cd icon-override
    sudo make install


## Install with the PKGBUILD

    mkdir icon-override-pkg && cd icon-override-pkg
    curl -O https://raw.githubusercontent.com/xtocdra/icon-override/main/aur/PKGBUILD
    makepkg -si
