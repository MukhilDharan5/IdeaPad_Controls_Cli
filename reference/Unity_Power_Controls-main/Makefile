.PHONY: run schemas check install dist
PREFIX ?= /usr
DESTDIR ?=

run: schemas
	python3 -m ideapad_control_center

schemas:
	mkdir -p build/schemas
	cp data/*.gschema.xml build/schemas/
	glib-compile-schemas --strict build/schemas

check: schemas
	python3 -m unittest discover -s tests -v
	python3 -m compileall -q ideapad_control_center tools
	desktop-file-validate data/*.desktop
	appstreamcli validate --no-net --override=url-homepage-missing=info data/*.metainfo.xml

install:
	python3 tools/install.py --destdir "$(DESTDIR)" --prefix "$(PREFIX)"

dist:
	python3 tools/dist.py
