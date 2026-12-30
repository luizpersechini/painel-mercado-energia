"""Cálculos do painel que não dependem do Streamlit: usados pela tela e pelos alertas."""

from __future__ import annotations

import numpy as np
import pandas as pd

import config

FOCO, REF = config.FOCO, config.REFERENCIA
MESES = [
    "jan",
    "fev",
    "mar",
    "abr",
    "mai",
    "jun",
    "jul",
    "ago",
    "set",
    "out",
    "nov",
    "dez",
]
# Datas e números dos gráficos em português: formato de idioma do Plotly.
FORMATO_PT = {
    "days": ["domingo", "segunda", "terça", "quarta", "quinta", "sexta", "sábado"],
    "shortDays": ["dom", "seg", "ter", "qua", "qui", "sex", "sáb"],
    "months": ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro", "dezembro"],
    "shortMonths": MESES,
    "date": "%d/%m/%Y",
    "decimal": ",",
    "thousands": ".",
}


# ---------------------------------------------------------------- leitura e formatação


def ler(nome: str) -> pd.DataFrame | None:
    caminho = config.DADOS / f"{nome}.parquet"
    return pd.read_parquet(caminho) if caminho.exists() else None


def num(x, casas: int = 2, prefixo: str = "", sufixo: str = "") -> str:
    if x is None or pd.isna(x):
        return "–"
    x = 0.0 if round(x, casas) == 0 else x  # evita "-0,00"
    texto = f"{x:,.{casas}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{prefixo}{texto}{sufixo}"


def reais(x, casas: int = 2) -> str:
    return num(x, casas, "R$ ")


def mes_ano(ts: pd.Timestamp) -> str:
    return f"{MESES[ts.month - 1]}/{ts.year % 100:02d}"


def limites(ano: int) -> tuple[float, float, float]:
    """Piso, teto estrutural e teto horário do PLD; anos sem valor usam o último conhecido."""
    return config.LIMITES_PLD.get(ano, config.LIMITES_PLD[max(config.LIMITES_PLD)])


# ---------------------------------------------------------------- preços


def precos() -> tuple[pd.DataFrame, pd.DataFrame, bool]:
    """Preço horário e médio diário por submercado, e se a origem é o PLD oficial.

    Com o PLD oficial da CCEE disponível, usa esse dado. Sem ele, cai para a média
    horária do CMO semi-horário do ONS limitada ao piso e ao teto horário do PLD.
    """
    pld = ler("pld")
    oficial = pld is not None and not pld.empty

    def do_cmo(cmo: pd.DataFrame) -> pd.DataFrame:
        h = cmo.assign(hora=cmo["instante"].dt.floor("h")).groupby(["sub", "hora"], as_index=False)["cmo"].mean()
        anos = h["hora"].dt.year
        piso = anos.map(lambda a: limites(a)[0])
        teto = anos.map(lambda a: limites(a)[2])
        h["preco"] = h["cmo"].clip(lower=piso, upper=teto)
        h["no_piso"] = h["cmo"] <= piso
        return h

    if oficial:
        horario = pld.rename(columns={"pld": "preco"})
        piso = horario["hora"].dt.year.map(lambda a: limites(a)[0])
        horario["no_piso"] = horario["preco"] <= piso + 0.005
        horario["estimado"] = False
        cmo = ler("cmo") if config.SEM_CCEE else None
        if cmo is not None and not cmo.empty:
            # Onde a coleta não alcança a CCEE o PLD chega com atraso: os dias que faltam, até hoje, vêm do CMO do ONS.
            amanha = pd.Timestamp.now(tz="America/Sao_Paulo").tz_localize(None).normalize() + pd.Timedelta(days=1)
            falta = cmo[(cmo["instante"] >= horario["hora"].max() + pd.Timedelta(hours=1)) & (cmo["instante"] < amanha)]
            if not falta.empty:
                extra = do_cmo(falta)[["sub", "hora", "preco", "no_piso"]].assign(estimado=True)
                horario = pd.concat([horario, extra], ignore_index=True)
    else:
        horario = do_cmo(ler("cmo"))
    horario["dia"] = horario["hora"].dt.normalize()
    diario = horario.groupby(["sub", "dia"], as_index=False).agg(
        preco=("preco", "mean"), horas=("preco", "size"), no_piso=("no_piso", "mean")
    )
    return horario, diario, oficial


def fechamento_mes(
    horario: pd.DataFrame, diario: pd.DataFrame, sub: str, mes_ini: pd.Timestamp
) -> dict:
    """Média do mês já conhecida e projeção de fechamento.

    As horas que faltam recebem a média dos últimos 7 dias completos; a faixa usa o dia
    mais barato e o mais caro desses 7 dias. É uma extrapolação simples, não um modelo.
    """
    proximo = mes_ini + pd.offsets.MonthBegin(1)
    h = horario[
        (horario["sub"] == sub)
        & (horario["hora"] >= mes_ini)
        & (horario["hora"] < proximo)
    ]
    total = int((proximo - mes_ini) / pd.Timedelta(hours=1))
    completos = diario[(diario["sub"] == sub) & (diario["horas"] == 24)].sort_values(
        "dia"
    )
    ult7 = completos["preco"].tail(7)
    piso = limites(mes_ini.year)[0]
    faltam = total - len(h)

    def fechar(preco: float) -> float:
        return (h["preco"].sum() + faltam * max(preco, piso)) / total

    return {
        "conhecido": h["preco"].mean() if len(h) else float("nan"),
        "ate": h["hora"].max() if len(h) else None,
        "horas": len(h),
        "total": total,
        "faltam": faltam,
        "base": ult7.mean(),
        "projecao": fechar(ult7.mean()),
        "baixo": fechar(ult7.min()),
        "alto": fechar(ult7.max()),
    }


def perfil_horario(
    horario: pd.DataFrame, sub: str, inicio: pd.Timestamp, fim: pd.Timestamp
) -> pd.DataFrame:
    """Preço médio por hora do dia, separado em dias úteis (segunda a sexta) e fim de semana."""
    d = horario[
        (horario["sub"] == sub) & (horario["dia"] >= inicio) & (horario["dia"] <= fim)
    ]
    tipo = np.where(d["hora"].dt.dayofweek < 5, "Segunda a sexta", "Sábado e domingo")
    return d.assign(h=d["hora"].dt.hour, tipo=tipo).pivot_table(
        index="h", columns="tipo", values="preco", aggfunc="mean"
    )


def preco_por_perfil(
    horario: pd.DataFrame, sub: str, inicio: pd.Timestamp, fim: pd.Timestamp
) -> pd.Series:
    """Preço médio pago por cada perfil de consumo de config.PERFIS_CARGA no período."""
    d = horario[
        (horario["sub"] == sub) & (horario["dia"] >= inicio) & (horario["dia"] <= fim)
    ]
    hora, util = d["hora"].dt.hour, d["hora"].dt.dayofweek < 5
    medias = {}
    for nome, (ini, fim_h, so_uteis) in config.PERFIS_CARGA.items():
        dentro = (
            (hora >= ini) & (hora < fim_h)
            if ini < fim_h
            else (hora >= ini) | (hora < fim_h)
        )
        if so_uteis:
            dentro &= util
        medias[nome] = d.loc[dentro, "preco"].mean()
    return pd.Series(medias)


# ---------------------------------------------------------------- projeção do NEWAVE

QUANTIS = {
    "min": 0.0,
    **{f"p{p}": p / 100 for p in range(5, 100, 5) if p != 50},
    "median": 0.5,
    "max": 1.0,
}


def newave_resumo(newave: pd.DataFrame) -> pd.DataFrame:
    """Uma linha por PMO, mês e submercado, com média e percentis do CMO e o PLD esperado.

    O PLD esperado é aproximado: parte da média do CMO e soma o efeito de limitar cada
    percentil ao piso e ao teto estrutural do PLD do ano (último valor conhecido depois).
    """
    larga = newave.pivot_table(
        index=["pmo", "mes", "sub"], columns="cenario", values="cmo", aggfunc="first"
    ).reset_index()
    larga.columns.name = None
    ordem = sorted((c for c in QUANTIS if c in larga.columns), key=QUANTIS.get)
    q = np.array([QUANTIS[c] for c in ordem])
    valores = larga[ordem].to_numpy(float)
    piso = larga["mes"].dt.year.map(lambda a: limites(a)[0]).to_numpy()
    teto = larga["mes"].dt.year.map(lambda a: limites(a)[1]).to_numpy()

    def area(m: np.ndarray) -> np.ndarray:
        return ((m[:, 1:] + m[:, :-1]) / 2 * np.diff(q)).sum(axis=1)

    limitados = np.clip(valores, piso[:, None], teto[:, None])
    larga["piso"], larga["teto"] = piso, teto
    larga["pld_esperado"] = np.clip(
        larga["mean"] + area(limitados) - area(valores), piso, teto
    )
    return larga


PERIODOS = [
    ("1º tri", (1, 2, 3)),
    ("2º tri", (4, 5, 6)),
    ("3º tri", (7, 8, 9)),
    ("4º tri", (10, 11, 12)),
    ("1º sem", tuple(range(1, 7))),
    ("2º sem", tuple(range(7, 13))),
    ("Ano", tuple(range(1, 13))),
]


def newave_periodos(resumo: pd.DataFrame, sub: str, ano: int, pmo=None) -> pd.DataFrame:
    """PLD esperado da projeção do NEWAVE por trimestre, semestre e ano, com a faixa P10 a P90.

    Média dos meses ponderada pelas horas de cada mês. P10 e P90 são a média dos percentis
    mensais já limitados a piso e teto, não o percentil da média do período: é faixa aproximada.
    Devolve vazio se a edição não cobre os 12 meses do ano.
    """
    pmo = resumo["pmo"].max() if pmo is None else pmo
    r = resumo[(resumo["pmo"] == pmo) & (resumo["sub"] == sub) & (resumo["mes"].dt.year == ano)]
    if r["mes"].dt.month.nunique() < 12:
        return pd.DataFrame()
    base = pd.DataFrame(
        {
            "mes": r["mes"].dt.month.to_numpy(),
            "horas": (r["mes"].dt.days_in_month * 24).to_numpy(),
            "esperado": r["pld_esperado"].to_numpy(),
            "p10": r["p10"].clip(lower=r["piso"], upper=r["teto"]).to_numpy(),
            "p90": r["p90"].clip(lower=r["piso"], upper=r["teto"]).to_numpy(),
        }
    )
    linhas = []
    for nome, meses in PERIODOS:
        g = base[base["mes"].isin(meses)]
        linhas.append(
            {"periodo": nome, **{c: float((g[c] * g["horas"]).sum() / g["horas"].sum()) for c in ("esperado", "p10", "p90")}}
        )
    return pd.DataFrame(linhas)


# ---------------------------------------------------------------- custo all-in


def tarifa_uso(
    tusd: pd.DataFrame,
    subgrupo: str,
    modalidade: str,
    fator_carga: float,
    parcela_ponta: float,
) -> dict:
    """Converte a TUSD do subgrupo em R$/MWh: parcela de energia e parcela de demanda.

    Demanda: tarifa em R$/kW por mês dividida pelas horas do mês vezes o fator de carga.
    Na modalidade Azul somam-se as demandas de ponta e fora de ponta, supostas iguais.
    """
    t = tusd[
        (tusd["detalhe"] == "Não se aplica")
        & (tusd["acessante"] == "Não se aplica")
        & (tusd["subgrupo"] == subgrupo)
        & (tusd["modalidade"] == modalidade)
    ]
    energia = t[t["unidade"] == "MWh"].set_index("posto")["tusd"]
    demanda = t[t["unidade"] == "kW"]["tusd"].sum()
    ponta, fora = energia.get("Ponta", np.nan), energia.get("Fora ponta", np.nan)
    return {
        "energia": parcela_ponta * ponta + (1 - parcela_ponta) * fora,
        "demanda": demanda / (0.730 * fator_carga),
    }


# ---------------------------------------------------------------- alertas


def alertas_mercado(
    horario: pd.DataFrame, diario: pd.DataFrame, ear: pd.DataFrame, hoje: pd.Timestamp
) -> list:
    """Alertas de mercado ativos, como pares (chave estável, texto)."""
    completos = diario[diario["horas"] == 24]
    ultimo = completos.loc[completos["sub"] == FOCO, "dia"].max()
    semana = ultimo - pd.Timedelta(days=7)
    avisos = []

    ult7 = completos[completos["dia"] > semana]
    spread7 = (
        ult7.loc[ult7["sub"] == FOCO, "preco"].mean()
        - ult7.loc[ult7["sub"] == REF, "preco"].mean()
    )
    if abs(spread7) >= config.ALERTA_SPREAD:
        avisos.append(
            (
                "spread",
                f"Spread {FOCO} − {REF} médio de 7 dias em {reais(spread7)}/MWh "
                f"(limiar {reais(config.ALERTA_SPREAD, 0)}).",
            )
        )

    piso7 = horario[(horario["sub"] == FOCO) & (horario["dia"] > semana)][
        "no_piso"
    ].mean()
    if piso7 >= config.ALERTA_PISO:
        avisos.append(
            (
                "piso",
                f"{num(100 * piso7, 0)}% das horas do {FOCO} ficaram no piso nos últimos 7 dias.",
            )
        )

    foco = completos[completos["sub"] == FOCO]
    p_dia = foco.loc[foco["dia"] == ultimo, "preco"].mean()
    media7 = foco[(foco["dia"] < ultimo) & (foco["dia"] >= semana)]["preco"].mean()
    if media7 and abs(p_dia / media7 - 1) >= config.ALERTA_VARIACAO:
        avisos.append(
            (
                "variacao",
                f"Preço do {FOCO} em {ultimo:%d/%m} está {num(100 * (p_dia / media7 - 1), 0)}% "
                f"contra a média dos 7 dias anteriores.",
            )
        )

    if ear is not None:
        e = ear[ear["sub"] == FOCO].sort_values("data")
        historico = e[
            (e["data"].dt.year < hoje.year)
            & (e["data"].dt.day_of_year == e["data"].max().day_of_year)
        ]["ear_pct"]
        if len(historico) and e["ear_pct"].iloc[-1] < historico.quantile(0.25):
            avisos.append(
                (
                    "reservatorio",
                    f"Reservatórios do {FOCO} abaixo do quartil inferior histórico para a data "
                    f"({num(historico.quantile(0.25), 1)}%).",
                )
            )
    return avisos


def fontes_com_problema(status: dict, rotulos: dict, hoje: pd.Timestamp) -> list:
    """Fontes com erro, bloqueio ou último dado além da tolerância, como (nome, rótulo, mensagem)."""
    problemas = []
    for nome, info in status.items():
        if nome not in rotulos:  # fonte que já saiu do coletor
            continue
        rotulo = rotulos[nome]
        if info["estado"] in ("erro", "bloqueada"):
            problemas.append((nome, rotulo, info["mensagem"]))
        elif info.get("ultimo_dado") and nome in config.TOLERANCIA_DIAS:
            dias = (hoje - pd.Timestamp(info["ultimo_dado"]).normalize()).days
            if dias > config.TOLERANCIA_DIAS[nome]:
                problemas.append((nome, rotulo, f"último dado há {dias} dias"))
    return problemas
