"""Diagnose your setup in one command:  python scripts/check_setup.py
Checks packages, the API key, which models your key can use, and makes one real tool-calling request."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
OK, BAD = "[ OK ]", "[FAIL]"


def main():
    print(f"{OK} Python {sys.version.split()[0]}")
    try:
        import fastapi, google.genai, rank_bm25, sklearn, yaml  # noqa: F401
        print(f"{OK} Packages installed")
    except ImportError as e:
        print(f"{BAD} Missing package: {e.name}. Run: pip install -r requirements.txt"); return 1
    from veracite.config import settings
    from veracite.ingest import build_index_inputs
    docs, chunks = build_index_inputs()
    print(f"{OK} Corpus: {len(docs)} documents, {len(chunks)} chunks")
    if not settings.gemini_api_key:
        print(f"{BAD} GEMINI_API_KEY not found. Create a file named .env (copy .env.example) and paste your key."); return 1
    print(f"{OK} API key found (ending ...{settings.gemini_api_key[-4:]})")
    from google import genai
    client = genai.Client(api_key=settings.gemini_api_key)
    try:
        names = [m.name.replace("models/", "") for m in client.models.list()]
    except Exception as e:  # noqa: BLE001
        print(f"{BAD} Could not list models: {e}"); return 1
    flash = [n for n in names if "flash" in n and "image" not in n and "tts" not in n and "live" not in n]
    print(f"{OK} Your key can use {len(names)} models. Flash-class options:")
    for n in flash[:15]:
        print("        ", n)
    print(f"       Configured model: {settings.model} {'(available)' if settings.model in names else '(NOT in list: set VERACITE_MODEL in .env to one of the above)'}")
    from veracite.providers import GeminiProvider
    from veracite.tools import TOOL_DECLARATIONS
    try:
        r = GeminiProvider().chat("Use the lookup tool for any code question.", [{"role": "user", "content": "What is ICD-10 code E11.42? Use the tool."}],
                                  tools=TOOL_DECLARATIONS)
        print(f"{OK} Live request worked: tool_calls={[t['name'] for t in r.tool_calls]}, tokens {r.tokens_in}+{r.tokens_out}, {r.latency_ms:.0f} ms")
    except Exception as e:  # noqa: BLE001
        print(f"{BAD} Live request failed: {e}"); return 1
    print("\nAll good. Next: python -m veracite.evals.run_eval, then uvicorn veracite.api:app")
    return 0


if __name__ == "__main__":
    sys.exit(main())
