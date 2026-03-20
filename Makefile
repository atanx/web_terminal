
build:
	python -m build --no-isolation

clean:
	rm -rf build dist *.egg-info

install:
	pip install -e .

run:
	uvicorn web_terminal.server.main:app --reload --host 0.0.0.0 --port 8000

install_desktop:
	pip install -e ".[desktop]"

run_desktop:
	python -m web_terminal.desktop

upload:
	twine upload dist/*.whl

build_upload:
	$(MAKE) build
	$(MAKE) upload
    