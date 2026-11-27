"""Trazabilidad: cada caso es un trace; cada llamada a LLM o tool es un span.

El formato (trace_id / span_id / parent_id / tokens / costo / latencia) es el mismo
modelo de datos de Langfuse y OpenTelemetry, así que exportarlo a cualquiera de los
dos es mapear campos. Localmente se persiste en SQLite (tabla `trazas`) y en JSONL.
"""
from __future__ import annotations

import json
import time
import uuid
from datetime import datetime, timezone

from .config import OUTPUT, PRICING
from .etl import connect


def cost_usd(model: str | None, tin: int, tout: int) -> float:
    if not model or model not in PRICING:
        return 0.0
    pin, pout = PRICING[model]
    return round(tin / 1e6 * pin + tout / 1e6 * pout, 6)


class Span:
    def __init__(self, tracer: "Tracer", nombre: str, parent_id: str | None, modelo: str | None):
        self.tracer, self.nombre, self.parent_id, self.modelo = tracer, nombre, parent_id, modelo
        self.span_id = uuid.uuid4().hex[:12]
        self.t0 = time.perf_counter()
        self.started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self.input_tokens = self.output_tokens = 0

    def usage(self, input_tokens: int = 0, output_tokens: int = 0) -> "Span":
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens
        return self

    def end(self, estado: str = "ok", error: str | None = None) -> dict:
        rec = {
            "trace_id": self.tracer.trace_id, "span_id": self.span_id, "parent_id": self.parent_id,
            "nombre": self.nombre, "modelo": self.modelo,
            "input_tokens": self.input_tokens, "output_tokens": self.output_tokens,
            "costo_usd": cost_usd(self.modelo, self.input_tokens, self.output_tokens),
            "latencia_ms": int((time.perf_counter() - self.t0) * 1000),
            "estado": estado, "error": error, "started_at": self.started_at,
        }
        self.tracer.records.append(rec)
        return rec


class Tracer:
    def __init__(self, nombre: str):
        self.trace_id = uuid.uuid4().hex[:16]
        self.records: list[dict] = []
        self.root = Span(self, nombre, None, None)

    def span(self, nombre: str, modelo: str | None = None) -> Span:
        return Span(self, nombre, self.root.span_id, modelo)

    def finish(self) -> dict:
        self.root.end()
        llm = [r for r in self.records if r["modelo"]]
        summary = {
            "trace_id": self.trace_id,
            "latencia_ms": self.records[-1]["latencia_ms"],
            "spans": len(self.records),
            "llamadas_llm": len(llm),
            "tool_calls": sum(r["nombre"].startswith("tool:") for r in self.records),
            "errores": sum(r["estado"] == "error" for r in self.records),
            "input_tokens": sum(r["input_tokens"] for r in llm),
            "output_tokens": sum(r["output_tokens"] for r in llm),
            "costo_usd": round(sum(r["costo_usd"] for r in llm), 5),
        }
        self._persist()
        return summary

    def _persist(self) -> None:
        OUTPUT.mkdir(exist_ok=True)
        with open(OUTPUT / "trazas.jsonl", "a", encoding="utf-8") as fh:
            for r in self.records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
        with connect() as con:
            con.executemany(
                "INSERT OR REPLACE INTO trazas VALUES (:trace_id,:span_id,:parent_id,:nombre,:modelo,"
                ":input_tokens,:output_tokens,:costo_usd,:latencia_ms,:estado,:error,:started_at)",
                self.records)
