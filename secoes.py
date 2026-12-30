"""Seções do painel sobre risco, oferta e clima.

PLD sombra, térmicas, vertimento, capacidade instalada, El Niño, risco hidrológico (MRE),
consumo por ramo e risco de contraparte. As funções recebem do app os auxiliares de leitura
(`dados`), de gráfico (`grafico`) e de tabela (`tabela`).
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import config
from analise import MESES, mes_ano, num, reais

FOCO, REF = config.FOCO, config.REFERENCIA
MOTIVOS = {
    "inflexibilidade": ("Inflexibilidade", "#78716C"),
    "merito": ("Ordem de mérito", "#C2410C"),
    "razao_eletrica": ("Razão elétrica", "#0891B2"),
    "garantia_energetica": ("Garantia energética", "#7C3AED"),
    "outros": ("Outros motivos", "#CBD5E1"),
}
NOMES_FONTE = {"eolica": "Eólica", "solar": "Solar"}


def _falta(*tabelas) -> bool:
    if any(t is None or t.empty for t in tabelas):
        st.info("Dados ainda não coletados; entram na próxima coleta.")
        return True
    return False


def _mensal(serie_data: pd.Series) -> pd.Series:
    return serie_data.dt.to_period("M").dt.to_timestamp()


# ---------------------------------------------------------------- curto prazo


def pld_sombra(dados, grafico, tabela, horario: pd.DataFrame) -> None:
    st.markdown("##### PLD sombra (CCEE)")
    s = dados("pld_sombra")
    if _falta(s):
        return
    periodos = s.groupby("tipo")["hora"].agg(["min", "max"]).sort_values("max", ascending=False)
    tipo = st.selectbox(
        "Metodologia em teste",
        list(periodos.index),
        format_func=lambda t: f"{t} ({mes_ano(periodos.loc[t, 'min'])} a {mes_ano(periodos.loc[t, 'max'])})",
    )
    j = s[s["tipo"] == tipo].merge(horario[["sub", "hora", "preco"]], on=["sub", "hora"])
    if j.empty:
        st.info("Sem PLD oficial no mesmo período para comparar.")
        return
    esquerda, direita = st.columns([3, 2])
    with esquerda:
        d = j[j["sub"] == FOCO]
        d = d.assign(dia=d["hora"].dt.normalize()).groupby("dia", as_index=False)[["preco", "pld_sombra"]].mean()
        fig = go.Figure()
        fig.add_trace(
            go.Scatter(x=d["dia"], y=d["preco"], name=f"PLD oficial {FOCO}", mode="lines",
                       line=dict(color=config.CORES[FOCO], width=2), hovertemplate="%{y:.2f}")
        )
        fig.add_trace(
            go.Scatter(x=d["dia"], y=d["pld_sombra"], name=f"PLD sombra {FOCO}", mode="lines",
                       line=dict(color="#6B7280", width=1.6, dash="dot"), hovertemplate="%{y:.2f}")
        )
        grafico(fig, eixo_y="R$/MWh")
    with direita:
        m = j.assign(mes=_mensal(j["hora"])).groupby(["mes", "sub"])[["preco", "pld_sombra"]].mean().unstack("sub")
        m = m.tail(12).iloc[::-1]
        tabela(
            pd.DataFrame(
                {
                    "Mês": [mes_ano(i) for i in m.index],
                    f"Oficial {FOCO}": [num(v) for v in m[("preco", FOCO)]],
                    f"Sombra {FOCO}": [num(v) for v in m[("pld_sombra", FOCO)]],
                    f"Diferença {FOCO}": [num(v) for v in m[("pld_sombra", FOCO)] - m[("preco", FOCO)]],
                    f"Diferença {REF}": [num(v) for v in m[("pld_sombra", REF)] - m[("preco", REF)]],
                }
            )
        )
    st.caption(
        "Preço que a CCEE calcula em paralelo ao oficial com uma metodologia em teste, identificada no arquivo só pelo "
        f"código ({tipo}). Não vale para liquidação; serve para antecipar o efeito de uma mudança de modelo sobre o preço. "
        f"Último dia publicado: {s.loc[s['tipo'] == tipo, 'hora'].max():%d/%m/%Y}."
    )


# ---------------------------------------------------------------- fundamentos


def _termicas(dados, grafico, tabela, preco_ref: float | None) -> None:
    st.markdown("##### Térmicas: custo variável e despacho (ONS)")
    usinas, despacho = dados("termicas"), dados("termica_despacho")
    if _falta(usinas, despacho):
        return
    escopo = st.radio(
        "Abrangência das térmicas",
        ["SIN", *config.SUBS],
        format_func=lambda s: config.SUBS.get(s, "Todos os subsistemas"),
        horizontal=True,
        label_visibility="collapsed",
    )

    def recorte(d: pd.DataFrame) -> pd.DataFrame:
        return d if escopo == "SIN" else d[d["sub"] == escopo]

    esquerda, direita = st.columns(2)
    with esquerda:
        u = recorte(usinas)
        u = u[(u["cvu"] > 0) & u["potencia"].notna()].sort_values("cvu")
        if u.empty:
            st.info("Nenhuma usina com custo e potência informados neste recorte.")
        else:
            acumulado = u["potencia"].cumsum()
            fig = go.Figure(
                go.Scatter(
                    x=[0, *acumulado], y=[u["cvu"].iloc[0], *u["cvu"]], text=["", *u["usina"]], mode="lines",
                    line=dict(color="#78716C", width=2, shape="vh"), name="Custo variável das térmicas",
                    hovertemplate="%{text}: R$ %{y:.0f}/MWh<extra></extra>",
                )
            )
            if preco_ref is not None and not pd.isna(preco_ref):
                # linha como série: formas em eixo logarítmico pedem o valor já em log
                fig.add_trace(
                    go.Scatter(x=[0, acumulado.iloc[-1]], y=[preco_ref, preco_ref], mode="lines", hoverinfo="skip",
                               line=dict(color=config.CORES[FOCO], dash="dot", width=1.5),
                               name=f"PLD médio do {FOCO} no último dia ({reais(preco_ref)})")
                )
            fig.update_yaxes(type="log")
            fig.update_xaxes(title="potência acumulada (MW)")
            grafico(fig, eixo_y="R$/MWh, escala logarítmica", unificado=False)
    with direita:
        d = recorte(despacho)
        d = d[d["data"] > d["data"].max() - pd.Timedelta(days=120)]
        partes = ["merito", "inflexibilidade", "razao_eletrica", "garantia_energetica"]
        diario = d.groupby("data")[["geracao", *partes]].sum()
        diario["outros"] = (diario["geracao"] - diario[partes].sum(axis=1)).clip(lower=0)
        fig = go.Figure()
        for chave, (nome, cor) in MOTIVOS.items():
            fig.add_trace(go.Bar(x=diario.index, y=diario[chave], name=nome, marker_color=cor, hovertemplate="%{y:.0f}"))
        fig.update_layout(barmode="stack", bargap=0)
        grafico(fig, eixo_y="MW médios")
    semana = dados("cvu")
    st.caption(
        "À esquerda, a escada de preço: cada degrau é uma térmica, ordenada do menor para o maior custo variável (CVU) "
        f"usado pelo ONS{'' if semana is None else f' na semana de {semana['semana'].max():%d/%m/%Y}'}, com a potência "
        "instalada acumulada. Quando o preço sobe acima de um degrau, a usina passa a ser despachada por ordem de mérito. "
        "Usinas com CVU zero ou sem potência no cadastro ficam fora. À direita, a geração térmica verificada nos últimos "
        "120 dias, pelo motivo do despacho."
    )
    with st.expander(f"Térmicas do {config.SUBS[FOCO]}"):
        t = usinas[usinas["sub"] == FOCO].sort_values("cvu")
        tabela(
            pd.DataFrame(
                {
                    "Usina": t["usina"],
                    "CVU (R$/MWh)": [num(v) for v in t["cvu"]],
                    "Potência (MW)": [num(v, 0) for v in t["potencia"]],
                    "Geração média, 30 dias (MW médios)": [num(v, 0) for v in t["geracao_30d"]],
                }
            )
        )


def _sobra(dados, grafico) -> None:
    st.markdown("##### Sobra de energia: vertimento turbinável e capacidade eólica e solar (ONS)")
    v, c = dados("vertimento"), dados("capacidade")
    if _falta(v, c):
        return
    esquerda, direita = st.columns(2)
    with esquerda:
        mensal = v.assign(mes=_mensal(v["data"])).pivot_table(index="mes", columns="sub", values="vertida_mwmed", aggfunc="mean")
        fig = go.Figure()
        for sub in [s for s in config.SUBS if s in mensal]:
            fig.add_trace(go.Bar(x=mensal.index, y=mensal[sub], name=config.SUBS[sub], marker_color=config.CORES[sub],
                                 hovertemplate="%{y:.0f}"))
        fig.update_layout(barmode="stack")
        fig.update_xaxes(tickformat="%m/%y")
        grafico(fig, eixo_y="MW médios vertidos")
    with direita:
        k = c[(c["sub"] == FOCO) & c["fonte"].isin(NOMES_FONTE)].pivot(index="mes", columns="fonte", values="mw")
        fig = go.Figure()
        for fonte, nome in NOMES_FONTE.items():
            fig.add_trace(go.Scatter(x=k.index, y=k[fonte] / 1000, name=f"{nome} no {FOCO}", mode="lines", stackgroup="um",
                                     line=dict(color=config.CORES_FONTE[fonte], width=1), hovertemplate="%{y:.1f} GW"))
        grafico(fig, eixo_y="GW instalados")
    atual, antes = k.iloc[-1], k.iloc[-13] if len(k) > 12 else k.iloc[0]
    ult_ne = mensal[FOCO].dropna().tail(12).mean() if FOCO in mensal else float("nan")
    st.caption(
        "Vertimento turbinável é a água que passou pelo vertedouro quando havia turbina disponível: energia que sobrou. "
        f"No {FOCO} foram {num(ult_ne, 0)} MW médios nos últimos 12 meses; a sobra da região aparece mais nos cortes de "
        f"eólica e solar. Capacidade no {FOCO} em {mes_ano(k.index[-1])}: eólica {num(atual['eolica'] / 1000, 1)} GW e solar "
        f"{num(atual['solar'] / 1000, 1)} GW, alta de {num((atual.sum() - antes.sum()) / 1000, 1)} GW em 12 meses. "
        "Só usinas despachadas pelo ONS; a geração distribuída em telhados fica fora."
    )


def _chuva(dados, grafico, tabela) -> None:
    st.markdown("##### Previsão de chuva nas bacias, próximos 15 dias (NOAA)")
    c = dados("chuva")
    if _falta(c):
        return
    rodadas = sorted(c["rodada"].unique())
    atual = c[(c["rodada"] == rodadas[-1]) & (c["dia"] < rodadas[-1] + pd.Timedelta(days=15))]
    larga = atual.pivot(index="dia", columns="sub", values="mm")
    subs = [s for s in config.CHUVA_BACIAS if s in larga]

    def curto(sub: str) -> str:
        return config.CHUVA_BACIAS[sub][0].split(",")[0].split(":")[0]

    esquerda, direita = st.columns([3, 2])
    with esquerda:
        fig = go.Figure()
        for sub in subs:
            fig.add_trace(go.Bar(x=larga.index, y=larga[sub], name=curto(sub),
                                 marker_color=config.CORES[sub], hovertemplate="%{y:.1f} mm"))
        fig.update_layout(barmode="group")
        fig.update_xaxes(tickformat="%d/%m")
        grafico(fig, eixo_y="mm por dia")
    with direita:
        anterior = None
        if len(rodadas) > 1:
            anterior = c[(c["rodada"] == rodadas[-2]) & c["dia"].isin(larga.index)].pivot(index="dia", columns="sub", values="mm")
        linhas = []
        for sub in subs:
            s = larga[sub]
            linha = {
                "Bacia": f"{curto(sub)} ({sub})",
                "Dias 1 a 5": num(s.iloc[:5].sum(), 0),
                "Dias 6 a 10": num(s.iloc[5:10].sum(), 0),
                "Dias 11 a 15": num(s.iloc[10:15].sum(), 0),
                "Total (mm)": num(s.sum(), 0),
            }
            if anterior is not None and sub in anterior:
                comuns = anterior.index
                linha["vs rodada anterior"] = num(s[comuns].sum() - anterior[sub].sum(), 0, sufixo=" mm")
            linhas.append(linha)
        tabela(pd.DataFrame(linhas))
    st.caption(
        f"Média dos cenários do modelo GEFS da NOAA, rodada de {pd.Timestamp(rodadas[-1]):%d/%m/%Y} às 00h UTC. Chuva média em "
        "um retângulo aproximado sobre cada bacia, em mm por dia contado em horário UTC: "
        + "; ".join(f"{nome} ({sub})" for sub, (nome, _) in config.CHUVA_BACIAS.items())
        + ". "
        "Os arquivos não trazem "
        "a média histórica, então o painel mostra o volume previsto, sem dizer se está acima ou abaixo do normal. "
        "A comparação com a rodada anterior soma só os dias que as duas rodadas têm em comum."
    )


def _clima(dados, grafico) -> None:
    st.markdown("##### Clima: El Niño e La Niña (NOAA)")
    o = dados("oni")
    if _falta(o):
        return
    o = o.sort_values("mes").tail(180)
    cores = np.where(o["anomalia"] >= 0.5, "#DC2626", np.where(o["anomalia"] <= -0.5, "#2563EB", "#CBD5E1"))
    fig = go.Figure(go.Bar(x=o["mes"], y=o["anomalia"], marker_color=cores, hovertemplate="%{y:+.2f} °C<extra></extra>"))
    for limite in (0.5, -0.5):
        fig.add_hline(y=limite, line=dict(color="#9CA3AF", dash="dot", width=1))
    fig.update_layout(showlegend=False)
    grafico(fig, altura=280, eixo_y="anomalia de temperatura (°C)", unificado=False)
    ultimo = o.iloc[-1]
    centro = ultimo["mes"].month
    trimestre = f"{MESES[(centro - 2) % 12]} a {MESES[centro % 12]}"
    fase = "El Niño" if ultimo["anomalia"] >= 0.5 else "La Niña" if ultimo["anomalia"] <= -0.5 else "condição neutra"
    st.caption(
        f"Índice oceânico do El Niño: média de três meses da anomalia de temperatura do Pacífico equatorial. Último valor "
        f"({trimestre} de {ultimo['mes'].year}): {num(ultimo['anomalia'], 2)} °C, {fase}. A NOAA considera El Niño a partir de "
        "+0,5 °C e La Niña abaixo de −0,5 °C. El Niño costuma reduzir a chuva no Norte e no Nordeste e aumentar no Sul; "
        "La Niña costuma fazer o contrário."
    )


def _mre(dados, grafico, tabela) -> None:
    st.markdown("##### Risco hidrológico: geração das hidrelétricas contra a garantia física (MRE, CCEE)")
    m = dados("mre")
    if _falta(m):
        return
    larga = m.pivot(index="mes", columns="sub", values="gsf") * 100
    esquerda, direita = st.columns([3, 2])
    with esquerda:
        r = larga.tail(36)
        fig = go.Figure()
        fig.add_trace(go.Bar(x=r.index, y=r["SIN"], name="Todo o sistema (fator de ajuste do MRE)",
                             marker_color=np.where(r["SIN"] < 100, "#F59E0B", "#0D9488"), hovertemplate="%{y:.1f}%"))
        if FOCO in r:
            fig.add_trace(go.Scatter(x=r.index, y=r[FOCO], name=f"Hidrelétricas do {FOCO}", mode="lines",
                                     line=dict(color=config.CORES[FOCO], width=2), hovertemplate="%{y:.1f}%"))
        fig.add_hline(y=100, line=dict(color="#6B7280", dash="dot", width=1))
        fig.update_xaxes(tickformat="%m/%y")
        grafico(fig, eixo_y="geração / garantia física (%)")
    with direita:
        q = larga.tail(12).iloc[::-1]
        teo = m[m["sub"] == "SIN"].set_index("mes")["teo"]
        tabela(
            pd.DataFrame(
                {
                    "Mês": [mes_ano(i) for i in q.index],
                    "Sistema": [num(v, 1, sufixo="%") for v in q["SIN"]],
                    **{s: [num(v, 0, sufixo="%") for v in q[s]] for s in config.SUBS if s in q},
                    "TEO (R$/MWh)": [num(teo.get(i)) for i in q.index],
                }
            )
        )
    ultimo = larga["SIN"].dropna()
    st.caption(
        f"Em {mes_ano(ultimo.index[-1])} as hidrelétricas do MRE geraram {num(ultimo.iloc[-1], 1)}% da garantia física. "
        "Abaixo de 100%, cada usina recebe menos energia do que vendeu e compra a diferença ao PLD; é o risco hidrológico, "
        "que pesa nos preços de contrato das geradoras. Por subsistema, a razão mostra onde a água faltou ou sobrou "
        "(garantia física ajustada pelas perdas e pela disponibilidade do mês). TEO é a tarifa das trocas dentro do MRE."
    )


def _consumo_ramo(dados, grafico, tabela) -> None:
    st.markdown("##### Consumo no mercado livre por ramo de atividade (CCEE)")
    c = dados("consumo_ramo")
    if _falta(c):
        return
    c = c.assign(total=c["livre"].fillna(0) + c["autoprodutor"].fillna(0))
    ramos = sorted(c["ramo"].unique())
    ramo = st.selectbox(
        "Ramo de atividade",
        ramos,
        index=ramos.index(config.RAMO_ATIVIDADE) if config.RAMO_ATIVIDADE in ramos else 0,
        format_func=str.capitalize,
    )
    esquerda, direita = st.columns([3, 2])
    with esquerda:
        r = c[c["ramo"] == ramo].sort_values("mes")
        fig = go.Figure()
        fig.add_trace(go.Bar(x=r["mes"], y=r["livre"], name="Consumidores livres e especiais", marker_color="#1D4ED8",
                             hovertemplate="%{y:.0f}"))
        fig.add_trace(go.Bar(x=r["mes"], y=r["autoprodutor"], name="Autoprodutores", marker_color="#93C5FD",
                             hovertemplate="%{y:.0f}"))
        fig.update_layout(barmode="stack")
        fig.update_xaxes(tickformat="%m/%y")
        grafico(fig, eixo_y="MW médios")
    with direita:
        larga = c.pivot(index="mes", columns="ramo", values="total")
        atual = larga.iloc[-1]
        ano_antes = larga.iloc[-13] if len(larga) > 12 else pd.Series(np.nan, index=larga.columns)
        ordem = atual.sort_values(ascending=False).index
        tabela(
            pd.DataFrame(
                {
                    "Ramo": [x.capitalize() for x in ordem],
                    "MW médios": [num(atual[x], 0) for x in ordem],
                    "% do total": [num(100 * atual[x] / atual.sum(), 1) for x in ordem],
                    "Variação em 12 meses": [num(100 * (atual[x] / ano_antes[x] - 1), 1, sufixo="%") for x in ordem],
                }
            ),
            height=330,
        )
    st.caption(
        f"Consumo da parcela livre em {mes_ano(c['mes'].max())}, por ramo de atividade do cadastro da CCEE. "
        "O ramo destacado ao abrir é uma premissa em config.py."
    )


def fundamentos(dados, grafico, tabela, preco_ref: float | None = None) -> None:
    _termicas(dados, grafico, tabela, preco_ref)
    _sobra(dados, grafico)
    _chuva(dados, grafico, tabela)
    _clima(dados, grafico)
    _mre(dados, grafico, tabela)
    _consumo_ramo(dados, grafico, tabela)


# ---------------------------------------------------------------- regulatório e custos


def contraparte(dados, grafico, tabela) -> None:
    st.markdown("##### Risco de contraparte: comercializadoras (CCEE)")
    a, deslig, proc = dados("alavancagem"), dados("desligamentos"), dados("descumprimentos")
    if _falta(a, deslig, proc):
        return
    k = a[a["classe"] == "Comercializador"].sort_values("data")
    ultimo = k.drop_duplicates("sigla", keep="last")
    recente = ultimo[ultimo["data"] > ultimo["data"].max() - pd.Timedelta(days=45)]
    negativo = recente["observacao"].str.contains("negativo", case=False)
    c = st.columns(4)
    c[0].metric("Comercializadoras", num(len(recente), 0))
    c[1].metric("Patrimônio negativo", num(negativo.sum(), 0))
    c[2].metric("Sem fator", num((recente["fator"].isna() & ~negativo).sum(), 0))
    c[3].metric("Fator, percentil 90", num(recente["fator"].quantile(0.9), 2))

    esquerda, direita = st.columns([3, 2])
    with esquerda:
        siglas = sorted(ultimo["sigla"])
        maior = recente.sort_values("fator", ascending=False)["sigla"].iloc[0]
        sigla = st.selectbox("Comercializadora (digite para buscar)", siglas, index=siglas.index(maior))
        h = k[k["sigla"] == sigla]
        fig = go.Figure(go.Scatter(x=h["data"], y=h["fator"], name=sigla, mode="lines+markers",
                                   line=dict(color="#B45309", width=2), marker=dict(size=4), hovertemplate="%{y:.3f}"))
        fig.update_layout(showlegend=False)
        grafico(fig, altura=300, eixo_y="fator de alavancagem")
        linha = h.iloc[-1]
        st.caption(
            f"{linha['razao']}. Último evento em {linha['data']:%d/%m/%Y}: fator {num(linha['fator'], 3)}"
            + (f" ({linha['observacao']})." if linha["observacao"] else ".")
        )
    with direita:
        st.markdown("Maiores fatores no último evento")
        topo = recente.sort_values("fator", ascending=False).head(12)
        tabela(
            pd.DataFrame(
                {"Comercializadora": topo["sigla"], "Fator": [num(v, 3) for v in topo["fator"]],
                 "Data": [f"{d:%d/%m/%Y}" for d in topo["data"]]}
            ),
            height=300,
        )
    st.caption(
        "Os números acima contam as comercializadoras com evento nos últimos 45 dias: quantas têm patrimônio líquido "
        "ajustado negativo, quantas não informaram o fator, e o valor abaixo do qual ficam 9 em cada 10. "
        "Fator de alavancagem do monitoramento prudencial da CCEE (REN ANEEL 1.072/2023): cada agente declara toda semana a "
        "relação entre o risco da sua carteira e o seu patrimônio líquido ajustado. Quanto maior, mais alavancado; a maioria "
        "declara zero. É informação do próprio agente, não uma nota de crédito."
    )
    with st.expander(f"Comercializadoras com patrimônio líquido ajustado negativo ({int(negativo.sum())})"):
        n = recente[negativo].sort_values("sigla")
        tabela(pd.DataFrame({"Comercializadora": n["sigla"], "Razão social": n["razao"],
                             "Data": [f"{d:%d/%m/%Y}" for d in n["data"]]}))

    esquerda, direita = st.columns([2, 3])
    with esquerda:
        st.markdown("Desligamentos da CCEE por ano")
        d = deslig[deslig["data"].dt.year >= deslig["data"].dt.year.max() - 5]
        por_ano = d.assign(ano=d["data"].dt.year).pivot_table(index="ano", columns="tipo", values="agente", aggfunc="count").fillna(0)
        fig = go.Figure()
        for tipo, cor in (("voluntário", "#94A3B8"), ("compulsório", "#DC2626")):
            if tipo in por_ano:
                fig.add_trace(go.Bar(x=por_ano.index.astype(str), y=por_ano[tipo], name=tipo.capitalize(), marker_color=cor,
                                     hovertemplate="%{y:.0f}"))
        fig.update_layout(barmode="stack")
        grafico(fig, altura=300, eixo_y="agentes desligados")
    with direita:
        st.markdown("Comercializadoras com procedimento de desligamento em aberto")
        aberto = proc[(proc["classe"] == "Comercializador") & ~proc["status"].str.contains("Desligado|Cancelado", case=False)]
        aberto = aberto.sort_values(["inicio", "agente"], ascending=[False, True])
        tabela(
            pd.DataFrame(
                {
                    "Comercializadora": aberto["agente"],
                    "Situação": aberto["status"],
                    "Descumprimento": aberto["descumprimento"],
                    "Início": [("–" if pd.isna(x) else f"{x:%d/%m/%Y}") for x in aberto["inicio"]],
                }
            ),
            height=300,
        )
    st.caption(
        f"Procedimentos por descumprimento de obrigação publicados pela CCEE em {proc['publicacao'].max():%d/%m/%Y}; um agente "
        "pode aparecer em mais de uma linha, uma por tipo de descumprimento. Desligamento compulsório é a saída forçada do "
        "mercado; o voluntário inclui quem migrou para um varejista."
    )


# ---------------------------------------------------------------- CCEE: empresa, contratos, garantias e submercados

PRAZOS = {
    "Até 1 ano": ["1 mês", "2 a 5 meses", "6 meses a 1 ano"],
    "1 a 4 anos": ["Acima de 1 ano até 2 anos", "Acima de 2 anos até 4 anos"],
    "4 a 10 anos": ["Acima de 4 anos até 6 anos", "Acima de 6 anos até 8 anos", "Acima de 8 anos até 10 anos"],
    "Mais de 10 anos": ["Acima de 10 anos até 12 anos", "Acima de 12 anos"],
}
CORES_PRAZO = ["#CBD5E1", "#7DD3FC", "#0891B2", "#0F766E"]
ESS_GRUPOS = {
    "Restrição de operação": (["restricao_on", "restricao_off"], "#C2410C"),
    "Térmicas ligadas por antecipação": (["unit_commitment"], "#F59E0B"),
    "Deslocamento hidráulico": (["deslocamento_hidraulico"], "#0891B2"),
    "Segurança energética": (["seguranca_energetica"], "#7C3AED"),
    "Serviços ancilares e outros": (
        ["compensacao_sincrona", "ancilares", "importacao", "reserva_operativa", "ress_ancilares", "ress_equip", "ress_cag", "ress_sep",
         "ress_emergencial", "ress_dist"],
        "#94A3B8",
    ),
}


def _milhoes(v, casas: int = 1) -> str:
    return num(None if v is None or pd.isna(v) else v / 1e6, casas, "R$ ", " mi")


def _variacao(atual, antes) -> str:
    return "–" if antes is None or pd.isna(antes) or not antes else num((atual / antes - 1) * 100, 1, sufixo="%")


def _empresa(dados, grafico, tabela) -> None:
    c, p = dados("cargas"), dados("posicao")
    if _falta(c, p):
        return
    st.markdown(f"##### Posição da empresa na CCEE: {config.EMPRESA_CCEE.title()}")
    e = c[c["empresa"] == config.EMPRESA_CCEE]
    if e.empty:
        st.info(
            "Para ver a posição da empresa, informe em PAINEL_EMPRESA_CCEE, no arquivo .env, o nome empresarial "
            "como aparece no cadastro de cargas da CCEE."
        )
        return
    c = c[c["ramo"] != ""]  # sem ramo são as distribuidoras
    saldo = p.assign(contratado=p["compra"].fillna(0) - p["venda"].fillna(0))
    pos = saldo[saldo["perfil"].isin(e["perfil"].unique())].groupby("mes")[["contratado", "mcp", "encargos"]].sum(min_count=1)
    m = e.groupby("mes")["mwmed"].sum().to_frame("consumo").join(pos)
    u, ult = m.index[-1], m.iloc[-1]
    ano_antes = u - pd.DateOffset(years=1)
    agora_e = e[e["mes"] == u]

    k = st.columns(5)
    k[0].metric(f"Consumo em {mes_ano(u)}", num(ult["consumo"], 1, sufixo=" MW médios"),
                f"{_variacao(ult['consumo'], m['consumo'].get(ano_antes))} em 12 meses", delta_color="off")
    k[1].metric("Contratos de compra", num(ult["contratado"], 1, sufixo=" MW médios"),
                f"{num(ult['contratado'] / ult['consumo'] * 100, 0)}% do consumo", delta_color="off", delta_arrow="off")
    k[2].metric(f"Curto prazo em {mes_ano(u)}", reais(ult["mcp"], 0))
    k[3].metric("Curto prazo, 12 meses", reais(m["mcp"].tail(12).sum(), 0))
    k[4].metric("Carga declarada", num(agora_e["capacidade"].sum(), 1, sufixo=" MW"))

    esquerda, direita = st.columns(2)
    with esquerda:
        fig = go.Figure()
        fig.add_trace(go.Bar(x=m.index, y=m["consumo"], name="Consumo medido", marker_color="#94A3B8", hovertemplate="%{y:.1f} MW médios"))
        fig.add_trace(go.Scatter(x=m.index, y=m["contratado"], name="Contratos de compra", mode="lines+markers",
                                 line=dict(color=config.CORES[FOCO], width=2), hovertemplate="%{y:.1f} MW médios"))
        fig.update_xaxes(tickformat="%m/%y")
        grafico(fig, altura=300, eixo_y="MW médios")
    with direita:
        fig = go.Figure(go.Bar(x=m.index, y=m["mcp"] / 1e3, name="Resultado no curto prazo",
                               marker_color=np.where(m["mcp"] < 0, "#C2410C", "#0D9488"), hovertemplate="R$ %{y:,.0f} mil"))
        fig.update_layout(showlegend=False)
        fig.update_xaxes(tickformat="%m/%y")
        grafico(fig, altura=300, eixo_y="R$ mil no mês")
    local = ", ".join(sorted(f"{cid.title()}/{uf}" for cid, uf in set(zip(agora_e["cidade"], agora_e["uf"]))))
    st.caption(
        f"Consumo medido de {len(agora_e)} carga(s) da empresa ({local}; ligação: {', '.join(sorted(set(agora_e['conectado']))).title()}) e "
        "contratos de compra registrados na CCEE. O resultado no mercado de curto prazo é a diferença entre consumo e contratos, valorada "
        "ao PLD de cada hora: positivo é sobra vendida, negativo é falta comprada. Pesam também as perdas da rede e o perfil hora a hora, "
        "que o quadro mensal não mostra. São dados públicos da CCEE, divulgados cerca de 40 dias depois do fim do mês."
    )

    ramo, uf = agora_e["ramo"].iloc[0], agora_e["uf"].iloc[0]

    def ranking(filtro: pd.Series, extra: str, n: int) -> pd.DataFrame:
        base = c[filtro]
        atual = base[base["mes"] == u]
        g = atual.groupby("empresa").agg(consumo=("mwmed", "sum"), extra=(extra, lambda s: ", ".join(sorted(set(s)))))
        g["antes"] = base[base["mes"] == ano_antes].groupby("empresa")["mwmed"].sum()
        do_mes = saldo[saldo["mes"] == u].set_index("perfil")
        por_empresa = atual.drop_duplicates(["empresa", "perfil"]).join(do_mes[["contratado", "mcp"]], on="perfil").groupby("empresa")
        g = g.join(por_empresa[["contratado", "mcp"]].sum(min_count=1)).sort_values("consumo", ascending=False)
        g = pd.concat([g.head(n), g.loc[[config.EMPRESA_CCEE]]]) if config.EMPRESA_CCEE not in g.head(n).index else g.head(n)
        return pd.DataFrame(
            {
                "Empresa": [nome.title() for nome in g.index],
                "UF" if extra == "uf" else "Ramo": [t if extra == "uf" else t.capitalize() for t in g["extra"]],
                "Consumo (MW médios)": [num(v, 1) for v in g["consumo"]],
                "Em 12 meses": [_variacao(a, b) for a, b in zip(g["consumo"], g["antes"])],
                "Contratos / consumo": [num(a / b * 100, 0, sufixo="%") if b else "–" for a, b in zip(g["contratado"], g["consumo"])],
                "Curto prazo no mês (R$ mil)": [num(v / 1e3, 0) for v in g["mcp"]],
            }
        )

    st.markdown(f"###### Pares do mesmo ramo no país ({ramo.capitalize()}), {mes_ano(u)}")
    tabela(ranking(c["ramo"] == ramo, "uf", 12))
    with st.expander(f"Maiores consumidores livres de {uf}"):
        tabela(ranking(c["uf"] == uf, "ramo", 15))
    st.caption(
        "Contratos / consumo abaixo de 100% não quer dizer falta de energia: autoprodutores atendem parte do consumo com geração própria, "
        "que não entra como contrato de compra. Empresas com cargas em mais de um ramo aparecem só com as cargas do ramo ou do estado."
    )


def _contratos(dados, grafico, tabela) -> None:
    st.markdown("##### Contratos do mercado livre registrados na CCEE")
    pz, cl, k = dados("contratos_prazo"), dados("contratos_classe"), dados("comercializadoras")
    if _falta(pz, cl, k):
        return
    grupo = {prazo: nome for nome, prazos in PRAZOS.items() for prazo in prazos}
    larga = pz.assign(grupo=pz["prazo"].map(grupo)).pivot_table(index="mes", columns="grupo", values="mwmed_consumidores", aggfunc="sum")
    esquerda, direita = st.columns([3, 2])
    with esquerda:
        r = larga.tail(36)
        fig = go.Figure()
        for nome, cor in zip(PRAZOS, CORES_PRAZO):
            if nome in r:
                fig.add_trace(go.Bar(x=r.index, y=r[nome], name=nome, marker_color=cor, hovertemplate="%{y:,.0f} MW médios"))
        fig.update_layout(barmode="stack")
        fig.update_xaxes(tickformat="%m/%y")
        grafico(fig, eixo_y="MW médios")
    with direita:
        u = k["mes"].max()
        topo = k[k["mes"] == u].nlargest(15, "venda")
        a = dados("alavancagem")
        recente = pd.DataFrame() if a is None or a.empty else a.sort_values("data").drop_duplicates("sigla", keep="last").set_index("sigla")

        def fator(sigla: str) -> str:
            if sigla not in recente.index:
                return "–"
            linha = recente.loc[sigla]
            return "PL ajustado negativo" if pd.isna(linha["fator"]) and "negativo" in linha["observacao"] else num(linha["fator"], 2)

        tabela(
            pd.DataFrame(
                {
                    "Comercializadora": topo["sigla"],
                    "Venda (MW médios)": [num(v, 0) for v in topo["venda"]],
                    "Compra (MW médios)": [num(v, 0) for v in topo["compra"]],
                    "Fator de alavancagem": [fator(s) for s in topo["sigla"]],
                }
            ),
            height=330,
        )
    mes = cl["mes"].max()
    livre = cl[(cl["mes"] == mes) & (cl["tipo"] == "CCEAL")]
    total = livre["mwmed"].sum()
    consumidores = livre[livre["compradora"].isin(["Consumidor Livre", "Consumidor Especial"])]["mwmed"].sum()
    longo = larga.iloc[-1][["4 a 10 anos", "Mais de 10 anos"]].sum() / larga.iloc[-1].sum() * 100
    st.caption(
        f"Em {mes_ano(mes)} os contratos do mercado livre somaram {num(total / 1e3, 0)} mil MW médios, e {num(consumidores / 1e3, 1)} mil foram "
        "comprados por consumidores; o resto é a energia trocando de mãos entre geradores e comercializadoras antes de chegar ao consumo. "
        f"Dos volumes comprados por consumidores, {num(longo, 0)}% tinham prazo acima de 4 anos. O gráfico mostra o prazo dos contratos "
        f"em vigor a cada mês (compras de consumidores livres e especiais), não o dos fechados no mês. Tabela: maiores comercializadoras por venda em {mes_ano(u)}, com o fator de "
        "alavancagem mais recente; \"PL ajustado negativo\" é a observação da própria CCEE quando não calcula o fator."
    )


def _garantias(dados, grafico, tabela) -> None:
    st.markdown("##### Liquidação financeira e garantias não aportadas (CCEE)")
    q, g = dados("liquidacao"), dados("garantias")
    if _falta(q, g):
        return
    esquerda, direita = st.columns([3, 2])
    with esquerda:
        r = q.set_index("mes").tail(36)
        fig = go.Figure()
        fig.add_trace(go.Bar(x=r.index, y=r["liquidado"] / 1e6, name="Liquidado", marker_color="#0D9488", hovertemplate="R$ %{y:,.0f} mi"))
        fig.add_trace(go.Bar(x=r.index, y=r["nao_pago"] / 1e6, name="Não pago", marker_color="#C2410C", hovertemplate="R$ %{y:,.0f} mi"))
        fig.update_layout(barmode="stack")
        fig.update_xaxes(tickformat="%m/%y")
        grafico(fig, eixo_y="R$ milhões no mês")
    mes = g["mes"].max()
    do_mes = g[g["mes"] == mes].sort_values("nao_aportada", ascending=False)
    with direita:
        topo = do_mes.head(12)
        tabela(
            pd.DataFrame(
                {
                    "Agente": topo["sigla"],
                    "Classe": topo["classe"],
                    "Não aportado (R$ mil)": [num(v / 1e3, 0) for v in topo["nao_aportada"]],
                    "Exigido (R$ mil)": [num(v / 1e3, 0) for v in topo["calculada"]],
                }
            ),
            height=330,
        )
    ult = q.iloc[-1]
    comerciais = do_mes[do_mes["classe"] == "Comercializador"]
    st.caption(
        f"Em {mes_ano(ult['mes'])} havia {_milhoes(ult['a_liquidar'], 0)} a liquidar no mercado de curto prazo e "
        f"{num(ult['nao_pago'] / ult['a_liquidar'] * 100, 1)}% não foi pago; a falta é rateada entre os credores. "
        f"Garantias de {mes_ano(mes)}: {len(do_mes)} agentes deixaram de aportar {_milhoes(do_mes['nao_aportada'].sum())}, "
        f"entre eles {len(comerciais)} comercializadoras ({_milhoes(comerciais['nao_aportada'].sum())}). "
        "Quem não aporta tem os contratos de venda reduzidos na contabilização, e o comprador fica exposto ao PLD."
    )


def _submercados(dados, grafico) -> None:
    st.markdown("##### Diferença entre submercados em dinheiro (CCEE)")
    s, x = dados("mcp_submercado"), dados("exposicao")
    if _falta(s, x):
        return
    esquerda, direita = st.columns(2)
    with esquerda:
        larga = s.assign(liquido=(s["venda"] + s["compra"]) / 1e6).pivot(index="mes", columns="sub", values="liquido").tail(24)
        fig = go.Figure()
        for sub in config.SUBS:
            if sub in larga:
                fig.add_trace(go.Scatter(x=larga.index, y=larga[sub], name=config.SUBS[sub], mode="lines",
                                         line=dict(color=config.CORES[sub], width=2.4 if sub == FOCO else 1.4), hovertemplate="R$ %{y:,.0f} mi"))
        fig.add_hline(y=0, line=dict(color="#6B7280", dash="dot", width=1))
        fig.update_xaxes(tickformat="%m/%y")
        grafico(fig, eixo_y="sobras menos faltas (R$ milhões)")
    with direita:
        r = x.set_index("mes").tail(24)
        fig = go.Figure()
        fig.add_trace(go.Bar(x=r.index, y=r["excedente"] / 1e6, name="Excedente financeiro", marker_color="#0891B2", hovertemplate="R$ %{y:,.1f} mi"))
        fig.add_trace(go.Bar(x=r.index, y=r["exposicao_negativa"] / 1e6, name="Exposição negativa", marker_color="#C2410C", hovertemplate="R$ %{y:,.1f} mi"))
        fig.update_xaxes(tickformat="%m/%y")
        grafico(fig, eixo_y="R$ milhões no mês")
    ult = x.iloc[-1]
    st.caption(
        "Esquerda: sobras menos faltas de energia dos agentes de cada submercado, valoradas ao PLD local; acima de zero o submercado "
        "vendeu mais do que comprou no curto prazo. Direita: o excedente financeiro é o dinheiro que sobra na CCEE quando a energia sai "
        "de um submercado barato para um caro, e cobre a exposição negativa de quem tem contrato em um submercado e consumo em outro. "
        f"Em {mes_ano(ult['mes'])} o excedente foi de {_milhoes(ult['excedente'])} e a exposição negativa, de {_milhoes(ult['exposicao_negativa'])}, "
        f"com {num(ult['cobertura'] / ult['exposicao_negativa'] * 100 if ult['exposicao_negativa'] else None, 0)}% coberta."
    )


def ccee(dados, grafico, tabela) -> None:
    if not config.ESTATICO or config.SITE_EMPRESA:  # a posição da empresa só vai ao site público se liberada em config.py
        _empresa(dados, grafico, tabela)
        st.divider()
    _contratos(dados, grafico, tabela)
    st.divider()
    _garantias(dados, grafico, tabela)
    st.divider()
    _submercados(dados, grafico)


def encargos_detalhe(dados, grafico, tabela) -> None:
    st.markdown("##### Encargos por tipo, conta de energia de reserva e penalidades (CCEE)")
    e, s, r, pen = dados("ess_tipo"), dados("coner"), dados("encargo_reserva"), dados("penalidades")
    if _falta(e, s, r, pen):
        return
    esquerda, direita = st.columns(2)
    with esquerda:
        t = e.set_index("mes").tail(24)
        fig = go.Figure()
        for nome, (colunas, cor) in ESS_GRUPOS.items():
            fig.add_trace(go.Bar(x=t.index, y=t[colunas].sum(axis=1) / 1e6, name=nome, marker_color=cor, hovertemplate="R$ %{y:,.0f} mi"))
        fig.update_layout(barmode="stack")
        fig.update_xaxes(tickformat="%m/%y")
        grafico(fig, eixo_y="ESS apurado (R$ milhões)")
    with direita:
        saldo, enc = s.set_index("mes")["saldo"].tail(24), r.set_index("mes")["encargo"].tail(24)
        fig = go.Figure()
        fig.add_trace(go.Bar(x=enc.index, y=enc / 1e6, name="Encargo de energia de reserva cobrado", marker_color="#CBD5E1", hovertemplate="R$ %{y:,.0f} mi"))
        fig.add_trace(go.Scatter(x=saldo.index, y=saldo / 1e6, name="Saldo da conta (CONER)", mode="lines",
                                 line=dict(color="#7C3AED", width=2), hovertemplate="R$ %{y:,.0f} mi"))
        fig.update_xaxes(tickformat="%m/%y")
        grafico(fig, eixo_y="R$ milhões")
    ult = e.iloc[-1]
    partes = {nome: ult[colunas].sum() for nome, (colunas, _) in ESS_GRUPOS.items()}
    maior = max(partes, key=partes.get)
    st.caption(
        f"Em {mes_ano(ult['mes'])} o ESS apurado somou {_milhoes(sum(partes.values()), 0)}, e a maior parcela foi "
        f"{maior.lower()} ({_milhoes(partes[maior], 0)}). É o valor antes do abatimento pelo excedente financeiro e pelas penalidades; "
        "o que o consumidor paga está no quadro de encargos acima. A conta de energia de reserva paga as usinas contratadas como reserva: "
        "quando o saldo cai, o encargo do mês seguinte sobe."
    )
    doze = pen[pen["mes"] > pen["mes"].max() - pd.DateOffset(months=12)].groupby("classe")[["insuficiencia", "medicao", "nao_aporte", "multa_inadimplencia"]].sum()
    doze = doze[doze.sum(axis=1) > 0].sort_values("insuficiencia", ascending=False)
    with st.expander("Penalidades pagas por classe de agente, últimos 12 meses"):
        tabela(
            pd.DataFrame(
                {
                    "Classe": doze.index,
                    "Falta de cobertura (R$ mil)": [num(v / 1e3, 0) for v in doze["insuficiencia"]],
                    "Medição (R$ mil)": [num(v / 1e3, 0) for v in doze["medicao"]],
                    "Garantia não aportada (R$ mil)": [num(v / 1e3, 0) for v in doze["nao_aporte"]],
                    "Multa por inadimplência (R$ mil)": [num(v / 1e3, 0) for v in doze["multa_inadimplencia"]],
                }
            )
        )
        st.caption("Falta de cobertura é a penalidade de quem consumiu ou vendeu mais energia do que tinha contratado na média de 12 meses.")
