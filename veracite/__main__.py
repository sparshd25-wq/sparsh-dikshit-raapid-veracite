"""CLI:  python -m veracite ask "question" [--prompt v1|v2] [--chaos tool_timeout] [--json]
         python -m veracite chunks          (inspect chunking)
         python -m veracite retrieve "question"   (inspect retrieval only, no LLM)"""
from __future__ import annotations

import argparse
import json
import sys

from rich.console import Console
from rich.panel import Panel
from rich.table import Table


def main(argv=None):
    ap = argparse.ArgumentParser(prog="veracite")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("ask"); a.add_argument("query"); a.add_argument("--prompt"); a.add_argument("--chaos", default="")
    a.add_argument("--retriever"); a.add_argument("--json", action="store_true")
    r = sub.add_parser("retrieve"); r.add_argument("query"); r.add_argument("--retriever")
    sub.add_parser("chunks")
    args = ap.parse_args(argv)
    con = Console()

    if args.cmd == "chunks":
        from .ingest import build_index_inputs
        docs, chunks = build_index_inputs()
        t = Table(title=f"{len(docs)} documents -> {len(chunks)} chunks")
        for col in ("chunk_id", "section", "tokens", "chars"):
            t.add_column(col)
        for c in chunks:
            t.add_row(c.chunk_id, c.section, str(c.tokens), f"{c.char_start}-{c.char_end}")
        con.print(t); return

    from .pipeline import Veracite
    v = Veracite()
    if args.cmd == "retrieve":
        res = v.retriever.search(args.query, mode=args.retriever)
        t = Table(title=f"gate_passed={res.gate_passed} | {res.gate_reason}")
        for col in ("rank", "chunk_id", "via", "bm25", "dense", "rrf"):
            t.add_column(col)
        for h in res.hits:
            t.add_row(str(h.rank), h.chunk.chunk_id, h.via, f"{h.bm25:.2f}", f"{h.dense:.2f}", f"{h.rrf:.4f}")
        con.print(t); return

    chaos = {c.strip() for c in args.chaos.split(",") if c.strip()}
    resp = v.ask(args.query, prompt_version=args.prompt, chaos=chaos, retriever=args.retriever)
    if args.json:
        print(resp.model_dump_json(indent=2)); return
    color = {"supported": "green", "partially_supported": "yellow", "conflicting_evidence": "magenta"}.get(resp.status.value, "red")
    con.print(Panel(resp.answer, title=f"[bold {color}]{resp.status.value}[/] | confidence {resp.confidence.band} ({resp.confidence.score}) | review: {resp.review.priority}"))
    for tc in resp.tool_calls:
        con.print(f"  [cyan]tool[/] {tc['name']}({tc['arguments']}) -> {tc['status']}")
    for c in resp.claims:
        mark = "[green]verified[/]" if c.supported else "[red]REJECTED[/]"
        con.print(f"  {mark} {c.statement}")
    for w in resp.warnings:
        con.print(f"  [yellow]warning[/] {w}")
    for e in resp.errors:
        con.print(f"  [red]error[/] {e.stage}/{e.type}: {e.message} (recovered={e.recovered})")
    m = resp.meta
    con.print(f"  [dim]{m.llm_calls} LLM call(s), {m.tokens_in}+{m.tokens_out} tokens, ${m.est_cost_usd}, {m.latency_ms.get('total_ms')} ms, cache hits {m.cache_hits}[/]")


if __name__ == "__main__":
    sys.exit(main())
