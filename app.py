"""Painel de mercado livre de energia com foco no Nordeste (fontes públicas).

Rodar: streamlit run app.py
Enquanto o painel está no ar, a coleta roda sozinha a cada config.INTERVALO_COLETA_H horas.
"""

from __future__ import annotations

import threading
import time
from datetime import datetime

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import alertas
import analise
import secoes
import coleta
import config
from analise import limites, mes_ano, num, reais

st.set_page_config(page_title="Mercado livre de energia · Nordeste", layout="wide")

# Aparência: abas em botão, presas no topo; indicadores em cartão; menos espaço acima do título.
ESTILO = """<style>
[data-testid="stMainBlockContainer"]{padding-top:4.5rem;padding-bottom:4rem}
[data-testid="stAppDeployButton"]{display:none}
h1{font-size:1.9rem!important;padding:0 0 .25rem!important}
[data-testid="stTabs"] [role="tablist"]{position:sticky;top:3.75rem;z-index:50;gap:6px;padding:8px 2px;background:#fff;border-bottom:1px solid #e5e7eb}
[data-testid="stTab"]{height:auto;padding:7px 14px;border:1px solid #e5e7eb;border-radius:8px;background:#fff}
[data-testid="stTab"] p{font-size:15px;font-weight:600;color:#374151}
[data-testid="stTab"]:hover{background:#fff7ed;border-color:#fdba74}
[data-testid="stTab"][aria-selected="true"]{background:#c2410c;border-color:#c2410c}
[data-testid="stTab"][aria-selected="true"] p{color:#fff}
[data-testid="stMetric"]{height:100%;padding:10px 14px;border:1px solid #e5e7eb;border-radius:8px;background:#fff}
[data-testid="stTabPanel"]>[data-testid="stVerticalBlock"]>[data-testid="stElementContainer"]:has(h5),
[data-testid="stTabPanel"]>[data-testid="stVerticalBlock"]>[data-testid="stLayoutWrapper"]:has([data-testid="stColumn"] h5){margin-top:.9rem;padding-top:1.1rem;border-top:1px solid #e5e7eb}
[data-testid="stTabPanel"]>[data-testid="stVerticalBlock"]>:first-child,
[data-testid="stTabPanel"]>[data-testid="stVerticalBlock"]>[data-testid="stElementContainer"]:first-child:not(:has(h5))+*{margin-top:0!important;padding-top:0!important;border-top:0!important}
[data-testid="stTabPanel"]>[data-testid="stVerticalBlock"]>[data-testid="stElementContainer"]:has(hr){display:none}
[data-testid="stColumn"] h5{font-size:1.05rem}
</style>"""
if not config.ESTATICO:
    st.html(ESTILO)

FOCO, REF = config.FOCO, config.REFERENCIA
MESES = analise.MESES


# ---------------------------------------------------------------- coleta automática


def _falta_dia_seguinte() -> bool:
    """True entre uma hora antes e três depois da hora do resumo, enquanto o PLD de amanhã não chegou."""
    agora = coleta.agora()
    if not config.RESUMO_HORA - 1 <= agora.hour <= config.RESUMO_HORA + 3:
        return False
    ultimo = (coleta.ler_status().get("pld") or {}).get("ultimo_dado")
    return not ultimo or pd.Timestamp(ultimo).date() <= agora.date()


@st.cache_resource
def _agendador() -> threading.Thread:
    def ciclo():
        voltas = 0
        while True:
            try:
                if coleta.desatualizado(config.INTERVALO_COLETA_H):
                    coleta.coletar(log=lambda _: None)
                elif voltas % 3 == 0 and _falta_dia_seguinte():
                    # perto da hora do resumo, busca o PLD e a programação de amanhã a cada 30 minutos
                    coleta.coletar(["pld", "dessem"], log=lambda _: None)
            except Exception:
                pass
            voltas += 1
            time.sleep(600)

    tarefa = threading.Thread(target=ciclo, daemon=True, name="coleta-automatica")
    tarefa.start()
    return tarefa


if not config.ESTATICO and not (config.DADOS / "cmo.parquet").exists():
    with st.spinner(
        "Primeira carga do histórico das fontes públicas (alguns minutos)…"
    ):
        coleta.coletar(log=lambda _: None)
if not config.ESTATICO:
    _agendador()


# ---------------------------------------------------------------- leitura e formatação


@st.cache_data(show_spinner=False)
def _carregar(caminho: str, versao: float) -> pd.DataFrame:
    return pd.read_parquet(caminho)


def dados(nome: str) -> pd.DataFrame | None:
    caminho = config.DADOS / f"{nome}.parquet"
    return (
        _carregar(str(caminho), caminho.stat().st_mtime) if caminho.exists() else None
    )


@st.cache_data(show_spinner=False)
def precos(versao: float) -> tuple[pd.DataFrame, pd.DataFrame, bool]:
    return analise.precos()


@st.cache_data(show_spinner=False)
def projecao_newave(versao: float) -> pd.DataFrame:
    return analise.newave_resumo(pd.read_parquet(config.DADOS / "newave.parquet"))


def transparente(cor: str, alfa: float) -> str:
    r, g, b = (int(cor[i : i + 2], 16) for i in (1, 3, 5))
    return f"rgba({r},{g},{b},{alfa})"


def grafico(
    fig: go.Figure, altura: int = 330, eixo_y: str | None = None, unificado: bool = True
) -> None:
    fig.update_layout(
        template="plotly_white",
        height=altura,
        margin=dict(l=8, r=8, t=28, b=8),
        separators=",.",
        hovermode="x unified" if unificado else "closest",
        legend=dict(orientation="h", yanchor="bottom", y=1.0, x=0, title=None),
        font=dict(size=13),
        hoverlabel=dict(font_size=12),
    )
    fig.update_yaxes(title=eixo_y, gridcolor="#EEF0F2", zeroline=False)
    fig.update_xaxes(showgrid=False)
    idioma = {"locale": "pt-BR", "locales": {"pt-BR": {"dictionary": {}, "format": analise.FORMATO_PT}}}
    st.plotly_chart(fig, width="stretch", config={"displayModeBar": False, **idioma})


def tabela(df: pd.DataFrame, **kwargs) -> None:
    st.dataframe(df, width="stretch", hide_index=True, **kwargs)


def linha_sub(
    fig: go.Figure, df: pd.DataFrame, x: str, y: str, sub: str, **kwargs
) -> None:
    destaque = sub in (FOCO, REF)
    fig.add_trace(
        go.Scatter(
            x=df[x],
            y=df[y],
            name=config.SUBS[sub],
            mode="lines",
            line=dict(
                color=config.CORES[sub],
                width=2.4 if sub == FOCO else 1.8 if destaque else 1.2,
            ),
            **kwargs,
        )
    )


# ---------------------------------------------------------------- dados de base

hoje = pd.Timestamp(coleta.agora().date())
status = coleta.ler_status()
_base_preco = config.DADOS / "pld.parquet"
if not _base_preco.exists():
    _base_preco = config.DADOS / "cmo.parquet"
horario, diario, PLD_OFICIAL = precos(_base_preco.stat().st_mtime)
ear, ena, carga, balanco = dados("ear"), dados("ena"), dados("carga"), dados("balanco")
cortes, intercambio = dados("cortes"), dados("intercambio")

completos = diario[diario["horas"] == 24]
ultimo_dia = completos.loc[completos["sub"] == FOCO, "dia"].max()
mes_ini = hoje.replace(day=1)
mes_fim = min(ultimo_dia, mes_ini + pd.offsets.MonthEnd(0))
mes_ant_ini = mes_ini - pd.offsets.MonthBegin(1)


def media_periodo(sub: str, inicio: pd.Timestamp, fim: pd.Timestamp) -> float:
    trecho = horario[
        (horario["sub"] == sub) & (horario["dia"] >= inicio) & (horario["dia"] <= fim)
    ]
    return trecho["preco"].mean()


def preco_dia(sub: str, dia: pd.Timestamp) -> float:
    trecho = completos[(completos["sub"] == sub) & (completos["dia"] == dia)]
    return trecho["preco"].iloc[0] if len(trecho) else float("nan")


def atraso_fontes() -> list[tuple[str, str]]:
    """Fontes com erro, bloqueio ou último dado além da tolerância."""
    return [
        (rotulo, msg)
        for _, rotulo, msg in analise.fontes_com_problema(status, coleta.ROTULOS, hoje)
    ]


# ---------------------------------------------------------------- cabeçalho

st.title("Mercado livre de energia · Nordeste")
coletas = [datetime.fromisoformat(s["coletado_em"]) for s in status.values()]
origem_preco = (
    "Preço mostrado: PLD horário oficial da CCEE."
    if PLD_OFICIAL
    else "Preço mostrado: CMO semi-horário do ONS com piso e teto do PLD, porque o PLD oficial da CCEE não foi lido."
)
if PLD_OFICIAL and "estimado" in horario and horario["estimado"].any():
    origem_preco = (
        f"Preço mostrado: PLD oficial da CCEE até {horario.loc[~horario['estimado'], 'hora'].max():%d/%m/%Y}; "
        "nos dias seguintes, CMO do ONS com piso e teto do PLD."
    )
st.caption(
    f"{origem_preco} Preços até {ultimo_dia:%d/%m/%Y}. Última coleta em {max(coletas):%d/%m/%Y %H:%M}."
    if coletas
    else "Sem coleta registrada."
)

aba_resumo, aba_curto, aba_fund, aba_curva, aba_reg, aba_ccee, aba_fontes = st.tabs(
    [
        "Resumo",
        "Curto prazo",
        "Fundamentos",
        "Curva forward",
        "Regulatório e custos",
        "Contratos e liquidação",
        "Fontes de dados",
    ],
    key="aba",
    bind="query-params",  # a aba aberta vai para o endereço (?aba=...) e sobrevive ao recarregar
)


# ---------------------------------------------------------------- resumo

with aba_resumo:
    p_dia, p_ant = (
        preco_dia(FOCO, ultimo_dia),
        preco_dia(FOCO, ultimo_dia - pd.Timedelta(days=1)),
    )
    m_foco, m_ref = (
        media_periodo(FOCO, mes_ini, mes_fim),
        media_periodo(REF, mes_ini, mes_fim),
    )
    m_foco_ant = media_periodo(FOCO, mes_ant_ini, mes_ini - pd.Timedelta(days=1))
    m_ref_ant = media_periodo(REF, mes_ant_ini, mes_ini - pd.Timedelta(days=1))
    no_mes = horario[
        (horario["sub"] == FOCO)
        & (horario["dia"] >= mes_ini)
        & (horario["dia"] <= mes_fim)
    ]
    rotulo_mes = mes_ano(mes_ini)

    c = st.columns(5)
    c[0].metric(
        f"Preço {FOCO} em {ultimo_dia:%d/%m}",
        reais(p_dia),
        num(p_dia - p_ant, 2, sufixo=" vs dia anterior"),
        delta_color="inverse",
    )
    c[1].metric(
        f"Média {FOCO}, {rotulo_mes}",
        reais(m_foco),
        num(m_foco - m_foco_ant, 2, sufixo=" vs mês anterior"),
        delta_color="inverse",
    )
    c[2].metric(
        f"Média {REF}, {rotulo_mes}",
        reais(m_ref),
        num(m_ref - m_ref_ant, 2, sufixo=" vs mês anterior"),
        delta_color="inverse",
    )
    c[3].metric(
        f"Spread {FOCO} − {REF}, {rotulo_mes}",
        reais(m_foco - m_ref),
        num((m_foco - m_ref) - (m_foco_ant - m_ref_ant), 2, sufixo=" vs mês anterior"),
        delta_color="off",
    )
    c[4].metric(
        f"Horas do {FOCO} no piso, {rotulo_mes}",
        num(100 * no_mes["no_piso"].mean(), 0, sufixo="%"),
        f"piso {reais(limites(mes_ini.year)[0])}",
        delta_color="off",
        delta_arrow="off",
    )

    c = st.columns(5)
    for coluna, sub in ((c[0], FOCO), (c[1], REF)):
        e = ear[ear["sub"] == sub].sort_values("data")
        atual = e["ear_pct"].iloc[-1]
        semana = e.loc[
            e["data"] <= e["data"].iloc[-1] - pd.Timedelta(days=7), "ear_pct"
        ].iloc[-1]
        coluna.metric(
            f"Reservatórios {sub}, {e['data'].iloc[-1]:%d/%m}",
            num(atual, 1, sufixo="%"),
            num(atual - semana, 1, sufixo=" p.p. em 7 dias"),
        )
    n = ena[ena["sub"] == FOCO].sort_values("data").tail(14)
    c[2].metric(
        f"Afluência {FOCO}, 7 dias (% MLT)",
        num(n["ena_pct_mlt"].tail(7).mean(), 0, sufixo="%"),
        num(
            n["ena_pct_mlt"].tail(7).mean() - n["ena_pct_mlt"].head(7).mean(),
            0,
            sufixo=" p.p. vs 7 dias antes",
        ),
    )
    k = cortes[(cortes["sub"] == FOCO) & (cortes["data"] >= mes_ini)]
    corte_mes = (
        k[[f"corte_{r}_mwh" for r in ("ene", "cnf", "rel", "outros")]].sum().sum()
    )
    potencial = corte_mes + k["geracao_mwh"].sum()
    c[3].metric(
        f"Cortes {FOCO}, {rotulo_mes}",
        num(corte_mes / 1000, 0, sufixo=" GWh"),
        num(
            100 * corte_mes / potencial if potencial else None,
            1,
            sufixo="% do potencial",
        ),
        delta_color="off",
        delta_arrow="off",
    )
    g = carga[carga["sub"] == FOCO].set_index("data")["carga_mwmed"].sort_index()
    carga7 = g.tail(7).mean()
    ano_passado = g[
        (g.index > g.index.max() - pd.Timedelta(days=371))
        & (g.index <= g.index.max() - pd.Timedelta(days=364))
    ].mean()
    c[4].metric(
        f"Carga {FOCO}, 7 dias (MWmed)",
        num(carga7, 0),
        num(100 * (carga7 / ano_passado - 1), 1, sufixo="% vs um ano antes"),
        delta_color="off",
    )

    if (config.DADOS / "newave.parquet").exists():
        nw_r = projecao_newave((config.DADOS / "newave.parquet").stat().st_mtime)
        edicoes_r = sorted(pd.Timestamp(e) for e in nw_r["pmo"].unique())
        edicao_r = edicoes_r[-1]
        # primeiro ano inteiro que a edição cobre
        ano_proj = edicao_r.year if edicao_r.month == 1 else edicao_r.year + 1
        per = analise.newave_periodos(nw_r, FOCO, ano_proj)
        if not per.empty:
            st.markdown(
                f"##### Preço do {config.SUBS[FOCO]} em {ano_proj}: projeção do modelo oficial (R$/MWh)"
            )
            piso_proj = limites(ano_proj)[0]
            linhas_per = list(per.itertuples())
            for grupo in (linhas_per[:4], linhas_per[4:]):  # trimestres; depois semestres e ano
                c = st.columns(4)
                for i, linha in enumerate(grupo):
                    c[i].metric(
                        f"{linha.periodo} de {ano_proj}" if linha.periodo != "Ano" else f"Ano de {ano_proj}",
                        reais(linha.esperado),
                        "piso em 90% dos cenários"
                        if linha.p90 <= piso_proj + 0.5
                        else f"faixa {num(linha.p10, 0)} a {num(linha.p90, 0)}",
                        delta_color="off",
                        delta_arrow="off",
                    )
            texto_proj = (
                f"PLD médio esperado para o {config.SUBS[FOCO]} segundo o modelo de operação do ONS (NEWAVE, edição de "
                f"{mes_ano(edicao_r)}), já limitado ao piso ({reais(piso_proj)}) e ao teto do PLD de {ano_proj}. É projeção de "
                "preço de curto prazo, não preço de contrato. A faixa vai do cenário P10 ao P90 e é aproximada."
            )
            if len(edicoes_r) > 1:
                antes = analise.newave_periodos(nw_r, FOCO, ano_proj, pmo=edicoes_r[-2])
                if not antes.empty:
                    texto_proj += (
                        f" Na edição de {mes_ano(edicoes_r[-2])} o ano saía a "
                        f"{reais(antes.iloc[-1]['esperado'])}; agora, a {reais(per.iloc[-1]['esperado'])}."
                    )
            mercado = None if config.RESERVADO else dados("dcide")
            if mercado is not None and not mercado.empty:
                ref = mercado[(mercado["data"] == mercado["data"].max()) & (mercado["fonte"] == "Convencional")]
                valores = ref.set_index("prazo")["valor"]
                dia_ref = pd.Timestamp(ref["data"].max())
                ini, fim = dia_ref + pd.DateOffset(months=1), dia_ref + pd.DateOffset(months=3)
                if {"Trimestre", "Longo Prazo"} <= set(valores.index):
                    texto_proj += (
                        f" Referência de mercado (Dcide, Sudeste, energia convencional, em {dia_ref:%d/%m}): "
                        f"{reais(valores['Trimestre'])} para {mes_ano(ini).split('/')[0] if ini.year == fim.year else mes_ano(ini)} a "
                        f"{mes_ano(fim)} e {reais(valores['Longo Prazo'])} "
                        f"para {dia_ref.year + 1} a {dia_ref.year + 4}. Preço de mercado do {config.SUBS[FOCO]} por "
                        "trimestre depende de acesso pago à Dcide ou à BBCE."
                    )
            st.caption(texto_proj)

    st.markdown("##### Alertas")
    avisos = [texto for _, texto in analise.alertas_mercado(horario, diario, ear, hoje)]
    for texto in avisos:
        st.warning(texto)
    for rotulo, mensagem in atraso_fontes():
        st.info(f"{rotulo}: {mensagem}")
    if not avisos:
        st.success("Nenhum alerta de mercado ativo.")

    esquerda, direita = st.columns(2)
    with esquerda:
        st.markdown("##### Preço médio diário, últimos 90 dias (R$/MWh)")
        fig = go.Figure()
        for sub in (REF, FOCO):
            d = completos[
                (completos["sub"] == sub)
                & (completos["dia"] > ultimo_dia - pd.Timedelta(days=90))
            ]
            linha_sub(fig, d, "dia", "preco", sub)
        fig.update_xaxes(tickformat="%d/%m")
        grafico(fig)
    with direita:
        st.markdown(f"##### Spread diário {FOCO} − {REF}, últimos 90 dias (R$/MWh)")
        d = completos[completos["dia"] > ultimo_dia - pd.Timedelta(days=90)].pivot(
            index="dia", columns="sub", values="preco"
        )
        spread = (d[FOCO] - d[REF]).dropna()
        fig = go.Figure(
            go.Bar(
                x=spread.index,
                y=spread.values,
                name="Spread",
                marker_color=[
                    config.CORES[FOCO] if v < 0 else config.CORES[REF]
                    for v in spread.values
                ],
            )
        )
        fig.update_xaxes(tickformat="%d/%m")
        fig.update_layout(showlegend=False)
        grafico(fig)
        st.caption(f"Negativo: {FOCO} mais barato que {REF}.")


# ---------------------------------------------------------------- curto prazo

with aba_curto:
    c1, c2 = st.columns([1, 2])
    dias = c1.radio(
        "Período",
        [7, 30, 90, 365],
        index=1,
        horizontal=True,
        format_func=lambda d: f"{d} dias",
    )
    subs = c2.multiselect(
        "Submercados",
        list(config.SUBS),
        default=[FOCO, REF],
        format_func=config.SUBS.get,
    )
    inicio = ultimo_dia - pd.Timedelta(days=dias - 1)

    por_hora = dias <= 30
    st.markdown(f"##### Preço {'horário' if por_hora else 'médio diário'} (R$/MWh)")
    fig = go.Figure()
    for sub in subs:
        if por_hora:
            d = horario[
                (horario["sub"] == sub)
                & (horario["dia"] >= inicio)
                & (horario["dia"] <= ultimo_dia)
            ]
            linha_sub(fig, d, "hora", "preco", sub, xhoverformat="%d/%m %Hh")
        else:
            d = completos[(completos["sub"] == sub) & (completos["dia"] >= inicio)]
            linha_sub(fig, d, "dia", "preco", sub)
    fig.add_hline(
        y=limites(ultimo_dia.year)[0],
        line=dict(color="#94A3B8", dash="dot", width=1),
        annotation_text=f"piso {ultimo_dia.year}",
        annotation_position="bottom left",
    )
    fig.update_xaxes(tickformat="%d/%m")
    grafico(fig, altura=380)
    if ultimo_dia > hoje:
        st.caption(f"Inclui a programação de {ultimo_dia:%d/%m} (dia seguinte).")

    st.markdown("##### Dia seguinte e fechamento do mês")
    esquerda, direita = st.columns(2)
    dessem = dados("dessem")
    with esquerda:
        alvo, anterior = ultimo_dia, ultimo_dia - pd.Timedelta(days=1)
        quando = (
            "amanhã"
            if alvo > hoje
            else "hoje"
            if alvo == hoje
            else "último dia publicado"
        )
        st.markdown(
            f"**PLD por hora em {alvo:%d/%m} ({quando}) contra {anterior:%d/%m}, R$/MWh**"
        )
        fig = go.Figure()
        for sub, dia, traco in (
            (FOCO, anterior, "dot"),
            (REF, alvo, "solid"),
            (FOCO, alvo, "solid"),
        ):
            d = horario[(horario["sub"] == sub) & (horario["dia"] == dia)]
            fig.add_trace(
                go.Scatter(
                    x=d["hora"].dt.hour,
                    y=d["preco"],
                    name=f"{config.SUBS[sub]}, {dia:%d/%m}",
                    mode="lines",
                    line_shape="hv",
                    line=dict(
                        color=config.CORES[sub],
                        dash=traco,
                        width=2.4 if traco == "solid" and sub == FOCO else 1.5,
                    ),
                )
            )
        fig.update_xaxes(dtick=3, ticksuffix="h")
        grafico(fig, altura=300)
        if alvo <= hoje:
            st.caption("O PLD de amanhã ainda não foi publicado pela CCEE.")
    with direita:
        if dessem is None:
            st.info("Programação do dia seguinte ainda não coletada.")
        else:
            prog = dessem[dessem["sub"] == FOCO]
            dia_prog = prog["instante"].max().normalize()
            d = prog[prog["instante"] >= dia_prog]
            st.markdown(f"**Programação do ONS para {dia_prog:%d/%m} no {FOCO}, MW**")
            fig = go.Figure()
            for coluna, nome, cor in (
                ("hidraulica", "Hidráulica", config.CORES_FONTE["hidraulica"]),
                ("termica", "Térmica", config.CORES_FONTE["termica"]),
                ("eolica", "Eólica", config.CORES_FONTE["eolica"]),
                ("solar", "Solar", config.CORES_FONTE["solar"]),
                ("mmgd", "Geração distribuída", "#FCD34D"),
            ):
                fig.add_trace(
                    go.Scatter(
                        x=d["instante"],
                        y=d[coluna],
                        name=nome,
                        mode="lines",
                        stackgroup="geracao",
                        line=dict(width=0.5, color=cor),
                        hovertemplate="%{y:,.0f}",
                    )
                )
            fig.add_trace(
                go.Scatter(
                    x=d["instante"],
                    y=d["demanda"],
                    name="Demanda",
                    mode="lines",
                    line=dict(color="#111827", width=2),
                    hovertemplate="%{y:,.0f}",
                )
            )
            fig.update_xaxes(tickformat="%Hh")
            grafico(fig, altura=300)

    f = analise.fechamento_mes(horario, diario, FOCO, mes_ini)
    c = st.columns(4)
    c[0].metric(
        f"Média {FOCO} conhecida, {mes_ano(mes_ini)}",
        reais(f["conhecido"]),
        f"até {f['ate']:%d/%m %Hh}" if f["ate"] is not None else "sem horas publicadas",
        delta_color="off",
        delta_arrow="off",
    )
    c[1].metric(
        "Fechamento projetado",
        reais(f["projecao"]),
        f"faixa {num(f['baixo'])} a {num(f['alto'])}",
        delta_color="off",
        delta_arrow="off",
    )
    c[2].metric(
        "Horas que faltam no mês",
        num(f["faltam"], 0),
        f"de {f['total']}",
        delta_color="off",
        delta_arrow="off",
    )
    c[3].metric(
        "Preço usado nas horas que faltam",
        reais(max(f["base"], limites(mes_ini.year)[0])),
        "média dos últimos 7 dias",
        delta_color="off",
        delta_arrow="off",
    )
    antes = None if dessem is None else prog[prog["instante"] < dia_prog]
    if antes is not None and len(antes):
        antes = antes[antes["instante"] >= antes["instante"].max().normalize()]
        dia_antes = antes["instante"].min()

        def liquida(df: pd.DataFrame) -> float:
            return (df["demanda"] - df["eolica"] - df["solar"] - df["mmgd"]).mean()

        c = st.columns(4)
        for coluna, rotulo, atual, base in (
            (c[0], "Demanda", d["demanda"].mean(), antes["demanda"].mean()),
            (c[1], "Eólica", d["eolica"].mean(), antes["eolica"].mean()),
            (
                c[2],
                "Solar",
                (d["solar"] + d["mmgd"]).mean(),
                (antes["solar"] + antes["mmgd"]).mean(),
            ),
            (c[3], "Demanda líquida", liquida(d), liquida(antes)),
        ):
            coluna.metric(
                f"{rotulo} {dia_prog:%d/%m} (MWmed)",
                num(atual, 0),
                num(atual - base, 0, sufixo=f" vs {dia_antes:%d/%m}"),
                delta_color="off",
            )
    st.caption(
        "Fechamento: as horas que faltam recebem a média dos últimos 7 dias completos, e a faixa usa o dia mais "
        "barato e o mais caro desses 7. É uma extrapolação simples, não um modelo de preço. "
        "Programação: balanço do DESSEM publicado pelo ONS. Solar inclui a geração distribuída; demanda líquida é a "
        "demanda menos eólica e solar, e valor negativo indica sobra de energia no submercado."
    )

    esquerda, direita = st.columns(2)
    with esquerda:
        st.markdown(
            f"##### {config.SUBS[FOCO]}: preço por hora do dia, últimos 30 dias"
        )
        d = horario[
            (horario["sub"] == FOCO)
            & (horario["dia"] > ultimo_dia - pd.Timedelta(days=30))
            & (horario["dia"] <= ultimo_dia)
        ]
        mapa = d.assign(h=d["hora"].dt.hour).pivot(
            index="h", columns="dia", values="preco"
        )
        fig = go.Figure(
            go.Heatmap(
                z=mapa.values,
                x=mapa.columns,
                y=mapa.index,
                colorscale=[[0, "#FFF7ED"], [0.5, "#FB923C"], [1, "#7C2D12"]],
                colorbar=dict(title="R$/MWh", thickness=12),
                hovertemplate="%{x|%d/%m} %{y}h: R$ %{z:.2f}<extra></extra>",
            )
        )
        fig.update_yaxes(autorange="reversed", dtick=3, ticksuffix="h")
        fig.update_xaxes(tickformat="%d/%m")
        grafico(fig, unificado=False)
    with direita:
        st.markdown("##### CMO médio semanal do programa de operação (R$/MWh)")
        semanal = dados("cmo_semanal")
        fig = go.Figure()
        for sub in (REF, FOCO):
            d = semanal[
                (semanal["sub"] == sub)
                & (semanal["semana"] > hoje - pd.Timedelta(days=365))
            ]
            linha_sub(fig, d, "semana", "cmo_medio", sub)
        fig.update_xaxes(tickformat="%d/%m/%y")
        grafico(fig)
        st.caption(
            "Custo marginal da semana operativa calculado pelo ONS, sem piso nem teto."
        )

    st.markdown(
        f"##### {config.SUBS[FOCO]}: preço por hora do dia e por perfil de consumo"
    )
    janela = st.radio(
        "Janela do perfil",
        [30, 90, 365],
        index=1,
        horizontal=True,
        format_func=lambda d: f"{d} dias",
        label_visibility="collapsed",
    )
    ini_perfil = ultimo_dia - pd.Timedelta(days=janela - 1)
    esquerda, direita = st.columns(2)
    with esquerda:
        por_tipo = analise.perfil_horario(horario, FOCO, ini_perfil, ultimo_dia)
        fig = go.Figure()
        for coluna, cor, traco in (
            ("Segunda a sexta", config.CORES[FOCO], "solid"),
            ("Sábado e domingo", "#64748B", "dash"),
        ):
            if coluna in por_tipo:
                fig.add_trace(
                    go.Scatter(
                        x=por_tipo.index,
                        y=por_tipo[coluna],
                        name=coluna,
                        mode="lines",
                        line=dict(color=cor, dash=traco, width=2.2),
                        hovertemplate="%{y:.2f}",
                    )
                )
        fig.update_xaxes(dtick=3, ticksuffix="h")
        grafico(fig, altura=300, eixo_y="R$/MWh")
    with direita:
        por_perfil = analise.preco_por_perfil(horario, FOCO, ini_perfil, ultimo_dia)
        constante = por_perfil.iloc[0]
        tabela(
            pd.DataFrame(
                {
                    "Perfil de consumo": por_perfil.index,
                    "R$/MWh": [num(v) for v in por_perfil],
                    "Contra constante": [
                        num(100 * (v / constante - 1), 1, sufixo="%")
                        for v in por_perfil
                    ],
                }
            )
        )
        st.caption(
            f"PLD médio do {FOCO} nas horas de cada perfil, últimos {janela} dias. "
            "Dias úteis são de segunda a sexta, sem tratar feriados."
        )

    st.markdown("##### Médias mensais (R$/MWh)")
    corrigir = st.toggle("Corrigir pela inflação (IPCA)", value=False)
    m = horario.assign(mes=horario["hora"].dt.to_period("M").dt.to_timestamp())
    m = m[m["mes"] <= mes_ini]
    mensal = m.pivot_table(index="mes", columns="sub", values="preco", aggfunc="mean")
    piso_mensal = m[m["sub"] == FOCO].groupby("mes")["no_piso"].mean()
    if corrigir:
        ipca = dados("ipca").set_index("mes")["var_pct"].sort_index()
        indice = (1 + ipca / 100).cumprod()
        fator = (indice.iloc[-1] / indice).reindex(mensal.index).fillna(1.0)
        mensal = mensal.mul(fator, axis=0)
        st.caption(
            f"Valores em reais de {mes_ano(indice.index[-1])}; meses sem IPCA divulgado ficam sem correção."
        )
    fig = go.Figure()
    recorte = mensal.tail(36).reset_index()
    for sub in [s for s in config.SUBS if s not in (FOCO, REF)] + [REF, FOCO]:
        linha_sub(fig, recorte, "mes", sub, sub, xhoverformat="%m/%Y")
    fig.update_xaxes(tickformat="%m/%y")
    grafico(fig)
    quadro = mensal.tail(13).iloc[::-1]
    tabela(
        pd.DataFrame(
            {
                "Mês": [mes_ano(i) for i in quadro.index],
                **{config.SUBS[s]: [num(v) for v in quadro[s]] for s in config.SUBS},
                f"Spread {FOCO} − {REF}": [num(v) for v in quadro[FOCO] - quadro[REF]],
                f"Horas do {FOCO} no piso": [
                    num(100 * piso_mensal.get(i), 0, sufixo="%") for i in quadro.index
                ],
            }
        )
    )
    st.caption(f"{mes_ano(mes_ini)} é parcial, até {mes_fim:%d/%m}.")

    st.divider()
    secoes.pld_sombra(dados, grafico, tabela, horario)


# ---------------------------------------------------------------- fundamentos

with aba_fund:
    sub = st.selectbox("Subsistema", list(config.SUBS), format_func=config.SUBS.get)
    cor = config.CORES[sub]

    esquerda, direita = st.columns(2)
    with esquerda:
        st.markdown("##### Energia armazenada (% do máximo)")
        e = ear[ear["sub"] == sub].assign(
            ano=lambda d: d["data"].dt.year, doy=lambda d: d["data"].dt.day_of_year
        )
        ano = int(e["ano"].max())
        hist = e[e["ano"] < ano]
        faixa = (
            hist.groupby("doy")["ear_pct"]
            .quantile([0, 0.25, 0.5, 0.75, 1])
            .unstack()
            .loc[:365]
        )
        eixo = pd.Timestamp(ano, 1, 1) + pd.to_timedelta(faixa.index - 1, unit="D")
        fig = go.Figure()
        fig.add_trace(
            go.Scatter(
                x=eixo,
                y=faixa[1.0],
                line=dict(width=0),
                showlegend=False,
                hoverinfo="skip",
            )
        )
        fig.add_trace(
            go.Scatter(
                x=eixo,
                y=faixa[0.0],
                fill="tonexty",
                fillcolor="rgba(100,116,139,0.13)",
                line=dict(width=0),
                name=f"Mínimo a máximo {int(hist['ano'].min())}–{ano - 1}",
                hoverinfo="skip",
            )
        )
        fig.add_trace(
            go.Scatter(
                x=eixo,
                y=faixa[0.75],
                line=dict(width=0),
                showlegend=False,
                hoverinfo="skip",
            )
        )
        fig.add_trace(
            go.Scatter(
                x=eixo,
                y=faixa[0.25],
                fill="tonexty",
                fillcolor="rgba(100,116,139,0.25)",
                line=dict(width=0),
                name="Faixa de 25% a 75%",
                hoverinfo="skip",
            )
        )
        anterior = e[e["ano"] == ano - 1]
        fig.add_trace(
            go.Scatter(
                x=pd.Timestamp(ano, 1, 1)
                + pd.to_timedelta(anterior["doy"] - 1, unit="D"),
                y=anterior["ear_pct"],
                name=str(ano - 1),
                line=dict(color="#64748B", width=1.3, dash="dot"),
            )
        )
        atual = e[e["ano"] == ano]
        fig.add_trace(
            go.Scatter(
                x=atual["data"],
                y=atual["ear_pct"],
                name=str(ano),
                line=dict(color=cor, width=2.6),
            )
        )
        fig.update_xaxes(tickformat="%d/%m")
        fig.update_yaxes(ticksuffix="%")
        grafico(fig)
    with direita:
        st.markdown("##### Energia natural afluente (% da média de longo termo)")
        n = ena[
            (ena["sub"] == sub) & (ena["data"] > hoje - pd.Timedelta(days=372))
        ].sort_values("data")
        n = n.assign(mm7=n["ena_pct_mlt"].rolling(7).mean())
        fig = go.Figure()
        fig.add_trace(
            go.Scatter(
                x=n["data"],
                y=n["ena_pct_mlt"],
                name="Diária",
                line=dict(color="#CBD5E1", width=1),
            )
        )
        fig.add_trace(
            go.Scatter(
                x=n["data"],
                y=n["mm7"],
                name="Média de 7 dias",
                line=dict(color=cor, width=2.4),
            )
        )
        fig.add_hline(y=100, line=dict(color="#94A3B8", dash="dot", width=1))
        fig.update_xaxes(tickformat="%d/%m/%y")
        fig.update_yaxes(ticksuffix="%")
        grafico(fig)

    esquerda, direita = st.columns(2)
    with esquerda:
        st.markdown(
            "##### Geração por fonte e carga, últimos 90 dias (MW médios por dia)"
        )
        b = balanco[
            (balanco["sub"] == sub)
            & (balanco["instante"] > hoje - pd.Timedelta(days=92))
        ]
        b = b.groupby(b["instante"].dt.normalize())[
            ["hidraulica", "termica", "eolica", "solar", "carga", "intercambio"]
        ].mean()
        fig = go.Figure()
        for fonte, nome in (
            ("hidraulica", "Hidráulica"),
            ("termica", "Térmica"),
            ("eolica", "Eólica"),
            ("solar", "Solar"),
        ):
            fig.add_trace(
                go.Scatter(
                    x=b.index,
                    y=b[fonte],
                    name=nome,
                    stackgroup="g",
                    mode="lines",
                    line=dict(width=0.5, color=config.CORES_FONTE[fonte]),
                )
            )
        fig.add_trace(
            go.Scatter(
                x=b.index,
                y=b["carga"],
                name="Carga",
                line=dict(color="#0F172A", width=2),
            )
        )
        fig.update_xaxes(tickformat="%d/%m")
        grafico(fig)
    with direita:
        st.markdown("##### Carga, média móvel de 7 dias (MW médios)")
        g = carga[carga["sub"] == sub].sort_values("data")
        g = g.assign(
            mm7=g["carga_mwmed"].rolling(7).mean(),
            ano=g["data"].dt.year,
            doy=g["data"].dt.day_of_year,
        )
        ano = int(g["ano"].max())
        fig = go.Figure()
        ant = g[g["ano"] == ano - 1]
        fig.add_trace(
            go.Scatter(
                x=pd.Timestamp(ano, 1, 1) + pd.to_timedelta(ant["doy"] - 1, unit="D"),
                y=ant["mm7"],
                name=str(ano - 1),
                line=dict(color="#64748B", width=1.3, dash="dot"),
            )
        )
        atual = g[g["ano"] == ano]
        fig.add_trace(
            go.Scatter(
                x=atual["data"],
                y=atual["mm7"],
                name=str(ano),
                line=dict(color=cor, width=2.4),
            )
        )
        fig.update_xaxes(tickformat="%d/%m")
        grafico(fig)

    esquerda, direita = st.columns(2)
    with esquerda:
        st.markdown(
            "##### Intercâmbio com outros subsistemas, últimos 180 dias (MW médios por dia)"
        )
        t = intercambio[intercambio["instante"] > hoje - pd.Timedelta(days=182)]
        t = t[(t["origem"] == sub) | (t["destino"] == sub)]
        t = t.assign(
            outro=t["destino"].where(t["origem"] == sub, t["origem"]),
            envio=t["mwmed"].where(t["origem"] == sub, -t["mwmed"]),
        )
        t = t.groupby([t["instante"].dt.normalize(), "outro"])["envio"].mean().unstack()
        fig = go.Figure()
        for outro in t.columns:
            fig.add_trace(
                go.Scatter(
                    x=t.index,
                    y=t[outro],
                    name=f"Para {config.SUBS.get(outro, outro)}",
                    line=dict(color=config.CORES.get(outro, "#64748B"), width=1.8),
                )
            )
        fig.add_hline(y=0, line=dict(color="#94A3B8", width=1))
        fig.update_xaxes(tickformat="%d/%m")
        grafico(fig)
        st.caption("Positivo: envio de energia; negativo: recebimento.")
    with direita:
        st.markdown("##### Cortes de geração eólica e solar por mês (GWh)")
        escolha = st.radio(
            "Fonte",
            ["Eólica e solar", "Eólica", "Solar"],
            horizontal=True,
            label_visibility="collapsed",
        )
        k = cortes[cortes["sub"] == sub]
        if escolha != "Eólica e solar":
            k = k[k["fonte"] == ("eolica" if escolha == "Eólica" else "solar")]
        k = (
            k.groupby(k["data"].dt.to_period("M").dt.to_timestamp())
            .sum(numeric_only=True)
            .tail(24)
        )
        fig = go.Figure()
        for razao in ("ENE", "CNF", "REL", "outros"):
            fig.add_trace(
                go.Bar(
                    x=k.index,
                    y=k[f"corte_{razao.lower()}_mwh"] / 1000,
                    name=config.NOMES_CORTE[razao],
                    marker_color=config.CORES_CORTE[razao],
                    xhoverformat="%m/%Y",
                )
            )
        fig.update_layout(barmode="stack")
        fig.update_xaxes(tickformat="%m/%y")
        grafico(fig)
        total = k[[f"corte_{r}_mwh" for r in ("ene", "cnf", "rel", "outros")]].sum(
            axis=1
        )
        if len(k) and (total.iloc[-1] + k["geracao_mwh"].iloc[-1]) > 0:
            st.caption(
                f"Em {mes_ano(k.index[-1])}: {num(100 * total.iloc[-1] / (total.iloc[-1] + k['geracao_mwh'].iloc[-1]), 1)}% "
                "do potencial cortado. Estimativa: geração de referência menos geração verificada nos intervalos com "
                "restrição registrada pelo ONS."
            )

    st.divider()
    secoes.fundamentos(dados, grafico, tabela, preco_dia(FOCO, ultimo_dia))


# ---------------------------------------------------------------- curva forward

with aba_curva:
    st.markdown("##### Projeção do modelo oficial de operação (NEWAVE, ONS)")
    if not (config.DADOS / "newave.parquet").exists():
        st.info("Projeção do NEWAVE ainda não coletada.")
    else:
        nw = projecao_newave((config.DADOS / "newave.parquet").stat().st_mtime)
        c1, c2 = st.columns([1, 2])
        sub_nw = c1.radio(
            "Submercado",
            [FOCO, REF],
            horizontal=True,
            format_func=config.SUBS.get,
            key="sub_newave",
        )
        edicoes = sorted(nw["pmo"].unique(), reverse=True)
        pmo = c2.selectbox(
            "Edição do programa mensal (PMO)",
            edicoes,
            format_func=lambda d: mes_ano(pd.Timestamp(d)),
        )
        r = nw[(nw["pmo"] == pmo) & (nw["sub"] == sub_nw)].sort_values("mes")
        cor_nw = config.CORES[sub_nw]

        def no_pld(coluna: str) -> pd.Series:
            return r[coluna].clip(lower=r["piso"], upper=r["teto"])

        fig = go.Figure()
        for alto, baixo, alfa, nome in (
            ("p90", "p10", 0.12, "Entre P10 e P90"),
            ("p75", "p25", 0.22, "Entre P25 e P75"),
        ):
            fig.add_trace(
                go.Scatter(
                    x=r["mes"],
                    y=no_pld(alto),
                    mode="lines",
                    line=dict(width=0),
                    showlegend=False,
                    hoverinfo="skip",
                )
            )
            fig.add_trace(
                go.Scatter(
                    x=r["mes"],
                    y=no_pld(baixo),
                    name=nome,
                    mode="lines",
                    line=dict(width=0),
                    fill="tonexty",
                    fillcolor=transparente(cor_nw, alfa),
                    hoverinfo="skip",
                )
            )
        fig.add_trace(
            go.Scatter(
                x=r["mes"],
                y=no_pld("median"),
                name="Mediana",
                mode="lines",
                line=dict(color=cor_nw, width=1.4, dash="dash"),
                hovertemplate="%{y:.0f}",
            )
        )
        fig.add_trace(
            go.Scatter(
                x=r["mes"],
                y=r["pld_esperado"],
                name="PLD esperado",
                mode="lines",
                line=dict(color=cor_nw, width=2.6),
                hovertemplate="%{y:.0f}",
            )
        )
        anteriores = [e for e in edicoes if e < pmo]
        if anteriores:
            ant = nw[(nw["pmo"] == anteriores[0]) & (nw["sub"] == sub_nw)].sort_values(
                "mes"
            )
            fig.add_trace(
                go.Scatter(
                    x=ant["mes"],
                    y=ant["pld_esperado"],
                    mode="lines",
                    hovertemplate="%{y:.0f}",
                    name=f"PLD esperado na edição de {mes_ano(pd.Timestamp(anteriores[0]))}",
                    line=dict(color="#64748B", width=1.4, dash="dot"),
                )
            )
        fig.update_xaxes(tickformat="%m/%y")
        grafico(fig, altura=380, eixo_y="R$/MWh")

        anual = (
            r.assign(
                ano=r["mes"].dt.year,
                mediana=no_pld("median"),
                p10=no_pld("p10"),
                p90=no_pld("p90"),
            )
            .groupby("ano")
            .agg(
                meses=("mes", "size"),
                esperado=("pld_esperado", "mean"),
                mediana=("mediana", "mean"),
                p10=("p10", "mean"),
                p90=("p90", "mean"),
            )
            .reset_index()
        )
        tabela(
            pd.DataFrame(
                {
                    "Ano": anual["ano"].astype(str)
                    + [f" ({m} meses)" if m < 12 else "" for m in anual["meses"]],
                    "PLD esperado": [num(v, 0) for v in anual["esperado"]],
                    "Mediana": [num(v, 0) for v in anual["mediana"]],
                    "P10": [num(v, 0) for v in anual["p10"]],
                    "P90": [num(v, 0) for v in anual["p90"]],
                }
            )
        )
        st.caption(
            "Custo marginal mensal dos cenários da simulação final do NEWAVE, limitado ao piso e ao teto estrutural "
            "do PLD (valores do último ano conhecido nos anos seguintes). O PLD esperado é uma aproximação feita a "
            "partir dos percentis publicados, e a tabela mostra a média dos valores mensais de cada ano. É a visão "
            "do modelo oficial de operação, em moeda da data da edição, não um preço de contrato."
        )

    st.markdown("##### Venda de excedentes das distribuidoras (MVE, CCEE)")
    mve = dados("mve")
    if mve is None:
        st.info("Resultados do MVE ainda não coletados.")
    else:
        recente = mve[
            mve["processamento"] >= hoje - pd.DateOffset(months=24)
        ].sort_values(["processamento", "inicio"], ascending=False)
        tabela(
            pd.DataFrame(
                {
                    "Processamento": [mes_ano(v) for v in recente["processamento"]],
                    "Submercado": recente["sub"].map(config.SUBS),
                    "Início": recente["inicio"].dt.strftime("%m/%Y"),
                    "Vigência": recente["vigencia"],
                    "Energia": recente["tipo_energia"].str.replace(
                        "Energia ", "", regex=False
                    ),
                    "Preço": recente["modalidade"].map(
                        {"Fixo": "Fixo", "Spread": "PLD mais spread"}
                    ),
                    "R$/MWh": [num(v) for v in recente["preco"]],
                    "MWmed": [num(v, 1) for v in recente["mwmed"]],
                }
            )
        )
        no_foco = mve[mve["sub"] == FOCO]
        st.caption(
            f"Produtos com negócio nos últimos 24 meses, com o preço marginal de fechamento. "
            f"Último negócio no {FOCO}: "
            + (
                f"{mes_ano(no_foco['processamento'].max())}."
                if len(no_foco)
                else "nenhum desde 2019."
            )
            + " O mecanismo tem pouca liquidez e serve só como referência pontual."
        )

    st.markdown("##### Curva forward de mercado")
    dcide = None if config.RESERVADO else dados("dcide")
    if dcide is None or dcide.empty:
        st.info(
            "Índices da curva forward da Dcide: disponíveis só no painel interno. A curva completa por submercado depende de "
            "assinatura da Dcide ou da BBCE."
        )
    else:
        ultimo = dcide[dcide["data"] == dcide["data"].max()]
        st.markdown(
            f"##### Índices da curva forward Dcide em {ultimo['data'].iloc[0]:%d/%m/%Y} (R$/MWh)"
        )
        tabela(
            pd.DataFrame(
                {
                    "Índice": ultimo["fonte"] + " · " + ultimo["prazo"],
                    "R$/MWh": [num(v) for v in ultimo["valor"]],
                    "Semana": [num(v, 2, sufixo="%") for v in ultimo["var_semana_pct"]],
                    "Mês": [num(v, 2, sufixo="%") for v in ultimo["var_mes_pct"]],
                    "Ano": [num(v, 2, sufixo="%") for v in ultimo["var_ano_pct"]],
                }
            )
        )
        fig = go.Figure()
        for (fonte, prazo), d in dcide.groupby(["fonte", "prazo"]):
            fig.add_trace(
                go.Scatter(
                    x=d["data"],
                    y=d["valor"],
                    name=f"{fonte} · {prazo}",
                    mode="lines+markers",
                )
            )
        fig.update_xaxes(tickformat="%d/%m/%y")
        grafico(fig)
        st.caption(
            "Fonte: índices que a Dcide publica sem login em denergia.com.br, referência Sudeste/Centro-Oeste. Trimestre é o "
            "preço médio dos três meses seguintes; longo prazo, o dos quatro anos seguintes."
        )
        mod = dados("modulacao")
        if mod is not None and not mod.empty:
            m = mod[mod["data"] == mod["data"].max()]
            st.markdown(
                f"###### Prêmio de modulação por fonte, {m['data'].iloc[0]:%m/%Y} (R$/MWh, Dcide)"
            )
            tabela(
                pd.DataFrame(
                    {
                        "Submercado": [config.SUBS.get(sub, sub) for sub in m["sub"]],
                        "Eólica": [num(v) for v in m["eolica"]],
                        "Solar": [num(v) for v in m["solar"]],
                        "Hidráulica": [num(v) for v in m["hidraulica"]],
                        "PLD médio": [num(v) for v in m["pld"]],
                    }
                )
            )
            st.caption(
                "Diferença de valor entre a energia entregue no perfil de geração de cada fonte e a entrega constante no mês. "
                "Negativo: a fonte gera mais nas horas de preço baixo, e um contrato com esse perfil vale menos que o PLD médio."
            )


# ---------------------------------------------------------------- regulatório e custos

with aba_reg:
    esquerda, direita = st.columns(2)
    with esquerda:
        st.markdown("##### Limites do PLD (R$/MWh)")
        tabela(
            pd.DataFrame(
                [
                    {
                        "Ano": str(ano),
                        "Piso": num(p),
                        "Teto estrutural": num(e),
                        "Teto horário": num(h),
                    }
                    for ano, (p, e, h) in sorted(
                        config.LIMITES_PLD.items(), reverse=True
                    )
                ]
            )
        )
        st.caption(
            "Definidos pela ANEEL a cada dezembro. Tetos de 2021 e 2022 e teto estrutural de 2024 ainda sem conferência em fonte oficial."
        )
    with direita:
        tusd = dados("tusd")
        st.markdown(
            f"##### Tarifa de uso da distribuição, {config.DISTRIBUIDORA}, grupo A"
        )
        if tusd is None:
            st.info("Tarifas ainda não coletadas.")
        else:
            t = tusd[
                (tusd["detalhe"] == "Não se aplica")
                & (tusd["acessante"] == "Não se aplica")
            ]
            tabela(
                pd.DataFrame(
                    {
                        "Subgrupo": t["subgrupo"],
                        "Modalidade": t["modalidade"],
                        "Posto": t["posto"],
                        "TUSD": [num(v) for v in t["tusd"]],
                        "Unidade": "R$/" + t["unidade"],
                    }
                )
            )
            st.caption(
                f"{t['resolucao'].iloc[0].capitalize()}. Vigência de {t['inicio_vigencia'].iloc[0]:%d/%m/%Y} "
                f"a {t['fim_vigencia'].iloc[0]:%d/%m/%Y}. Fonte: ANEEL, dados abertos."
            )

    st.markdown("##### Encargos e perdas apurados pela CCEE (R$ por MWh consumido)")
    enc = dados("encargos")
    if enc is None:
        st.info("Encargos ainda não coletados.")
    else:
        apurado = enc[enc["eer_rs_mwh"].notna()]
        e = apurado.tail(24)
        esquerda, direita = st.columns([3, 2])
        with esquerda:
            fig = go.Figure()
            fig.add_trace(
                go.Bar(
                    x=e["mes"],
                    y=e["eer_rs_mwh"],
                    name="Energia de reserva (EER)",
                    marker_color="#0F766E",
                    hovertemplate="%{y:.2f}",
                )
            )
            fig.add_trace(
                go.Bar(
                    x=e["mes"],
                    y=e["ess_pago_rs_mwh"],
                    name="Serviços do sistema pago (ESS)",
                    marker_color="#B45309",
                    hovertemplate="%{y:.2f}",
                )
            )
            fig.add_trace(
                go.Scatter(
                    x=e["mes"],
                    y=e["ess_apurado_rs_mwh"],
                    name="ESS apurado, antes do alívio",
                    mode="lines+markers",
                    line=dict(color="#64748B", dash="dot", width=1.5),
                    hovertemplate="%{y:.2f}",
                )
            )
            fig.update_layout(barmode="stack")
            fig.update_xaxes(tickformat="%m/%y")
            grafico(fig)
        with direita:
            q = e.tail(12).iloc[::-1]
            tabela(
                pd.DataFrame(
                    {
                        "Mês": [mes_ano(v) for v in q["mes"]],
                        "EER": [num(v) for v in q["eer_rs_mwh"]],
                        "ESS pago": [num(v) for v in q["ess_pago_rs_mwh"]],
                        "ESS apurado": [num(v) for v in q["ess_apurado_rs_mwh"]],
                        "Perdas": [
                            num(v, 2, sufixo="%") for v in q["perda_consumo_pct"]
                        ],
                    }
                ),
                height=320,
            )
        u12 = apurado.tail(12)
        ultimo_enc = u12.iloc[-1]
        st.caption(
            f"Nos 12 meses até {mes_ano(ultimo_enc['mes'])} o ESS pago pelos consumidores ficou em "
            f"{reais(u12['ess_pago_rs_mwh'].mean())}/MWh, contra {reais(u12['ess_apurado_rs_mwh'].mean())} apurado: "
            f"a diferença foi coberta por penalidades e sobras financeiras do mercado de curto prazo, que somavam "
            f"{reais(ultimo_enc['sobra_rs'] / 1e6, 0)} milhões em {mes_ano(ultimo_enc['mes'])}. Sem essa sobra, o "
            "valor apurado passa a ser cobrado. Valores do sistema inteiro, divididos pelo consumo de referência; "
            "o encargo de reserva de capacidade não está nos dados abertos da CCEE."
        )

        if tusd is not None:
            st.markdown("##### Custo all-in de referência (R$/MWh, sem impostos)")
            generica = tusd[
                (tusd["detalhe"] == "Não se aplica")
                & (tusd["acessante"] == "Não se aplica")
            ]
            subgrupos = sorted(generica["subgrupo"].unique())
            media12 = horario[
                (horario["sub"] == FOCO)
                & (horario["hora"] >= mes_ini - pd.DateOffset(months=12))
                & (horario["hora"] < mes_ini)
            ]["preco"].mean()
            c = st.columns(5)
            subgrupo = c[0].selectbox(
                "Subgrupo tarifário",
                subgrupos,
                index=subgrupos.index(config.CUSTO_SUBGRUPO)
                if config.CUSTO_SUBGRUPO in subgrupos
                else 0,
            )
            modalidades = sorted(
                generica.loc[generica["subgrupo"] == subgrupo, "modalidade"].unique()
            )
            modalidade = c[1].selectbox(
                "Modalidade",
                modalidades,
                index=modalidades.index(config.CUSTO_MODALIDADE)
                if config.CUSTO_MODALIDADE in modalidades
                else 0,
            )
            fator_carga = c[2].slider(
                "Fator de carga", 0.30, 1.00, config.CUSTO_FATOR_CARGA, 0.05
            )
            parcela_ponta = c[3].slider(
                "Consumo na ponta", 0.00, 0.30, config.CUSTO_PARCELA_PONTA, 0.01
            )
            preco_energia = c[4].number_input(
                "Preço da energia (R$/MWh)",
                min_value=0.0,
                value=round(float(media12), 2),
                step=5.0,
            )
            uso = analise.tarifa_uso(
                tusd, subgrupo, modalidade, fator_carga, parcela_ponta
            )
            perda = u12["perda_consumo_pct"].mean()
            componentes = [
                ("Energia", preco_energia, config.CORES[FOCO]),
                ("Perdas da Rede Básica", preco_energia * perda / 100, "#FDBA74"),
                ("Energia de reserva (EER)", u12["eer_rs_mwh"].mean(), "#0F766E"),
                (
                    "Serviços do sistema (ESS pago)",
                    u12["ess_pago_rs_mwh"].mean(),
                    "#B45309",
                ),
                ("TUSD, parcela de energia", uso["energia"], "#1D4ED8"),
                ("TUSD, parcela de demanda", uso["demanda"], "#93C5FD"),
            ]
            total = sum(v for _, v, _ in componentes)
            esquerda, direita = st.columns([3, 2])
            with esquerda:
                fig = go.Figure()
                for nome, valor, cor in componentes:
                    fig.add_trace(
                        go.Bar(
                            y=["Custo"],
                            x=[valor],
                            name=nome,
                            orientation="h",
                            marker_color=cor,
                            hovertemplate=f"{nome}: R$ %{{x:.2f}}<extra></extra>",
                        )
                    )
                fig.update_layout(barmode="stack")
                fig.update_yaxes(showticklabels=False)
                grafico(fig, altura=200, unificado=False)
                st.metric("Total por MWh consumido", reais(total))
            with direita:
                tabela(
                    pd.DataFrame(
                        {
                            "Componente": [nome for nome, _, _ in componentes],
                            "R$/MWh": [num(v) for _, v, _ in componentes],
                            "% do total": [
                                num(100 * v / total, 1) for _, v, _ in componentes
                            ],
                        }
                    )
                )
            st.caption(
                f"O preço da energia começa na média do PLD do {FOCO} nos 12 meses fechados ({reais(media12)}); "
                f"troque pelo preço do contrato. Perdas, EER e ESS são médias dos 12 meses até "
                f"{mes_ano(ultimo_enc['mes'])}. TUSD da {config.DISTRIBUIDORA}: a demanda é convertida pelo fator de "
                "carga, com 730 horas por mês e, na modalidade Azul, a mesma demanda na ponta e fora dela. "
                "Não inclui ICMS, PIS e Cofins, contribuição à CCEE nem o encargo de reserva de capacidade."
            )

    st.markdown("##### Notícias do setor")
    noticias = dados("noticias")
    if noticias is None:
        st.info("Notícias ainda não coletadas.")
    else:
        tema = st.radio(
            "Tema",
            ["Todos"] + sorted(noticias["tema"].unique()),
            horizontal=True,
            label_visibility="collapsed",
        )
        n = noticias if tema == "Todos" else noticias[noticias["tema"] == tema]
        tabela(
            pd.DataFrame(
                {
                    "Data": n["publicado"].dt.strftime("%d/%m %H:%M"),
                    "Tema": n["tema"],
                    "Título": n["titulo"],
                    "Veículo": n["veiculo"],
                    "Link": n["link"],
                }
            ),
            column_config={
                "Link": st.column_config.LinkColumn(display_text="abrir", width="small")
            },
            height=520,
        )

    st.divider()
    secoes.encargos_detalhe(dados, grafico, tabela)

    st.divider()
    secoes.contraparte(dados, grafico, tabela)


# ---------------------------------------------------------------- CCEE

with aba_ccee:
    secoes.ccee(dados, grafico, tabela)


# ---------------------------------------------------------------- fontes

with aba_fontes:
    st.markdown("##### Estado das fontes")
    linhas = []
    for nome in coleta.FONTES:
        if config.RESERVADO and nome == "dcide":
            continue
        info = status.get(nome)
        if not info:
            continue
        ultimo = pd.Timestamp(info["ultimo_dado"]) if info.get("ultimo_dado") else None
        dias = (hoje - ultimo.normalize()).days if ultimo is not None else None
        tolerancia = config.TOLERANCIA_DIAS.get(nome)
        estado = info["estado"]
        if (
            estado == "ok"
            and dias is not None
            and tolerancia is not None
            and dias > tolerancia
        ):
            estado = "atrasada"
        linhas.append(
            {
                "Fonte": coleta.ROTULOS.get(nome, nome),
                "Estado": estado,
                "Último dado": f"{ultimo:%d/%m/%Y %H:%M}"
                if ultimo is not None
                else "–",
                "Última coleta": f"{datetime.fromisoformat(info['coletado_em']):%d/%m/%Y %H:%M}",
                "Observação": info["mensagem"],
            }
        )
    tabela(pd.DataFrame(linhas))
    st.caption(
        f"Coleta automática a cada {config.INTERVALO_COLETA_H} horas enquanto o painel está no ar."
    )
    st.markdown(
        "##### Resumo diário" if config.ESTATICO else "##### Alertas e resumo diário"
    )
    destinos = alertas.destinos()
    estado_alertas = alertas.ler_estado()
    if config.ESTATICO:
        pass  # destinos de envio são configuração interna
    elif destinos:
        ultimo_resumo = estado_alertas.get("ultimo_resumo")
        st.write(
            f"Envio ligado para: {', '.join(destinos)}. Alertas novos saem ao fim de cada coleta; o resumo, uma vez "
            f"por dia a partir das {config.RESUMO_HORA}h. Último resumo enviado: "
            + (
                f"{datetime.fromisoformat(ultimo_resumo):%d/%m/%Y %H:%M}."
                if ultimo_resumo
                else "nenhum ainda."
            )
        )
        for destino, erro in (estado_alertas.get("erros") or {}).items():
            st.error(f"Falha no envio por {destino}: {erro}")
    else:
        st.info(
            "Nenhum destino configurado, então nada é enviado. Para ligar, copie .env.example para .env e preencha "
            "o webhook do Teams ou o servidor de e-mail."
        )
    if alertas.RESUMO.exists():
        st.text(alertas.RESUMO.read_text())

    if st.button("Coletar agora"):
        with st.spinner("Coletando…"):
            coleta.coletar(log=lambda _: None)
        st.rerun()
