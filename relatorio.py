"""Versão estática do painel em PDF, com os mesmos dados e cálculos da tela.

Uso: python relatorio.py [destino.pdf]
Monta uma página HTML com os gráficos e imprime em PDF com o Chrome instalado na máquina.
"""

from __future__ import annotations

import html
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import plotly.io as pio
from plotly.offline import get_plotlyjs

import analise
import coleta
import config
from analise import limites, mes_ano, num, reais

FOCO, REF = config.FOCO, config.REFERENCIA
LARGURA = 1047  # largura útil, em px, de uma folha A4 deitada com margem de 10 mm
CHROME = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "google-chrome",
    "chromium",
)
LOCALE = """Plotly.register({moduleType: 'locale', name: 'pt-BR', dictionary: {}, format: {
  days: ['domingo','segunda','terça','quarta','quinta','sexta','sábado'],
  shortDays: ['dom','seg','ter','qua','qui','sex','sáb'],
  months: ['janeiro','fevereiro','março','abril','maio','junho','julho','agosto','setembro','outubro','novembro','dezembro'],
  shortMonths: ['jan','fev','mar','abr','mai','jun','jul','ago','set','out','nov','dez'],
  date: '%d/%m/%Y', decimal: ',', thousands: '.'}});"""
CSS = """
@page { size: A4 landscape; margin: 10mm; }
* { box-sizing: border-box; }
body { margin: 0; width: 1047px; font: 12px/1.45 -apple-system, "Helvetica Neue", Arial, sans-serif; color: #1F2937; }
section { height: 716px; overflow: hidden; page-break-after: always; position: relative; }
section:last-child { page-break-after: auto; }
header { display: flex; justify-content: space-between; align-items: baseline;
         border-bottom: 2px solid #C2410C; padding-bottom: 5px; margin-bottom: 10px; }
h1 { font-size: 25px; margin: 0; } h2 { font-size: 18px; margin: 0; }
h3 { font-size: 12.5px; margin: 0 0 2px; color: #111827; }
header span, footer, .nota { color: #6B7280; font-size: 10.5px; }
footer { position: absolute; bottom: 0; left: 0; right: 0; border-top: 1px solid #E5E7EB; padding-top: 4px;
         display: flex; justify-content: space-between; }
.linha { display: flex; gap: 16px; } .linha > div { flex: 1; min-width: 0; }
.kpis { display: grid; grid-template-columns: repeat(5, 1fr); gap: 8px; margin-bottom: 10px; }
.kpi { border: 1px solid #E5E7EB; border-radius: 6px; padding: 7px 10px; }
.kpi .r { color: #6B7280; font-size: 10.5px; } .kpi .v { font-size: 19px; font-weight: 600; }
.kpi .d { color: #4B5563; font-size: 10.5px; }
.aviso { background: #FEF3C7; border-left: 3px solid #D97706; padding: 5px 9px; margin: 0 0 5px; }
.ok { background: #ECFDF5; border-left: 3px solid #059669; padding: 5px 9px; margin: 0 0 5px; }
table { border-collapse: collapse; width: 100%; font-size: 11px; }
th { text-align: left; color: #6B7280; font-weight: 600; border-bottom: 1px solid #D1D5DB; padding: 3px 6px; }
td { border-bottom: 1px solid #F0F1F3; padding: 3px 6px; } td.n, th.n { text-align: right; }
ul { margin: 4px 0 8px; padding-left: 18px; } li { margin-bottom: 3px; } p { margin: 0 0 7px; }
.capa { font-size: 13px; color: #374151; margin: 4px 0 10px; }
"""


# ---------------------------------------------------------------- peças da página


def _e(texto) -> str:
    return html.escape(str(texto))


def _grafico(
    fig: go.Figure,
    largura: int,
    altura: int,
    eixo_y: str | None = None,
    legenda_embaixo: bool = False,
) -> str:
    fig.update_layout(
        template="plotly_white",
        width=largura,
        height=altura,
        margin=dict(l=46, r=10, t=24, b=26),
        separators=",.",
        legend=dict(
            orientation="h", yanchor="bottom", y=1.0, x=0, title=None, traceorder="normal"
        ),
        font=dict(size=11, color="#1F2937"),
    )
    if legenda_embaixo:
        fig.update_layout(legend=dict(yanchor="top", y=-0.1), margin=dict(t=8, b=74))
    fig.update_yaxes(title=eixo_y, gridcolor="#EEF0F2", zeroline=False)
    fig.update_xaxes(showgrid=False, ticklabelstandoff=7)
    return pio.to_html(
        fig,
        include_plotlyjs=False,
        full_html=False,
        config={"staticPlot": True, "locale": "pt-BR"},
    )


def _kpi(rotulo: str, valor: str, detalhe: str = "") -> str:
    return (
        f'<div class="kpi"><div class="r">{_e(rotulo)}</div><div class="v">{_e(valor)}</div>'
        f'<div class="d">{_e(detalhe)}</div></div>'
    )


def _tabela(colunas: list[str], linhas: list[list], numericas: int = 1) -> str:
    """Tabela HTML; as colunas a partir de `numericas` ficam alinhadas à direita."""

    def celula(tag: str, i: int, valor) -> str:
        classe = ' class="n"' if i >= numericas else ""
        return f"<{tag}{classe}>{_e(valor)}</{tag}>"

    cabeca = "".join(celula("th", i, c) for i, c in enumerate(colunas))
    corpo = "".join(
        "<tr>" + "".join(celula("td", i, v) for i, v in enumerate(linha)) + "</tr>"
        for linha in linhas
    )
    return f"<table><tr>{cabeca}</tr>{corpo}</table>"


def _transparente(cor: str, alfa: float) -> str:
    r, g, b = (int(cor[i : i + 2], 16) for i in (1, 3, 5))
    return f"rgba({r},{g},{b},{alfa})"


# ---------------------------------------------------------------- páginas


def _resumo(d: dict) -> str:
    horario, diario, ear, ena, cortes, carga = (
        d[k] for k in ("horario", "diario", "ear", "ena", "cortes", "carga")
    )
    hoje, ultimo, mes_ini, mes_fim, mes_ant = (
        d[k] for k in ("hoje", "ultimo", "mes_ini", "mes_fim", "mes_ant")
    )

    def media(sub, ini, fim):
        x = diario[
            (diario["sub"] == sub) & (diario["dia"] >= ini) & (diario["dia"] <= fim)
        ]
        return (
            (x["preco"] * x["horas"]).sum() / x["horas"].sum()
            if len(x)
            else float("nan")
        )

    def no_dia(sub, dia):
        return diario.loc[
            (diario["sub"] == sub) & (diario["dia"] == dia), "preco"
        ].mean()

    fim_ant = mes_ini - pd.Timedelta(days=1)
    m_foco, m_ref = media(FOCO, mes_ini, mes_fim), media(REF, mes_ini, mes_fim)
    a_foco, a_ref = media(FOCO, mes_ant, fim_ant), media(REF, mes_ant, fim_ant)
    no_mes = horario[
        (horario["sub"] == FOCO)
        & (horario["dia"] >= mes_ini)
        & (horario["dia"] <= mes_fim)
    ]
    rot = mes_ano(mes_ini)
    p_dia = no_dia(FOCO, ultimo)
    cartoes = [
        _kpi(
            f"Preço {FOCO} em {ultimo:%d/%m}",
            reais(p_dia),
            num(
                p_dia - no_dia(FOCO, ultimo - pd.Timedelta(days=1)),
                2,
                sufixo=" vs dia anterior",
            ),
        ),
        _kpi(
            f"Média {FOCO}, {rot}",
            reais(m_foco),
            num(m_foco - a_foco, 2, sufixo=" vs mês anterior"),
        ),
        _kpi(
            f"Média {REF}, {rot}",
            reais(m_ref),
            num(m_ref - a_ref, 2, sufixo=" vs mês anterior"),
        ),
        _kpi(
            f"Spread {FOCO} − {REF}, {rot}",
            reais(m_foco - m_ref),
            num((m_foco - m_ref) - (a_foco - a_ref), 2, sufixo=" vs mês anterior"),
        ),
        _kpi(
            f"Horas do {FOCO} no piso, {rot}",
            num(100 * no_mes["no_piso"].mean(), 0, sufixo="%"),
            f"piso {reais(limites(mes_ini.year)[0])}",
        ),
    ]
    for sub in (FOCO, REF):
        e = ear[ear["sub"] == sub].sort_values("data")
        atual = e["ear_pct"].iloc[-1]
        semana = e.loc[
            e["data"] <= e["data"].iloc[-1] - pd.Timedelta(days=7), "ear_pct"
        ].iloc[-1]
        cartoes.append(
            _kpi(
                f"Reservatórios {sub}, {e['data'].iloc[-1]:%d/%m}",
                num(atual, 1, sufixo="%"),
                num(atual - semana, 1, sufixo=" p.p. em 7 dias"),
            )
        )
    n = ena[ena["sub"] == FOCO].sort_values("data").tail(14)["ena_pct_mlt"]
    cartoes.append(
        _kpi(
            f"Afluência {FOCO}, 7 dias (% da média histórica)",
            num(n.tail(7).mean(), 0, sufixo="%"),
            num(n.tail(7).mean() - n.head(7).mean(), 0, sufixo=" p.p. vs 7 dias antes"),
        )
    )
    k = cortes[(cortes["sub"] == FOCO) & (cortes["data"] >= mes_ini)]
    corte = k[[c for c in k.columns if c.startswith("corte_")]].sum().sum()
    potencial = corte + k["geracao_mwh"].sum()
    cartoes.append(
        _kpi(
            f"Cortes eólicos e solares {FOCO}, {rot}",
            num(corte / 1000, 0, sufixo=" GWh"),
            num(
                100 * corte / potencial if potencial else None,
                1,
                sufixo="% do potencial",
            ),
        )
    )
    g = carga[carga["sub"] == FOCO].set_index("data")["carga_mwmed"].sort_index()
    ano_antes = g[
        (g.index > g.index.max() - pd.Timedelta(days=371))
        & (g.index <= g.index.max() - pd.Timedelta(days=364))
    ]
    cartoes.append(
        _kpi(
            f"Carga {FOCO}, 7 dias (MWmed)",
            num(g.tail(7).mean(), 0),
            num(
                100 * (g.tail(7).mean() / ano_antes.mean() - 1),
                1,
                sufixo="% vs um ano antes",
            ),
        )
    )

    avisos = [t for _, t in analise.alertas_mercado(horario, diario, ear, hoje)]
    blocos = (
        "".join(f'<div class="aviso">{_e(t)}</div>' for t in avisos)
        or '<div class="ok">Nenhum alerta de mercado ativo.</div>'
    )

    fig = go.Figure()
    janela = diario[
        (diario["dia"] > ultimo - pd.DateOffset(months=12)) & (diario["horas"] == 24)
    ]
    for sub in (REF, FOCO):
        x = janela[janela["sub"] == sub]
        fig.add_trace(
            go.Scatter(
                x=x["dia"],
                y=x["preco"],
                name=config.SUBS[sub],
                mode="lines",
                line=dict(color=config.CORES[sub], width=1.6),
            )
        )
    return (
        f'<p class="capa">Versão estática do painel que acompanha preços e fundamentos do mercado livre de energia, '
        f"com foco no submercado Nordeste. Os dados vêm de fontes públicas (CCEE, ONS, ANEEL, Banco Central) e são "
        f"coletados automaticamente; o painel interativo traz as mesmas visões com filtros e histórico desde 2021.</p>"
        f'<div class="kpis">{"".join(cartoes)}</div>{blocos}'
        f"<h3>Preço médio diário (PLD), últimos 12 meses, R$/MWh</h3>{_grafico(fig, LARGURA, 322)}"
    )


def _curto(d: dict) -> str:
    horario, diario, ultimo, mes_ini = (
        d["horario"],
        d["diario"],
        d["ultimo"],
        d["mes_ini"],
    )
    inicio = ultimo - pd.Timedelta(days=89)
    perfil = analise.perfil_horario(horario, FOCO, inicio, ultimo)
    fig = go.Figure()
    for nome, cor in (
        ("Segunda a sexta", config.CORES[FOCO]),
        ("Sábado e domingo", "#94A3B8"),
    ):
        if nome in perfil:
            fig.add_trace(
                go.Scatter(
                    x=perfil.index,
                    y=perfil[nome],
                    name=nome,
                    mode="lines+markers",
                    line=dict(color=cor, width=2),
                    marker=dict(size=4),
                )
            )
    fig.update_xaxes(dtick=2, title="hora do dia")
    por_perfil = analise.preco_por_perfil(horario, FOCO, inicio, ultimo)
    base = por_perfil.iloc[0]
    linhas = [
        [nome, reais(v), num(100 * (v / base - 1), 0, sufixo="%")]
        for nome, v in por_perfil.items()
    ]

    f = analise.fechamento_mes(horario, diario, FOCO, mes_ini)
    h = horario[horario["sub"] == FOCO]
    dias = sorted(h["dia"].unique())[-2:]
    fig2 = go.Figure()
    for dia, cor, traco in zip(dias, ("#94A3B8", config.CORES[FOCO]), ("dot", "solid")):
        x = h[h["dia"] == dia]
        fig2.add_trace(
            go.Scatter(
                x=x["hora"].dt.hour,
                y=x["preco"],
                name=f"{pd.Timestamp(dia):%d/%m}",
                mode="lines",
                line=dict(color=cor, width=2, dash=traco, shape="hv"),
            )
        )
    fig2.update_xaxes(dtick=2, title="hora do dia")
    fig2.update_yaxes(rangemode="tozero")
    cartoes = "".join(
        [
            _kpi(
                f"Média de {mes_ano(mes_ini)} até agora",
                reais(f["conhecido"]),
                f"até {f['ate']:%d/%m %Hh}" if f["ate"] is not None else "",
            ),
            _kpi(
                "Projeção de fechamento",
                reais(f["projecao"]),
                (
                    f"faixa {reais(f['baixo'])} a {reais(f['alto'])}"
                    if round(f["alto"] - f["baixo"], 2) > 0
                    else "últimos 7 dias todos no mesmo preço"
                ),
            ),
            _kpi(
                "Horas que faltam no mês",
                num(f["faltam"], 0),
                f"de {num(f['total'], 0)} horas",
            ),
        ]
    )
    meio = LARGURA // 2 - 8
    return (
        '<div class="linha"><div>'
        f"<h3>Preço por hora do dia no {FOCO}, últimos 90 dias, R$/MWh</h3>{_grafico(fig, meio, 300)}"
        "</div><div>"
        f"<h3>Quanto cada perfil de consumo pagou em média (90 dias)</h3>"
        f"{_tabela(['Perfil de consumo', 'R$/MWh', 'vs carga constante'], linhas)}"
        '<p class="nota" style="margin-top:8px">O preço da energia muda a cada hora. Quem consome mais no início da noite '
        "paga acima da média; quem consome nas horas de sol paga menos. A tabela mostra o efeito do perfil de consumo "
        "sobre o custo de ficar exposto ao preço de curto prazo. Feriados contam como dias úteis.</p>"
        "</div></div>"
        '<div class="linha" style="margin-top:8px"><div>'
        f"<h3>PLD hora a hora no {FOCO}: último dia publicado e o anterior, R$/MWh</h3>{_grafico(fig2, meio, 262)}"
        "</div><div>"
        f"<h3>Fechamento do mês no {FOCO}</h3>"
        f'<div class="kpis" style="grid-template-columns:repeat(3,1fr)">{cartoes}</div>'
        '<p class="nota">A CCEE publica o preço de cada hora do dia seguinte no início da noite. A projeção de fechamento '
        "aplica às horas que faltam a média dos últimos 7 dias; é uma extrapolação simples, não um modelo de preço. "
        "O painel também mostra a programação do ONS para o dia seguinte (demanda e geração por fonte).</p>"
        "</div></div>"
    )


def _fundamentos(d: dict) -> str:
    ear, ena, cortes, hoje = d["ear"], d["ena"], d["cortes"], d["hoje"]
    meio = LARGURA // 2 - 8
    partes = []
    for sub in (FOCO, REF):
        e = ear[ear["sub"] == sub].sort_values("data")
        fig = go.Figure()
        anos = [hoje.year - 2, hoje.year - 1, hoje.year]
        for ano, cor, larg in zip(
            anos, ("#CBD5E1", "#94A3B8", config.CORES[sub]), (1.4, 1.4, 2.4)
        ):
            x = e[e["data"].dt.year == ano]
            # mesmo eixo para os três anos: dia e mês projetados em um ano de referência
            eixo = pd.to_datetime("2024-" + x["data"].dt.strftime("%m-%d"))
            fig.add_trace(
                go.Scatter(
                    x=eixo,
                    y=x["ear_pct"],
                    name=str(ano),
                    mode="lines",
                    line=dict(color=cor, width=larg),
                )
            )
        fig.update_xaxes(tickformat="%b", dtick="M1")
        fig.update_yaxes(range=[0, 100])
        partes.append(
            f"<h3>Reservatórios do {config.SUBS[sub]}, % da capacidade</h3>{_grafico(fig, meio, 290)}"
        )

    n = (
        ena[ena["sub"] == FOCO]
        .sort_values("data")
        .set_index("data")["ena_pct_mlt"]
        .rolling(30)
        .mean()
    )
    n = n[n.index > hoje - pd.DateOffset(months=24)]
    fig3 = go.Figure(
        go.Scatter(
            x=n.index,
            y=n,
            name="Afluência, média de 30 dias",
            mode="lines",
            line=dict(color="#2563EB", width=2),
        )
    )
    fig3.add_hline(y=100, line=dict(color="#9CA3AF", dash="dot", width=1))
    fig3.update_layout(showlegend=False)

    k = cortes[
        (cortes["sub"] == FOCO) & (cortes["data"] > hoje - pd.DateOffset(months=24))
    ]
    mensal = (
        k.assign(mes=k["data"].dt.to_period("M").dt.to_timestamp())
        .groupby("mes")
        .sum(numeric_only=True)
    )
    fig4 = go.Figure()
    for chave, nome in config.NOMES_CORTE.items():
        fig4.add_trace(
            go.Bar(
                x=mensal.index,
                y=mensal[f"corte_{chave.lower()}_mwh"] / 1000,
                name=nome,
                marker_color=config.CORES_CORTE[chave],
            )
        )
    fig4.update_layout(barmode="stack")
    return (
        f'<div class="linha"><div>{partes[0]}</div><div>{partes[1]}</div></div>'
        '<div class="linha" style="margin-top:6px"><div>'
        f"<h3>Chuva convertida em energia no {FOCO} (afluência), % da média histórica</h3>{_grafico(fig3, meio, 268)}"
        "</div><div>"
        f"<h3>Geração eólica e solar cortada no {FOCO}, GWh por mês</h3>{_grafico(fig4, meio, 268)}"
        "</div></div>"
        '<p class="nota">Reservatórios cheios e sobra de vento e sol empurram o preço para o piso; reservatórios baixos e '
        "pouca chuva puxam o preço para cima. O painel traz ainda carga, geração por fonte e intercâmbio entre regiões.</p>"
    )


def _futuro(d: dict) -> str:
    r_todos = d["newave"]
    pmo = r_todos["pmo"].max()
    r = r_todos[(r_todos["pmo"] == pmo) & (r_todos["sub"] == FOCO)].sort_values("mes")
    cor = config.CORES[FOCO]

    def no_pld(tabela, coluna):
        return tabela[coluna].clip(tabela["piso"], tabela["teto"])

    fig = go.Figure()
    for alto, baixo, alfa, nome in (
        ("p90", "p10", 0.12, "Entre P10 e P90"),
        ("p75", "p25", 0.22, "Entre P25 e P75"),
    ):
        fig.add_trace(
            go.Scatter(
                x=r["mes"],
                y=no_pld(r, baixo),
                mode="lines",
                line=dict(width=0),
                showlegend=False,
            )
        )
        fig.add_trace(
            go.Scatter(
                x=r["mes"],
                y=no_pld(r, alto),
                mode="lines",
                line=dict(width=0),
                name=nome,
                fill="tonexty",
                fillcolor=_transparente(cor, alfa),
            )
        )
    fig.add_trace(
        go.Scatter(
            x=r["mes"],
            y=no_pld(r, "median"),
            name="Mediana",
            mode="lines",
            line=dict(color=cor, width=1.5, dash="dot"),
        )
    )
    fig.add_trace(
        go.Scatter(
            x=r["mes"],
            y=r["pld_esperado"],
            name="PLD esperado",
            mode="lines",
            line=dict(color=cor, width=2.6),
        )
    )
    anteriores = sorted(r_todos["pmo"].unique())[:-1]
    if anteriores:
        ant = r_todos[
            (r_todos["pmo"] == anteriores[-1]) & (r_todos["sub"] == FOCO)
        ].sort_values("mes")
        fig.add_trace(
            go.Scatter(
                x=ant["mes"],
                y=ant["pld_esperado"],
                mode="lines",
                name=f"PLD esperado, edição de {mes_ano(pd.Timestamp(anteriores[-1]))}",
                line=dict(color="#6B7280", width=1.3, dash="dash"),
            )
        )

    linhas = []
    atual = r_todos[r_todos["pmo"] == pmo]
    for ano in sorted(r["mes"].dt.year.unique()):
        a = atual[atual["mes"].dt.year == ano]
        f, s = a[a["sub"] == FOCO], a[a["sub"] == REF]
        linhas.append(
            [
                f"{ano} ({len(f)} {'mês' if len(f) == 1 else 'meses'})" if len(f) < 12 else str(ano),
                reais(f["pld_esperado"].mean(), 0),
                reais(s["pld_esperado"].mean(), 0),
                reais(no_pld(f, "median").mean(), 0),
                f"{num(no_pld(f, 'p10').mean(), 0)} a {num(no_pld(f, 'p90').mean(), 0)}",
            ]
        )
    return (
        f"<h3>Projeção de preço no {FOCO} pelo modelo oficial de operação (NEWAVE, ONS), edição de "
        f"{mes_ano(pd.Timestamp(pmo))}, R$/MWh</h3>{_grafico(fig, LARGURA, 410)}"
        '<div class="linha" style="margin-top:8px"><div style="flex:1.25">'
        f"{_tabela(['Ano', f'PLD esperado {FOCO}', f'PLD esperado {REF}', f'Mediana {FOCO}', f'P10 a P90 {FOCO}'], linhas)}"
        '</div><div><p class="nota">Como ler: o modelo simula milhares de cenários de chuva; a faixa mostra onde o preço '
        "cai na maioria deles e a linha cheia é a média, já com piso e teto do PLD. É a visão do modelo usado pelo "
        "operador, não um preço de contrato, e o valor esperado é uma aproximação feita a partir dos percentis "
        "publicados.</p>"
        '<p class="nota">O que falta aqui: a curva de mercado (preços de contratos para os próximos anos), publicada pela '
        "Dcide e pela BBCE mediante assinatura. O painel já tem o lugar reservado para ela; ligar depende de contratar "
        "ou obter autorização de uso.</p></div></div>"
    )


def _custos(d: dict) -> str:
    enc, tusd, horario, mes_ini = d["encargos"], d["tusd"], d["horario"], d["mes_ini"]
    apurado = enc[enc["eer_rs_mwh"].notna()].sort_values("mes")
    e, u12 = apurado.tail(24), apurado.tail(12)
    fig = go.Figure()
    fig.add_trace(
        go.Bar(
            x=e["mes"],
            y=e["eer_rs_mwh"],
            name="Energia de reserva (EER)",
            marker_color="#0F766E",
        )
    )
    fig.add_trace(
        go.Bar(
            x=e["mes"],
            y=e["ess_pago_rs_mwh"],
            name="Serviços do sistema, pago (ESS)",
            marker_color="#B45309",
        )
    )
    fig.add_trace(
        go.Scatter(
            x=e["mes"],
            y=e["ess_apurado_rs_mwh"],
            name="ESS apurado, antes do alívio",
            mode="lines",
            line=dict(color="#B45309", dash="dot", width=1.6),
        )
    )
    fig.update_layout(barmode="stack")

    energia = horario[
        (horario["sub"] == FOCO)
        & (horario["hora"] >= mes_ini - pd.DateOffset(months=12))
        & (horario["hora"] < mes_ini)
    ]["preco"].mean()
    perda = u12["perda_consumo_pct"].mean()
    generica = tusd[
        (tusd["detalhe"] == "Não se aplica") & (tusd["acessante"] == "Não se aplica")
    ]
    opcoes = (
        generica[["subgrupo", "modalidade"]]
        .drop_duplicates()
        .sort_values(["subgrupo", "modalidade"])
    )
    nomes, colunas = [], {}
    cores = {
        "Energia": config.CORES[FOCO],
        "Perdas da Rede Básica": "#FDBA74",
        "Energia de reserva (EER)": "#0F766E",
        "Serviços do sistema (ESS pago)": "#B45309",
        "Uso da rede, energia": "#1D4ED8",
        "Uso da rede, demanda": "#93C5FD",
    }
    for sg, mod in opcoes.itertuples(index=False):
        uso = analise.tarifa_uso(
            tusd, sg, mod, config.CUSTO_FATOR_CARGA, config.CUSTO_PARCELA_PONTA
        )
        valores = [
            energia,
            energia * perda / 100,
            u12["eer_rs_mwh"].mean(),
            u12["ess_pago_rs_mwh"].mean(),
            uso["energia"],
            uso["demanda"],
        ]
        if any(pd.isna(v) for v in valores):
            continue
        nomes.append(f"{sg} {mod}")
        for chave, v in zip(cores, valores):
            colunas.setdefault(chave, []).append(v)
    fig2 = go.Figure()
    for chave, cor_c in cores.items():
        fig2.add_trace(
            go.Bar(
                y=nomes,
                x=colunas[chave],
                name=chave,
                orientation="h",
                marker_color=cor_c,
            )
        )
    totais = [sum(colunas[c][i] for c in cores) for i in range(len(nomes))]
    fig2.add_trace(
        go.Scatter(
            y=nomes,
            x=totais,
            mode="text",
            text=[f"  {reais(t, 0)}" for t in totais],
            textposition="middle right",
            showlegend=False,
        )
    )
    fig2.update_layout(barmode="stack")
    fig2.update_xaxes(range=[0, max(totais) * 1.14])
    fig2.update_yaxes(autorange="reversed")
    meio = LARGURA // 2 - 8
    return (
        '<div class="linha"><div>'
        f"<h3>Encargos cobrados de todo consumidor, R$/MWh</h3>{_grafico(fig, meio, 400)}"
        f'<p class="nota">Nos 12 meses até {mes_ano(u12["mes"].iloc[-1])}, a energia de reserva custou em média '
        f"{reais(u12['eer_rs_mwh'].mean())}/MWh. Os serviços do sistema custaram {reais(u12['ess_pago_rs_mwh'].mean())}/MWh "
        f"ao consumidor, contra {reais(u12['ess_apurado_rs_mwh'].mean())} apurado: a diferença vem sendo coberta por "
        "sobras financeiras do mercado. Se a sobra acabar, o valor apurado passa a ser cobrado. "
        "O encargo de reserva de capacidade não está nos dados abertos e ficou fora.</p>"
        "</div><div>"
        f"<h3>Custo total de referência por nível de tensão (Coelba), R$/MWh, sem impostos</h3>{_grafico(fig2, meio, 400, legenda_embaixo=True)}"
        f'<p class="nota">Premissas: energia a {reais(energia)}/MWh (média do PLD do {FOCO} em 12 meses, não é preço de '
        f"contrato), perdas de {num(perda, 1)}%, fator de carga de {num(config.CUSTO_FATOR_CARGA, 2)} e "
        f"{num(100 * config.CUSTO_PARCELA_PONTA, 0)}% do consumo no horário de ponta. O subgrupo de conexão da unidade "
        "ainda precisa ser confirmado; ele muda o custo de uso da rede mais do que qualquer outro item.</p>"
        "</div></div>"
    )


def _fontes(d: dict) -> str:
    status = d["status"]
    linhas = []
    for nome, rotulo in coleta.ROTULOS.items():
        info = status.get(nome)
        if not info:
            continue
        ultimo = (
            pd.Timestamp(info["ultimo_dado"]).strftime("%d/%m/%Y")
            if info.get("ultimo_dado")
            else "–"
        )
        estado = {
            "ok": "em dia",
            "desativada": "desligada",
            "erro": "com erro",
            "bloqueada": "bloqueada",
        }.get(info["estado"], info["estado"])
        linhas.append([rotulo, ultimo, estado])
    return (
        '<div class="linha"><div style="flex:1.15">'
        "<h3>Fontes ligadas hoje</h3>"
        f"{_tabela(['Fonte', 'Último dado', 'Situação'], linhas, numericas=3)}"
        '<p class="nota" style="margin-top:6px">A coleta roda sozinha a cada 2 horas enquanto o painel está aberto. '
        "Todas as fontes ligadas são públicas e gratuitas.</p>"
        "</div><div>"
        "<h3>O que o painel já faz</h3><ul>"
        "<li>Preço oficial hora a hora dos quatro submercados, com histórico desde 2021.</li>"
        "<li>Preço do dia seguinte, projeção de fechamento do mês e perfil de preço por hora.</li>"
        "<li>Reservatórios, chuva, carga, geração por fonte, cortes de eólica e solar e intercâmbio.</li>"
        "<li>Projeção de preço até 2030 pelo modelo oficial e encargos apurados pela CCEE.</li>"
        "<li>Custo total por MWh com tarifa de uso da Coelba, alertas e resumo diário em texto.</li>"
        "<li>Risco de contraparte (alavancagem e desligamento de comercializadoras), risco hidrológico, "
        "consumo por ramo, custo das térmicas, El Niño e preço sombra.</li></ul>"
        "<h3>O que depende de decisão</h3><ul>"
        "<li>Curva de preços de mercado (Dcide ou BBCE): é paga; a tabela da BBCE de agosto de 2026 indica "
        "R$ 1.990 por mês no plano profissional.</li>"
        "<li>Envio de alertas e do resumo diário por Teams ou e-mail: pronto, falta definir o destino.</li>"
        "<li>Hospedagem para o painel ficar no ar 24 horas e acessível ao time.</li>"
        "<li>Incluir os contratos da empresa para medir exposição e marcação a mercado.</li>"
        "<li>Confirmar o subgrupo de conexão para o custo total.</li></ul>"
        "</div></div>"
    )


# ---------------------------------------------------------------- montagem


def montar_html() -> str:
    horario, diario, oficial = analise.precos()
    hoje = pd.Timestamp(coleta.agora().date())
    completos = diario[diario["horas"] == 24]
    ultimo = completos.loc[completos["sub"] == FOCO, "dia"].max()
    mes_ini = hoje.replace(day=1)
    d = dict(
        horario=horario,
        diario=diario,
        hoje=hoje,
        ultimo=ultimo,
        mes_ini=mes_ini,
        mes_fim=min(ultimo, mes_ini + pd.offsets.MonthEnd(0)),
        mes_ant=mes_ini - pd.offsets.MonthBegin(1),
        ear=analise.ler("ear"),
        ena=analise.ler("ena"),
        cortes=analise.ler("cortes"),
        carga=analise.ler("carga"),
        encargos=analise.ler("encargos"),
        tusd=analise.ler("tusd"),
        newave=analise.newave_resumo(analise.ler("newave")),
        status=coleta.ler_status(),
    )
    paginas = [
        ("Mercado livre de energia · Nordeste", _resumo),
        ("Curto prazo: o preço de hoje, de amanhã e do mês", _curto),
        ("Fundamentos: o que move o preço", _fundamentos),
        ("Preço futuro: projeção oficial até 2030", _futuro),
        ("Custos além da energia: encargos e uso da rede", _custos),
        ("Como funciona e próximos passos", _fontes),
    ]
    origem = (
        "PLD horário oficial da CCEE"
        if oficial
        else "CMO do ONS com piso e teto do PLD"
    )
    marca = f"Preços até {ultimo:%d/%m/%Y} · gerado em {coleta.agora():%d/%m/%Y %H:%M}"
    corpo = []
    for i, (titulo, funcao) in enumerate(paginas, 1):
        cabeca = f"<h1>{_e(titulo)}</h1>" if i == 1 else f"<h2>{_e(titulo)}</h2>"
        corpo.append(
            f"<section><header>{cabeca}<span>{_e(marca)}</span></header>{funcao(d)}"
            f"<footer><span>Painel de energia · preço mostrado: {_e(origem)}</span>"
            f"<span>{i} de {len(paginas)}</span></footer></section>"
        )
    return (
        '<!DOCTYPE html><html lang="pt-BR"><head><meta charset="utf-8"><title>Painel de energia</title>'
        f"<style>{CSS}</style><script>{get_plotlyjs()}</script><script>{LOCALE}</script></head><body>{''.join(corpo)}</body></html>"
    )


def _chrome() -> str:
    for caminho in CHROME:
        achado = caminho if Path(caminho).exists() else shutil.which(caminho)
        if achado:
            return achado
    raise RuntimeError("Chrome, Chromium ou Edge não encontrado para imprimir o PDF")


def gerar(destino: Path | None = None) -> Path:
    destino = (
        destino
        or config.RAIZ / "relatorios" / f"painel-energia-{coleta.agora():%Y-%m-%d}.pdf"
    )
    destino.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as pasta:
        pagina = Path(pasta) / "painel.html"
        pagina.write_text(montar_html(), encoding="utf-8")
        saida = Path(pasta) / "painel.pdf"
        subprocess.run(
            [
                _chrome(),
                "--headless=new",
                "--disable-gpu",
                "--no-first-run",
                "--no-pdf-header-footer",
                f"--user-data-dir={Path(pasta) / 'perfil'}",
                "--virtual-time-budget=15000",
                f"--print-to-pdf={saida}",
                pagina.as_uri(),
            ],
            check=True,
            capture_output=True,
            timeout=180,
        )
        shutil.move(saida, destino)
    return destino


if __name__ == "__main__":
    print(gerar(Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else None))
