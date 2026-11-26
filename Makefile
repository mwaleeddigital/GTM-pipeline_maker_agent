.PHONY: install demo test serve mcp schedule export ui

install:  ; pip install -e ".[dev]"
demo:     ; python -m pipeline_maker.cli demo
test:     ; python -m pytest -q
serve:    ; python -m pipeline_maker.cli serve
mcp:      ; python -m pipeline_maker.cli mcp
schedule: ; python -m pipeline_maker.cli schedule
export:   ; python -m pipeline_maker.cli export
ui:       ; cd frontend && npm install && npm run build
