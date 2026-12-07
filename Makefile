PREFIX ?= /usr
LIBDIR = $(DESTDIR)$(PREFIX)/lib/icon-override
EXTDIR = $(DESTDIR)$(PREFIX)/share/gnome-shell/extensions/icon-override@iconoverride.github.io

install:
	install -Dm644 -t $(LIBDIR) src/app.py src/core.py src/symbolic.py src/helper.py
	install -Dm755 data/icon-override $(DESTDIR)$(PREFIX)/bin/icon-override
	install -Dm644 -t $(DESTDIR)$(PREFIX)/share/applications data/io.github.iconoverride.desktop
	install -Dm644 data/io.github.iconoverride.svg $(DESTDIR)$(PREFIX)/share/icons/hicolor/scalable/apps/io.github.iconoverride.svg
	install -Dm644 -t $(EXTDIR) extension/metadata.json extension/extension.js
	install -dm755 $(DESTDIR)/etc/icon-override

test:
	python3 -m unittest discover -s tests -v

.PHONY: install test
