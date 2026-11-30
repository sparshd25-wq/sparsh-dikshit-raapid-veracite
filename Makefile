install: ; pip install -r requirements.lock
run:     ; uvicorn veracite.api:app --reload
test:    ; pytest -q
offline: ; python -m veracite.evals.verifier_stress && python -m veracite.evals.claim_support && python -m veracite.evals.gate_eval && python -m veracite.evals.scope_eval && python -m veracite.evals.retrieval_ablation && python -m veracite.evals.injection_eval
eval:    ; python -m veracite.evals.run_eval --prompt v2 --delay 6 && python -m veracite.evals.run_eval --prompt v1 --delay 6 && python -m veracite.evals.compare_prompts && python scripts/record_demo.py && python scripts/build_note.py
replay:  ; python -m veracite.evals.run_eval --cache replay --delay 0
note:    ; python scripts/build_note.py
links:   ; python scripts/check_links.py
