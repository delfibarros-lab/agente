"""Genera output/reporte_contracargos.html: un único archivo autocontenido (solo carga tipografías de Google Fonts; sin red usa las del sistema).

Secciones: bandeja de casos con análisis del agente + HITL, inteligencia operativa
(auditoría histórica, fallas, comercios, analistas), métricas SQL, evaluación y arquitectura.
"""
from __future__ import annotations

import html
import json
from datetime import datetime

from .config import OUTPUT, ROOT

E = lambda x: html.escape(str(x)) if x is not None else "—"  # noqa: E731


def bar_chart(rows: list[tuple[str, float]], unit: str = "", max_v: float | None = None,
              fmt=lambda v: f"{v:,.0f}") -> str:
    """Barras horizontales de una sola serie (SVG inline, tooltip nativo en hover)."""
    if not rows:
        return "<p class='muted'>Sin datos.</p>"
    max_v = max_v or max(v for _, v in rows) or 1
    h_row, label_w, w = 28, 210, 640
    plot_w = w - label_w - 70
    parts = [f"<svg class='chart' viewBox='0 0 {w} {len(rows) * h_row + 8}' role='img' "
             f"aria-label='Gráfico de barras'>"]
    for i, (label, v) in enumerate(rows):
        y = i * h_row + 4
        bw = max(2, plot_w * v / max_v)
        short = label if len(label) <= 30 else label[:29] + "…"
        parts.append(
            f"<g class='bar-row'><title>{E(label)}: {fmt(v)}{unit}</title>"
            f"<rect x='0' y='{y}' width='{w}' height='{h_row}' fill='transparent'/>"
            f"<text x='{label_w - 8}' y='{y + 18}' text-anchor='end' class='ax'>{E(short)}</text>"
            f"<rect x='{label_w}' y='{y + 7}' width='{bw}' height='14' class='bar'/>"
            f"<text x='{label_w + bw + 6}' y='{y + 18}' class='val'>{fmt(v)}{unit}</text></g>")
    parts.append(f"<line x1='{label_w}' y1='2' x2='{label_w}' y2='{len(rows) * h_row + 6}' class='base'/></svg>")
    return "".join(parts)


def table(cols: list[str], rows: list[list], max_rows: int = 50, cls: str = "") -> str:
    head = "".join(f"<th>{E(c)}</th>" for c in cols)
    body = "".join("<tr>" + "".join(f"<td>{E(v)}</td>" for v in r) + "</tr>" for r in rows[:max_rows])
    return f"<div class='tbl-wrap'><table class='{cls}'><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>"


def render(results: list[dict], metrics: dict, audit: dict, evaluation: dict, chunks_info: dict) -> str:
    M = metrics
    k = dict(zip(M["kpis_generales"]["columns"], M["kpis_generales"]["rows"][0]))
    n = len(results)
    auto = sum(not r["recomendacion"]["requiere_humano"] for r in results)
    juez = sum(r["juez"]["score"] for r in results) / n
    halluc = sum(len(r["verificacion"]["citas_no_verificables"]) for r in results)
    lat = sum(r["observabilidad"]["latencia_ms"] for r in results) / n
    costo = sum(r["observabilidad"]["costo_usd"] for r in results) / n
    modo = results[0]["meta"]["modo"]
    errores_op = sum(len(r["recomendacion"]["errores_operativos"]) for r in results)

    # ---- inteligencia operativa -------------------------------------------
    viol = M["violaciones_politica_transacciones"]
    viol_rows = [(r[0], r[1]) for r in viol["rows"] if r[1]]
    fallas = M["fallas_tecnicas_por_servicio"]
    fallas_rows = [(f"{r[1]} · {r[0]}", r[2]) for r in fallas["rows"][:8]]
    com = M["comercios_problematicos"]
    ci = {c: i for i, c in enumerate(com["columns"])}
    com_rows = [(r[ci["comercio"]], r[ci["usd_en_disputa"]] or 0) for r in com["rows"]]
    com_rows.sort(key=lambda x: -x[1])
    an = M["desempeno_analistas"]
    calidad = M["calidad_de_datos"]
    audit_tipos = sorted(audit["por_tipo"].items(), key=lambda x: -x[1])
    graves = [h for h in audit["hallazgos"]
              if h["tipo"] in {"violacion_politica", "contradiccion_logs", "contradiccion_interna"}]
    an_audit = sorted(audit["analistas"].items(), key=lambda x: -x[1]["casos_afectados"] / x[1]["casos"])
    sla = M["exposicion_sla"]
    inconsist = M["inconsistencia_entre_analistas"]
    cadenas = M["cadenas_de_falla"]

    sql_blocks = []
    titles = {
        "kpis_generales": "KPIs generales", "resolucion_por_motivo": "Resolución por motivo",
        "comercios_problematicos": "Comercios problemáticos (POL-CB-004)",
        "desempeno_analistas": "Desempeño y sesgo por analista",
        "violaciones_politica_transacciones": "Controles que no actuaron",
        "clientes_reincidentes": "Clientes reincidentes (POL-CB-005)",
        "fallas_tecnicas_por_servicio": "Fallas técnicas por servicio",
        "cadenas_de_falla": "Cadenas de falla → causa raíz",
        "inconsistencia_entre_analistas": "Inconsistencia entre analistas",
        "exposicion_sla": "Exposición SLA y compensaciones",
        "calidad_de_datos": "Calidad de datos",
        "agente_resumen": "Agente: resumen por versión",
        "agente_observabilidad": "Agente: latencia, costo y errores por span",
        "feedback_por_version": "Agente: feedback de analistas por versión",
    }
    for name, q in M.items():
        sql_blocks.append(
            f"<details class='sql'><summary><span>{E(titles.get(name, name))}</span>"
            f"<code>{E(name)}</code><span class='muted'>{len(q['rows'])} filas</span></summary>"
            f"<pre><code>{E(q['sql'])}</code></pre>{table(q['columns'], q['rows'], 30)}</details>")

    data_json = json.dumps(results, ensure_ascii=False, default=str).replace("</", "<\\/")
    eval_rows = [[d["id_caso"], " / ".join(d["esperado"]), d["predicho"], "✓" if d["ok"] else "✗", d["nota"]]
                 for d in evaluation["detalle"]]
    diagram = (ROOT / "docs" / "diagrama_arquitectura.svg").read_text(encoding="utf-8") \
        if (ROOT / "docs" / "diagrama_arquitectura.svg").exists() else ""
    gen = datetime.now().strftime("%d/%m/%Y %H:%M")

    return f"""<!doctype html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>CIRI · Agente de Contracargos</title>
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Nunito+Sans:opsz,wght@6..12,400;6..12,600;6..12,700;6..12,800&amp;family=JetBrains+Mono:wght@400;600&amp;display=swap">
<style>{CSS}</style></head>
<body>
<header class="mast">
  <div class="wrap mast-in">
    <div class="brand"><span class="logo" aria-hidden="true">CIRI</span>
      <div><div class="brand-t">Agente de contracargos</div>
        <div class="brand-s">Continuous Improvement &amp; Risk Intelligence</div></div></div>
    <div class="mast-meta">
      <span>Corrida <b>{gen}</b></span><span>Modo <b>{E(modo)}</b></span>
      <span>Prompts <b>{E(results[0]['meta']['prompt_version'])}</b></span>
      <span>RAG <b>{chunks_info['total']} chunks</b></span></div>
  </div>
</header>
<div class="tabbar"><nav class="tabs wrap" role="tablist">
  <button class="tab on" data-tab="casos"><i>01</i>Casos</button>
  <button class="tab" data-tab="ops"><i>02</i>Inteligencia operativa</button>
  <button class="tab" data-tab="sql"><i>03</i>Métricas SQL</button>
  <button class="tab" data-tab="calidad"><i>04</i>Calidad del agente</button>
  <button class="tab" data-tab="arq"><i>05</i>Arquitectura</button>
</nav></div>

<main class="wrap">
{"<div class='banner'>Este reporte se generó en <b>modo offline-heurístico</b> (sin API key): el pipeline, las tools, el RAG, las reglas, los guardrails y el juez corren igual, pero el texto del razonamiento lo arma un generador determinístico. Con <code>ANTHROPIC_API_KEY</code> el mismo comando usa Claude (Haiku → Opus → Sonnet).</div>" if modo != "llm" else ""}

<section class="kpis">
  <div class="kpi"><div class="kv">{n}</div><div class="kl">casos analizados</div></div>
  <div class="kpi"><div class="kv">{auto}<small>/{n}</small></div><div class="kl">listos para aprobar sin revisión completa</div></div>
  <div class="kpi"><div class="kv">{juez:.1f}<small>/5</small></div><div class="kl">score medio LLM-as-a-Judge</div></div>
  <div class="kpi"><div class="kv">{halluc}</div><div class="kl">citas no verificables</div></div>
  <div class="kpi"><div class="kv">{errores_op}</div><div class="kl">errores operativos detectados</div></div>
  <div class="kpi"><div class="kv">{lat:,.0f}<small>ms</small></div><div class="kl">latencia media · USD {costo:.4f}/caso</div></div>
</section>

<!-- ============================ CASOS ============================ -->
<section id="tab-casos" class="panel on">
  <div class="inbox">
    <aside class="list" id="list" aria-label="Bandeja de casos"></aside>
    <article class="detail" id="detail"></article>
  </div>
</section>

<!-- ======================= INTELIGENCIA OPERATIVA ======================= -->
<section id="tab-ops" class="panel">
  <div class="hero-finding">
    <div class="hf-num">{audit['pct_casos_con_contradiccion']:.0f}%</div>
    <div><h2>de los casos históricos tiene una resolución que contradice una política, sus propios logs o la observación del analista</h2>
    <p class="muted">{audit['casos_con_contradiccion']} de {audit['total_casos']} casos. El agente re-audita cada caso cerrado con el mismo motor de reglas que usa para los casos nuevos.
    Esto explica buena parte de la inconsistencia entre analistas, cuantificada.</p></div>
  </div>

  <div class="grid2">
    <div class="card"><h3>Hallazgos de la auditoría histórica</h3>
      {bar_chart(audit_tipos)}
      <p class="muted small">calidad_dato = casos abiertos antes de su transacción · duplicado = misma TXN con varios casos.</p></div>
    <div class="card"><h3>Controles que no actuaron <span class="muted">(transacciones)</span></h3>
      {bar_chart(viol_rows)}
      {table(viol['columns'], viol['rows'], cls='compact')}</div>
  </div>

  <div class="card"><h3>Contradicciones graves por caso</h3>
    {table(['Caso', 'TXN', 'Analista', 'Tipo', 'Política', 'Detalle'],
           [[h['id_caso'], h['id_transaccion'], h['analista'], h['tipo'], h['politica'], h['detalle']] for h in graves], 40)}</div>

  <div class="grid2">
    <div class="card"><h3>Consistencia por analista</h3>
      {table(['Analista', 'Casos', 'Casos con contradicción', '% afectado'],
             [[a, d['casos'], d['casos_afectados'], f"{100 * d['casos_afectados'] / d['casos']:.0f}%"] for a, d in an_audit])}
      {table(an['columns'], an['rows'], cls='compact')}</div>
    <div class="card"><h3>Mismo motivo + misma observación → resoluciones distintas</h3>
      {table(inconsist['columns'][:5], [r[:5] for r in inconsist['rows']], cls='compact')}</div>
  </div>

  <div class="grid2">
    <div class="card"><h3>Fallas técnicas (WARN/ERROR) por evento</h3>{bar_chart(fallas_rows)}</div>
    <div class="card"><h3>USD en disputa por comercio</h3>{bar_chart(com_rows[:10], fmt=lambda v: f"USD {v:,.0f}")}</div>
  </div>

  <div class="card"><h3>Cadenas de falla: la causa raíz es interna, no del comercio</h3>
    {table(cadenas['columns'], cadenas['rows'], cls='compact')}</div>

  <div class="grid2">
    <div class="card"><h3>Exposición de SLA</h3>{table(sla['columns'], sla['rows'])}
      <p class="muted small">El {100 - k['pct_sla_estandar_10d']:.0f}% de los casos supera los 10 días hábiles del SLA estándar.</p></div>
    <div class="card"><h3>Calidad de datos</h3>{table(calidad['columns'], calidad['rows'])}
      <p class="muted small">Antes de entrenar o indexar nada, esto se arregla en origen: contamina el RAG y cualquier métrica.</p></div>
  </div>

  <div class="card recos"><h3>Qué haría con esto (priorizado por impacto)</h3>
    <ol>
      <li><b>Aplicar POL-FRD-001 y POL-FRD-003 en el autorizador, no después.</b> Hay USD {viol['rows'][0][2] or 0:,.0f} procesados con score &lt; 30 y USD {viol['rows'][1][2] or 0:,.0f} por IVR sobre el límite. Es el mayor generador de contracargos evitables.</li>
      <li><b>Idempotency keys + DLQ de webhooks.</b> Los cargos dobles nacen en timeouts con reintento, y hay casos que se resolvieron "por falta de respuesta del comercio" cuando el webhook nunca llegó.</li>
      <li><b>Criterio único asistido por el agente.</b> {audit['casos_con_contradiccion']} casos contradicen política; con el agente como primera opinión y el juez como control, la decisión deja de depender de quién toma el caso.</li>
      <li><b>Alertas tempranas de SLA</b> (día 8 hábil) y escalado automático al día 15: hoy {sla['rows'][2][1] + sla['rows'][3][1]} casos pasaron el umbral de escalación.</li>
      <li><b>Saneamiento de datos</b>: timestamps de logs, casos sin transacción coherente y device fingerprint por canal.</li>
    </ol></div>
</section>

<!-- ============================ SQL ============================ -->
<section id="tab-sql" class="panel">
  <p class="muted">Todas las queries están en <code>sql/02_metricas.sql</code> y se ejecutaron contra la base de esta corrida. Expandí cada una para ver el SQL y el resultado.</p>
  {''.join(sql_blocks)}
</section>

<!-- ======================= CALIDAD DEL AGENTE ======================= -->
<section id="tab-calidad" class="panel">
  <div class="grid2">
    <div class="card"><h3>Golden set (gate de promoción de prompts)</h3>
      <div class="kpis mini">
        <div class="kpi"><div class="kv">{evaluation['accuracy'] * 100:.0f}%</div><div class="kl">resolución aceptable</div></div>
        <div class="kpi"><div class="kv">{(evaluation['cumplimiento_restricciones_duras'] or 0) * 100:.0f}%</div><div class="kl">restricciones duras respetadas</div></div>
        <div class="kpi"><div class="kv">{'Sí' if evaluation['promovible'] else 'No'}</div><div class="kl">versión promovible</div></div>
      </div>
      {table(['Caso', 'Aceptable', 'Predicho', '', 'Por qué'], eval_rows, cls='compact')}</div>
    <div class="card"><h3>Cómo se controla la calidad</h3>
      <ul class="checks">
        <li><b>Guardrail de entrada:</b> validación de esquema, catálogo de motivos, existencia de la TXN, detección de prompt injection en la descripción del cliente.</li>
        <li><b>Restricciones duras:</b> el motor de reglas fija lo que la política define tajante; si el LLM lo contradice se corrige y el caso va a humano.</li>
        <li><b>Detector de alucinaciones:</b> cada ID citado (POL/CB/TXN) se contrasta contra lo que devolvieron las tools.</li>
        <li><b>LLM-as-a-Judge:</b> modelo distinto al generador, 5 dimensiones; &lt; 3.5 o "revisar" ⇒ humano.</li>
        <li><b>Human-in-the-loop:</b> confianza &lt; 0.75, monto &gt; USD 3.000, escalado pedido por el agente o modo degradado.</li>
        <li><b>Feedback → RAG:</b> las correcciones se indexan como precedente y alimentan el golden set.</li>
      </ul></div>
  </div>
  <div class="card"><h3>Observabilidad por span</h3>
    {table(M['agente_observabilidad']['columns'], M['agente_observabilidad']['rows'])}
    {table(M['feedback_por_version']['columns'], M['feedback_por_version']['rows'])}
    <p class="muted small">Cada caso es un trace (trace_id) con spans por tool, llamada a LLM, verificación y juez. Mismo modelo de datos que Langfuse/OTel; en esta corrida se persistió en SQLite (<code>trazas</code>) y <code>output/trazas.jsonl</code>.</p></div>
</section>

<!-- ============================ ARQUITECTURA ============================ -->
<section id="tab-arq" class="panel">
  <div class="card diagram">{diagram}</div>
  <p class="muted">Detalle completo en <code>README.md</code> y <code>docs/</code>.</p>
</section>
</main>

<footer class="wrap muted small">Datos ficticios. Generado por <code>python -m src.main</code>.</footer>

<script id="data" type="application/json">{data_json}</script>
<script>{JS}</script>
</body></html>"""


CSS = r"""
/* Paleta y estilo inspirados en Mercado Libre / Mercado Pago */
:root{--yellow:#ffe600;--yellow-2:#fff159;--blue:#3483fa;--blue-dark:#2968c8;--blue-bg:#e3edfb;--mp:#009ee3;
--bg:#ededed;--card:#ffffff;--card-2:#f5f5f5;--ink:rgba(0,0,0,.9);--ink-2:rgba(0,0,0,.55);--muted:rgba(0,0,0,.45);--hair:rgba(0,0,0,.1);
--good:#00a650;--warn:#ff7733;--crit:#f23d4f;--good-bg:#e5f6ed;--warn-bg:#fff0e8;--crit-bg:#fde7ea;
--shadow:0 1px 2px rgba(0,0,0,.12);--shadow-hover:0 7px 16px rgba(0,0,0,.1);--radius:6px;
--sans:"Proxima Nova","Nunito Sans",-apple-system,"Helvetica Neue",Arial,sans-serif;--mono:"JetBrains Mono",ui-monospace,Menlo,monospace}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--blue:#5a9bff;--blue-dark:#7fb0ff;--blue-bg:#1b2a42;
--bg:#121212;--card:#1e1e1e;--card-2:#282828;--ink:rgba(255,255,255,.92);--ink-2:rgba(255,255,255,.62);--muted:rgba(255,255,255,.45);--hair:rgba(255,255,255,.12);
--good:#2dc578;--warn:#ff9259;--crit:#ff6576;--good-bg:#12301f;--warn-bg:#3a2214;--crit-bg:#3d171c;--shadow:0 1px 2px rgba(0,0,0,.6);--shadow-hover:0 7px 16px rgba(0,0,0,.5)}}
:root[data-theme="dark"]{--blue:#5a9bff;--blue-dark:#7fb0ff;--blue-bg:#1b2a42;--bg:#121212;--card:#1e1e1e;--card-2:#282828;--ink:rgba(255,255,255,.92);
--ink-2:rgba(255,255,255,.62);--muted:rgba(255,255,255,.45);--hair:rgba(255,255,255,.12);--good:#2dc578;--warn:#ff9259;--crit:#ff6576;
--good-bg:#12301f;--warn-bg:#3a2214;--crit-bg:#3d171c;--shadow:0 1px 2px rgba(0,0,0,.6);--shadow-hover:0 7px 16px rgba(0,0,0,.5)}
*{box-sizing:border-box}html,body{margin:0}
body{background:var(--bg);color:var(--ink);font:14px/1.5 var(--sans);-webkit-font-smoothing:antialiased}
.wrap{max-width:1240px;margin:0 auto;padding:0 16px}
h2{font-size:20px;font-weight:600;margin:0 0 6px;line-height:1.3}
h3{font-size:16px;font-weight:600;margin:0 0 14px;color:var(--ink)}
h3 .muted{font-weight:400;font-size:14px}
code{font:12px var(--mono);background:var(--card-2);padding:1px 6px;border-radius:4px}
.muted{color:var(--muted)}.small{font-size:12px}
a{color:var(--blue)}
/* ---------- header amarillo ---------- */
.mast{background:var(--yellow);color:#333;box-shadow:0 1px 0 rgba(0,0,0,.1)}
.mast-in{display:flex;justify-content:space-between;align-items:center;gap:16px;flex-wrap:wrap;padding-top:12px;padding-bottom:12px}
.brand{display:flex;align-items:center;gap:12px}
.logo{display:grid;place-items:center;width:52px;height:36px;border-radius:18px;background:#fff;border:2px solid #2d3277;color:#2d3277;font:800 13px var(--sans);letter-spacing:.02em}
.brand-t{font-size:20px;font-weight:700;color:#333;line-height:1.1}
.brand-s{font-size:12px;color:rgba(0,0,0,.6)}
.mast-meta{display:flex;gap:6px;flex-wrap:wrap;font-size:12px}
.mast-meta span{background:rgba(255,255,255,.55);padding:3px 10px;border-radius:12px;color:rgba(0,0,0,.65)}
.mast-meta b{color:#333;font-weight:600}
.tabbar{position:sticky;top:0;z-index:5;background:var(--yellow);border-bottom:1px solid rgba(0,0,0,.1)}
.tabs{display:flex;gap:4px;overflow-x:auto}
.tab{background:none;border:0;border-bottom:3px solid transparent;padding:10px 14px 9px;color:rgba(0,0,0,.6);font:600 14px var(--sans);cursor:pointer;white-space:nowrap}
.tab i{display:none}
.tab:hover{color:#333}.tab.on{color:#333;border-color:#333}
.panel{display:none;padding:4px 0 36px}.panel.on{display:block}
.banner{margin:20px 0 0;padding:12px 16px 12px 44px;position:relative;background:var(--blue-bg);border-radius:var(--radius);font-size:14px;color:var(--ink)}
.banner:before{content:"i";position:absolute;left:14px;top:13px;width:20px;height:20px;border-radius:50%;background:var(--blue);color:#fff;font:700 13px/20px var(--sans);text-align:center}
/* ---------- KPIs ---------- */
.kpis{display:grid;grid-template-columns:repeat(6,1fr);gap:12px;margin:16px 0 20px}
.kpis.mini{grid-template-columns:repeat(3,1fr);margin:0 0 16px}
.kpi{background:var(--card);border-radius:var(--radius);box-shadow:var(--shadow);padding:16px;min-width:0}
.kpis.mini .kpi{background:var(--card-2);box-shadow:none}
.kv{font-size:32px;font-weight:300;line-height:1.1;font-variant-numeric:tabular-nums;color:var(--ink)}
.kv small{font-size:14px;color:var(--muted);margin-left:2px}
.kl{font-size:13px;color:var(--ink-2);margin-top:6px}
/* ---------- tarjetas ---------- */
.card{background:var(--card);border-radius:var(--radius);box-shadow:var(--shadow);padding:20px 24px;margin-bottom:16px;min-width:0}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:16px;margin-bottom:16px}.grid2>.card,.grid2>div>.card:last-child{margin-bottom:0}
/* ---------- bandeja ---------- */
.inbox{display:grid;grid-template-columns:320px 1fr;gap:16px;align-items:start}
.list{background:var(--card);border-radius:var(--radius);box-shadow:var(--shadow);position:sticky;top:60px;max-height:calc(100vh - 80px);overflow-y:auto}
.list:before{content:"Casos nuevos";display:block;font-weight:600;font-size:16px;padding:14px 16px;border-bottom:1px solid var(--hair)}
.item{display:block;width:100%;text-align:left;background:none;border:0;border-bottom:1px solid var(--hair);border-left:3px solid transparent;padding:14px 16px 14px 13px;font:inherit;color:inherit;cursor:pointer;transition:background .15s}
.item:hover{background:var(--card-2)}
.item.on{background:var(--blue-bg);border-left-color:var(--blue)}
.item .r1{display:flex;justify-content:space-between;gap:6px;font-weight:600;font-size:15px}
.item .r2{font-size:13px;color:var(--ink-2);margin-top:2px}
.item .r3{display:flex;gap:6px;margin-top:8px;flex-wrap:wrap}
.chip{display:inline-flex;align-items:center;gap:5px;font-size:12px;font-weight:600;padding:2px 8px;border-radius:3px;background:var(--card-2);color:var(--ink-2);white-space:nowrap}
.chip.good{background:var(--good-bg);color:var(--good)}
.chip.warn{background:var(--warn-bg);color:var(--warn)}
.chip.crit{background:var(--crit-bg);color:var(--crit)}
.dot{width:7px;height:7px;border-radius:50%;display:inline-block}.dot.good{background:var(--good)}.dot.warn{background:var(--warn)}.dot.crit{background:var(--crit)}
.ev{font:500 11.5px var(--mono);background:var(--blue-bg);color:var(--blue-dark);border-radius:3px;padding:1px 6px;margin:4px 4px 0 0;display:inline-block}
.eyebrow{font-size:12px;font-weight:600;color:var(--ink-2);text-transform:uppercase;letter-spacing:.04em}
.quote{font-size:16px;line-height:1.5;margin:10px 0 14px;padding:12px 16px;background:var(--card-2);border-radius:var(--radius);color:var(--ink)}
/* ---------- recomendación ---------- */
.reco{display:grid;grid-template-columns:1fr 240px;gap:18px 32px;align-items:center}
.reco .lbl{font-size:13px;color:var(--ink-2)}
.stamp{display:inline-block;font-size:24px;font-weight:700;color:var(--crit);margin:2px 0 6px;line-height:1.2}
.stamp:before{content:"";display:inline-block;width:10px;height:10px;border-radius:50%;background:currentColor;margin-right:10px;vertical-align:middle;position:relative;top:-2px}
.stamp.blue{color:var(--blue)}.stamp.green{color:var(--good)}
.reco p{margin:4px 0 0;color:var(--ink-2)}
.gauge .num{font-size:40px;font-weight:300;line-height:1.1}.gauge .num small{font-size:16px;color:var(--muted)}
.ruler{height:8px;border-radius:4px;background:var(--card-2);position:relative;margin:10px 0 6px;overflow:visible}
.ruler i{position:absolute;left:0;top:0;bottom:0;border-radius:4px;background:var(--blue)}
.ruler b{position:absolute;top:-4px;bottom:-4px;width:2px;background:var(--ink-2);left:75%;border-radius:1px}
.ruler-legend{display:flex;justify-content:space-between;font-size:11px;color:var(--muted)}
.hitl{grid-column:1/-1;padding:12px 16px;font-size:14px;border-radius:var(--radius);display:flex;gap:12px;align-items:flex-start}
.hitl:before{font-size:12px;font-weight:700;padding:2px 8px;border-radius:3px;white-space:nowrap;color:#fff}
.hitl.auto{background:var(--good-bg)}.hitl.auto:before{content:"Listo para aprobar";background:var(--good)}
.hitl.human{background:var(--warn-bg)}.hitl.human:before{content:"Revisión humana";background:var(--warn)}
/* ---------- razonamiento ---------- */
.steps{list-style:none;margin:0;padding:0;counter-reset:s}
.steps li{position:relative;padding:0 0 18px 40px;counter-increment:s;font-size:14px;color:var(--ink-2)}
.steps li:before{content:counter(s);position:absolute;left:0;top:0;width:26px;height:26px;border-radius:50%;background:var(--blue);color:#fff;font-weight:700;font-size:13px;display:grid;place-items:center}
.steps li:after{content:"";position:absolute;left:12.5px;top:30px;bottom:4px;width:1px;background:var(--hair)}.steps li:last-child:after{display:none}
.steps b{display:block;font-size:14px;color:var(--ink);font-weight:600}
.find{display:flex;gap:10px;padding:12px 0;border-top:1px solid var(--hair);align-items:flex-start}.find:first-of-type{border-top:0;padding-top:0}
.find .t{font-weight:600;font-size:14px}.find p{margin:2px 0 0;color:var(--ink-2);font-size:13.5px}
.judge{display:grid;grid-template-columns:180px 1fr 28px;gap:10px 12px;align-items:center;font-size:13px}
.judge .jb{height:6px;border-radius:3px;background:var(--card-2);overflow:hidden}.judge .jb i{display:block;height:100%;background:var(--blue);border-radius:3px}
.judge b{font-size:14px}
.actions{display:flex;gap:10px;flex-wrap:wrap;margin-top:14px}
.btn{font:600 14px var(--sans);padding:11px 20px;border-radius:var(--radius);border:0;background:var(--blue-bg);color:var(--blue);cursor:pointer;transition:background .15s}
.btn:hover{background:#cfe0fa}
.btn.primary{background:var(--blue);color:#fff}.btn.primary:hover{background:var(--blue-dark)}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]) .btn:hover{background:#24395a}}
label{font-size:13px;color:var(--ink-2);display:block}
select,textarea{font:14px var(--sans);background:var(--card);color:var(--ink);border:1px solid rgba(0,0,0,.25);border-radius:var(--radius);padding:9px 12px;width:100%;margin-top:6px}
select:focus,textarea:focus{outline:none;border-color:var(--blue);box-shadow:0 0 0 1px var(--blue)}
.reply{background:var(--card-2);padding:14px 16px;font-size:14px;line-height:1.6;margin:0;border-radius:var(--radius)}
.trace{font:12px var(--mono);color:var(--ink-2);background:var(--card-2);padding:10px 12px;border-radius:var(--radius)}
.trace div{padding:1px 0}
/* ---------- tablas ---------- */
.tbl-wrap{overflow-x:auto;margin:8px 0}
table{border-collapse:collapse;width:100%;font-size:13px}
th,td{text-align:left;padding:9px 12px;vertical-align:top}
th{font-size:12px;font-weight:600;color:var(--ink-2);border-bottom:1px solid var(--hair);background:var(--card);position:sticky;top:0}
td{border-bottom:1px solid var(--hair);font-variant-numeric:tabular-nums}
td:nth-child(-n+2){white-space:nowrap}
tbody tr:hover td{background:var(--card-2)}
table.compact td,table.compact th{padding:6px 10px;font-size:12.5px}
details.sql{background:var(--card);border-radius:var(--radius);box-shadow:var(--shadow);margin-bottom:10px;overflow:hidden}
details.sql summary{cursor:pointer;padding:14px 20px;display:flex;gap:14px;align-items:center;flex-wrap:wrap;list-style:none}
details.sql summary::-webkit-details-marker{display:none}
details.sql summary:after{content:"›";margin-left:auto;font-size:22px;line-height:1;color:var(--blue);transform:rotate(90deg);transition:transform .15s}
details.sql[open] summary:after{transform:rotate(-90deg)}
details.sql summary span:first-of-type{font-weight:600;font-size:15px}
details.sql[open] summary{border-bottom:1px solid var(--hair)}
details.sql pre{margin:0;padding:14px 20px;overflow-x:auto;background:var(--card-2)}
details.sql pre code{background:none;padding:0;white-space:pre}
details.sql .tbl-wrap{padding:0 20px 14px}
/* ---------- gráficos ---------- */
.chart{width:100%;height:auto;display:block}
.chart .ax{fill:var(--ink-2);font:12px var(--sans)}.chart .val{fill:var(--ink);font:600 12px var(--sans);font-variant-numeric:tabular-nums}
.chart .bar{fill:var(--blue);rx:3px}
.chart .bar-row:hover .bar{fill:var(--blue-dark)}.chart .bar-row:hover .ax{fill:var(--ink)}
.chart .base{stroke:var(--hair);stroke-width:1}
/* ---------- hallazgo principal ---------- */
.hero-finding{display:grid;grid-template-columns:auto 1fr;gap:28px;align-items:center;background:var(--card);border-radius:var(--radius);box-shadow:var(--shadow);padding:24px 28px;margin:16px 0 16px;border-left:6px solid var(--crit)}
.hf-num{font-size:clamp(56px,9vw,88px);font-weight:300;line-height:1;letter-spacing:-.03em;color:var(--crit)}
.hero-finding h2{font-size:22px}
.recos ol{margin:0;padding:0;list-style:none;counter-reset:r}
.recos li{counter-increment:r;position:relative;padding:2px 0 14px 42px;margin-bottom:14px;border-bottom:1px solid var(--hair);color:var(--ink-2)}.recos li:last-child{border:0;margin:0;padding-bottom:0}
.recos li b{color:var(--ink)}
.recos li:before{content:counter(r);position:absolute;left:0;top:0;width:28px;height:28px;border-radius:50%;background:var(--yellow);color:#333;font-weight:700;display:grid;place-items:center}
.checks{margin:0;padding:0;list-style:none}.checks li{margin-bottom:10px;padding-left:26px;position:relative;color:var(--ink-2)}.checks li b{color:var(--ink)}
.checks li:before{content:"✓";position:absolute;left:0;top:0;color:var(--good);font-weight:800}
/* diagrama embebido con la misma paleta */
.diagram svg{width:100%;height:auto;font-family:var(--sans)}
.diagram .bg{fill:var(--card)}.diagram .zone{fill:var(--card-2)}
.diagram .box{fill:var(--card);stroke:var(--hair)}
.diagram .ag{fill:var(--blue-bg);stroke:var(--blue)}.diagram .ctl{fill:#fff8c2;stroke:#c9b400}.diagram .hum{fill:var(--good-bg);stroke:var(--good)}
.diagram .t{fill:var(--ink)}.diagram .s{fill:var(--ink-2)}.diagram .z{fill:var(--muted)}
.diagram .ln{stroke:var(--muted)}.diagram .ah{fill:var(--muted)}.diagram .lp{stroke:var(--blue)}.diagram .ahb{fill:var(--blue)}.diagram .lg{stroke:var(--good)}.diagram .ahg{fill:var(--good)}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]) .diagram .ctl{fill:#3a3410;stroke:#c9b400}}
footer{padding:18px 16px;margin:8px auto 28px;font-size:12px}
.sec-h{display:flex;justify-content:space-between;align-items:baseline}
@media (max-width:1000px){.kpis{grid-template-columns:repeat(3,1fr)}.grid2,.inbox{grid-template-columns:1fr}.list{position:static;max-height:none}}
@media (max-width:560px){.kpis{grid-template-columns:repeat(2,1fr)}.reco{grid-template-columns:1fr}.hero-finding{grid-template-columns:1fr}.judge{grid-template-columns:120px 1fr 24px}.card{padding:16px}}
"""

JS = r"""
const DATA = JSON.parse(document.getElementById('data').textContent);
const $ = s => document.querySelector(s);
const esc = s => String(s ?? '—').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const RES = ["A favor del cliente","A favor del comercio","Reembolso parcial","Rechazar CB (no elegible)","Escalar a supervisor","Solicitar documentación"];
const store = { get(k){ try { return JSON.parse(localStorage.getItem(k)); } catch(e){ return null; } },
                set(k,v){ try { localStorage.setItem(k, JSON.stringify(v)); } catch(e){} } };
const stampCls = s => /Rechazar/.test(s) ? '' : /Escalar|Solicitar/.test(s) ? 'blue' : 'green';
const sevClass = s => s === 'alta' ? 'crit' : s === 'media' ? 'warn' : 'good';
const usd = v => 'USD ' + Number(v).toLocaleString('es-AR', {minimumFractionDigits: 2, maximumFractionDigits: 2});

document.querySelectorAll('.tab').forEach(b => b.onclick = () => {
  document.querySelectorAll('.tab').forEach(x => x.classList.toggle('on', x === b));
  document.querySelectorAll('.panel').forEach(p => p.classList.toggle('on', p.id === 'tab-' + b.dataset.tab));
  store.set('ciri_tab', b.dataset.tab);
});
const lastTab = store.get('ciri_tab'); if (lastTab) document.querySelector(`.tab[data-tab="${lastTab}"]`)?.click();

function renderList(sel) {
  $('#list').innerHTML = DATA.map((r, i) => {
    const rec = r.recomendacion, fb = store.get('fb_' + r.id_analisis);
    return `<button class="item ${i === sel ? 'on' : ''} ${rec.requiere_humano ? 'human' : ''}" data-i="${i}">
      <div class="r1"><span>${esc(r.caso.id_caso)}</span><span class="chip">${esc(r.triage.prioridad)}</span></div>
      <div class="r2">${esc(r.caso.motivo)} · ${esc(r.transaccion.comercio)} · ${usd(r.transaccion.monto_usd)}</div>
      <div class="r3"><span class="chip ${rec.requiere_humano ? 'warn' : 'good'}"><span class="dot ${rec.requiere_humano ? 'warn' : 'good'}"></span>${rec.requiere_humano ? 'Revisión humana' : 'Auto-sugerido'}</span>
      <span class="chip">${esc(rec.resolucion_sugerida)}</span>${fb ? `<span class="chip good">✓ ${esc(fb.veredicto)}</span>` : ''}</div></button>`;
  }).join('');
  document.querySelectorAll('.item').forEach(b => b.onclick = () => select(+b.dataset.i));
}

function select(i) {
  store.set('ciri_case', i);
  renderList(i);
  const r = DATA[i], rec = r.recomendacion, t = r.transaccion, j = r.juez, v = r.verificacion;
  const fb = store.get('fb_' + r.id_analisis);
  const dims = [['groundedness','Groundedness'],['cumplimiento_politicas','Cumplimiento de políticas'],['completitud','Completitud'],['calidad_razonamiento','Calidad del razonamiento'],['accionabilidad','Accionabilidad']];
  $('#detail').innerHTML = `
  <div class="card">
    <div class="sec-h"><div><div class="eyebrow">${esc(r.caso.id_caso)} · ${esc(t.id)} · ingresó por ${esc(r.caso.canal_ingreso)}</div>
      <h2>${esc(r.caso.motivo)} — ${esc(t.comercio)} · ${usd(t.monto_usd)}</h2></div></div>
    <p class="quote">“${esc(r.caso.descripcion)}”</p>
    <div class="r3" style="display:flex;gap:6px;flex-wrap:wrap">
      <span class="chip">Triage: ${esc(r.triage.categoria)}</span><span class="chip">${esc(r.triage.prioridad)}</span><span class="chip">→ ${esc(r.triage.ruta)}</span>
      <span class="chip">${esc(t.metodo_pago)}</span><span class="chip">${esc(t.canal)} · ${esc(t.dispositivo)}</span><span class="chip">${esc(t.pais)}</span>
      <span class="chip ${t.score_antifraude < 30 ? 'crit' : t.score_antifraude < 60 ? 'warn' : 'good'}">score ${esc(t.score_antifraude)}</span>
      <span class="chip">cliente ${esc(r.caso.nivel_fidelidad)}</span><span class="chip">SLA ${esc(r.sla.dias_habiles_resolucion)} días hábiles</span>
    </div>
    <p class="muted small" style="margin:8px 0 0">${esc(r.triage.justificacion)}</p>
  </div>

  <div class="card reco">
    <div><div class="lbl">Dictamen del agente</div><div class="stamp ${stampCls(rec.resolucion_sugerida)}">${esc(rec.resolucion_sugerida)}</div>
      <p>${esc(rec.resumen)}</p></div>
    <div class="gauge"><div class="lbl">Confianza</div><div class="num">${(rec.confianza * 100).toFixed(0)}<small>%</small></div>
      <div class="ruler" title="Umbral HITL 75%"><i style="width:${rec.confianza * 100}%"></i><b></b></div>
      <div class="ruler-legend"><span>0</span><span>umbral 75</span><span>100</span></div>
      <div class="small muted" style="margin-top:10px">Juez ${j.score.toFixed(1)}/5 · ${esc(j.veredicto)}</div></div>
    <div class="hitl ${rec.requiere_humano ? 'human' : 'auto'}"><div>
      ${rec.requiere_humano ? esc(rec.motivo_derivacion) : 'Pasa todos los controles; el analista solo confirma.'}
      ${v.guardrails_aplicados.length ? `<br><b>Guardrails aplicados:</b> ${esc(v.guardrails_aplicados.join('; '))}` : ''}
    </div></div>
  </div>

  <div class="grid2">
    <div class="card"><h3>Razonamiento</h3><ol class="steps">${rec.razonamiento.map(s =>
      `<li><b>${esc(s.paso)}</b>${esc(s.conclusion)}<div>${s.evidencia.map(e => `<span class="ev">${esc(e)}</span>`).join('')}</div></li>`).join('')}</ol></div>
    <div>
      <div class="card"><h3>Errores operativos y fallas</h3>${rec.errores_operativos.length ? rec.errores_operativos.map(e =>
        `<div class="find"><span class="dot crit" style="margin-top:6px"></span><div><div class="t">${esc(e.tipo)} <span class="chip">${esc(e.responsable_sugerido)}</span></div><p>${esc(e.descripcion)}</p></div></div>`).join('') : '<p class="muted">Sin errores operativos detectados.</p>'}</div>
      <div class="card"><h3>Oportunidades de mejora</h3>${rec.oportunidades_mejora.length ? rec.oportunidades_mejora.map(m =>
        `<div class="find"><span class="chip ${m.impacto === 'alto' ? 'crit' : 'warn'}">${esc(m.impacto)}</span><div><div class="t">${esc(m.titulo)}</div><p>${esc(m.descripcion)}</p></div></div>`).join('') : '<p class="muted">—</p>'}</div>
    </div>
  </div>

  <div class="grid2">
    <div class="card"><h3>Políticas aplicadas (RAG + reglas)</h3>${rec.politicas_aplicadas.map(p =>
      `<div class="find"><span class="ev">${esc(p.id)}</span><p>${esc(p.como_aplica)}</p></div>`).join('') || '<p class="muted">—</p>'}</div>
    <div class="card"><h3>Casos similares</h3>${rec.casos_similares_usados.map(c =>
      `<div class="find"><span class="ev">${esc(c.id_caso)}</span><p>${esc(c.relevancia)}</p></div>`).join('') || '<p class="muted">—</p>'}</div>
  </div>

  <div class="grid2">
    <div class="card"><h3>Hallazgos del motor de reglas</h3>${r.hallazgos_reglas.map(h =>
      `<div class="find"><span class="chip ${sevClass(h.severidad)}">${esc(h.severidad)}</span><div><div class="t">${esc(h.regla)} ${h.politica ? `<span class="ev">${esc(h.politica)}</span>` : ''}</div><p>${esc(h.detalle)}</p></div></div>`).join('')}</div>
    <div>
      <div class="card"><h3>LLM-as-a-Judge</h3><div class="judge">${dims.map(([k, l]) =>
        `<span>${l}</span><span class="jb"><i style="width:${j[k] * 20}%"></i></span><b>${j[k]}</b>`).join('')}</div>
        ${j.problemas.length ? `<p class="muted small">${esc(j.problemas.join(' · '))}</p>` : ''}
        <p class="muted small">Citas no verificables: <b>${v.citas_no_verificables.length}</b>${v.alertas_entrada.length ? ' · alertas de entrada: ' + esc(v.alertas_entrada.join(', ')) : ''}</p></div>
      <div class="card"><h3>Próximos pasos</h3><ul style="margin:0;padding-left:18px">${rec.proximos_pasos.map(p => `<li>${esc(p)}</li>`).join('')}</ul></div>
    </div>
  </div>

  <div class="grid2">
    <div class="card"><h3>Borrador de respuesta al cliente</h3><p class="reply">${esc(rec.respuesta_cliente)}</p></div>
    <div class="card"><h3>Traza · ${esc(r.observabilidad.trace_id)}</h3>
      <div class="trace">${r.tool_calls.map(c => `<div>${c.ok ? '✓' : '✗'} ${esc(c.tool)}(${esc(Object.values(c.args).join(', ').slice(0, 60))})</div>`).join('')}</div>
      <p class="muted small">${r.observabilidad.spans} spans · ${r.observabilidad.llamadas_llm} llamadas LLM · ${r.observabilidad.tool_calls} tools · ${r.observabilidad.latencia_ms} ms · USD ${r.observabilidad.costo_usd} · ${esc(r.meta.modo)}${r.meta.cache_hit ? ' · cache hit' : ''}</p></div>
  </div>

  <div class="card"><h3>Decisión del analista (human-in-the-loop)</h3>
    ${fb ? `<p>Registrado: <b>${esc(fb.veredicto)}</b> → ${esc(fb.resolucion_final)} ${fb.comentario ? '· ' + esc(fb.comentario) : ''}</p>` : ''}
    <div class="grid2" style="margin:0">
      <label>Resolución final<select id="fb-res">${RES.map(x => `<option ${x === (fb?.resolucion_final || rec.resolucion_sugerida) ? 'selected' : ''}>${x}</option>`).join('')}</select></label>
      <label>Comentario (alimenta el RAG si corregís)<textarea id="fb-com" rows="2">${esc(fb?.comentario || '')}</textarea></label>
    </div>
    <div class="actions">
      <button class="btn primary" data-v="aceptada">Aceptar sugerencia</button>
      <button class="btn" data-v="modificada">Guardar con cambios</button>
      <button class="btn" data-v="rechazada">Rechazar</button>
      <button class="btn" id="fb-export">Exportar feedback (JSON)</button>
    </div>
    <p class="muted small">En producción estos botones hacen POST al webhook <code>/ciri/feedback</code> (workflow n8n 03). Acá se guardan en el navegador y se exportan.</p>
  </div>`;
  document.querySelectorAll('.actions [data-v]').forEach(b => b.onclick = () => {
    const v = b.dataset.v;
    const res = v === 'aceptada' ? rec.resolucion_sugerida : $('#fb-res').value;
    store.set('fb_' + r.id_analisis, {id_analisis: r.id_analisis, id_caso: r.caso.id_caso, veredicto: v, resolucion_final: res,
      comentario: $('#fb-com').value, ts: new Date().toISOString()});
    select(i);
  });
  $('#fb-export').onclick = () => {
    const all = DATA.map(x => store.get('fb_' + x.id_analisis)).filter(Boolean);
    const blob = new Blob([JSON.stringify(all, null, 2)], {type: 'application/json'});
    const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = 'feedback_analistas.json'; a.click();
  };
}
select(Math.min(store.get('ciri_case') ?? 0, DATA.length - 1));
"""
