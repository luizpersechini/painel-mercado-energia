"""Coleta automática das fontes públicas do painel (ONS, CCEE, Banco Central, ANEEL, notícias).

Uso: python coleta.py            coleta tudo (incremental depois da primeira carga)
     python coleta.py cmo ear    coleta só as fontes indicadas
Cada fonte grava um parquet em dados/ e seu estado em dados/status.json.
A falha de uma fonte não interrompe as demais. Ao fim, alertas.py atualiza o resumo do dia
e envia o que for novo aos destinos configurados.
"""

from __future__ import annotations

import io
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import duckdb
import numpy as np
import pandas as pd
import requests

import config

TZ = ZoneInfo(config.FUSO)
STATUS = config.DADOS / "status.json"
TRAVA = config.DADOS / ".coletando"
HTTP = requests.Session()
# Cliente identificado e com cabeçalhos padrão de API: a CCEE recusa chamadas sem eles.
HTTP.headers.update({
    "User-Agent": "painel-energia/1.0 (coleta diaria de dados abertos)",
    "Accept": "application/json, text/csv, application/xml, */*",
    "Accept-Language": "pt-BR,pt;q=0.9",
})


def agora() -> datetime:
    return datetime.now(TZ)


# ---------------------------------------------------------------- utilidades


def _con() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute("LOAD httpfs")
    return con


def _gravar(df: pd.DataFrame, nome: str) -> None:
    destino = config.DADOS / f"{nome}.parquet"
    tmp = destino.with_suffix(".tmp")
    df.to_parquet(tmp, index=False)
    os.replace(tmp, destino)


def _ler(nome: str) -> pd.DataFrame | None:
    caminho = config.DADOS / f"{nome}.parquet"
    return pd.read_parquet(caminho) if caminho.exists() else None


def _baixar(consultas: dict) -> tuple[dict, dict]:
    """Executa uma consulta por arquivo remoto, em paralelo. Devolve (ok, falhas) por chave."""

    def um(item):
        chave, sql = item
        try:
            return chave, _con().execute(sql).df(), None
        except Exception as erro:  # arquivo ausente, esquema diferente, rede
            texto = str(erro).splitlines()[0]
            return chave, None, "HTTP 404: arquivo não publicado" if "HTTP 404" in texto else texto[:160]

    with ThreadPoolExecutor(8) as executor:
        resultados = list(executor.map(um, consultas.items()))
    ok = {c: df for c, df, e in resultados if e is None}
    falhas = {c: e for c, df, e in resultados if e is not None}
    return ok, falhas


def _resumo(ultimo, linhas: int, falhas: dict) -> dict:
    mensagem = f"{linhas:,} linhas".replace(",", ".")
    if falhas:
        nomes = ", ".join(str(c) for c in list(falhas)[:4])
        mensagem += f"; {len(falhas)} sem leitura ({nomes})"
    return {
        "ultimo_dado": None if ultimo is None else pd.Timestamp(ultimo).isoformat(),
        "mensagem": mensagem,
    }


# ---------------------------------------------------------------- ONS: arquivos anuais

ANUAIS = {
    "cmo": dict(
        arquivo="cmo_tm/CMO_SEMIHORARIO_{ano}.parquet",
        inicio=2021,
        data="instante",
        colunas="trim(id_subsistema) AS sub, CAST(din_instante AS TIMESTAMP) AS instante, "
        "TRY_CAST(val_cmo AS DOUBLE) AS cmo",
    ),
    "cmo_semanal": dict(
        arquivo="cmo_se/CMO_SEMANAL_{ano}.parquet",
        inicio=2021,
        data="semana",
        colunas="trim(id_subsistema) AS sub, CAST(din_instante AS TIMESTAMP) AS semana, "
        "TRY_CAST(val_cmomediasemanal AS DOUBLE) AS cmo_medio, TRY_CAST(val_cmoleve AS DOUBLE) AS cmo_leve, "
        "TRY_CAST(val_cmomedia AS DOUBLE) AS cmo_media, TRY_CAST(val_cmopesada AS DOUBLE) AS cmo_pesada",
    ),
    "ear": dict(
        arquivo="ear_subsistema_di/EAR_DIARIO_SUBSISTEMA_{ano}.parquet",
        inicio=2010,
        data="data",
        colunas="trim(id_subsistema) AS sub, CAST(CAST(ear_data AS DATE) AS TIMESTAMP) AS data, "
        "TRY_CAST(ear_max_subsistema AS DOUBLE) AS ear_max, "
        "TRY_CAST(ear_verif_subsistema_mwmes AS DOUBLE) AS ear_mwmes, "
        "TRY_CAST(ear_verif_subsistema_percentual AS DOUBLE) AS ear_pct",
    ),
    "ena": dict(
        arquivo="ena_subsistema_di/ENA_DIARIO_SUBSISTEMA_{ano}.parquet",
        inicio=2010,
        data="data",
        colunas="trim(id_subsistema) AS sub, CAST(CAST(ena_data AS DATE) AS TIMESTAMP) AS data, "
        "TRY_CAST(ena_bruta_regiao_mwmed AS DOUBLE) AS ena_mwmed, "
        "TRY_CAST(ena_bruta_regiao_percentualmlt AS DOUBLE) AS ena_pct_mlt",
    ),
    "carga": dict(
        arquivo="carga_energia_di/CARGA_ENERGIA_{ano}.parquet",
        inicio=2019,
        data="data",
        colunas="trim(id_subsistema) AS sub, CAST(CAST(din_instante AS DATE) AS TIMESTAMP) AS data, "
        "TRY_CAST(val_cargaenergiamwmed AS DOUBLE) AS carga_mwmed",
    ),
    "balanco": dict(
        arquivo="balanco_energia_subsistema_ho/BALANCO_ENERGIA_SUBSISTEMA_{ano}.parquet",
        inicio=2021,
        data="instante",
        colunas="trim(id_subsistema) AS sub, CAST(din_instante AS TIMESTAMP) AS instante, "
        "TRY_CAST(val_gerhidraulica AS DOUBLE) AS hidraulica, TRY_CAST(val_gertermica AS DOUBLE) AS termica, "
        "TRY_CAST(val_gereolica AS DOUBLE) AS eolica, TRY_CAST(val_gersolar AS DOUBLE) AS solar, "
        "TRY_CAST(val_carga AS DOUBLE) AS carga, TRY_CAST(val_intercambio AS DOUBLE) AS intercambio",
    ),
    "intercambio": dict(
        arquivo="intercambio_nacional_ho/INTERCAMBIO_NACIONAL_{ano}.parquet",
        inicio=2023,
        data="instante",
        colunas="CAST(din_instante AS TIMESTAMP) AS instante, trim(id_subsistema_origem) AS origem, "
        "trim(id_subsistema_destino) AS destino, TRY_CAST(val_intercambiomwmed AS DOUBLE) AS mwmed",
    ),
}


def _ons_anual(nome: str) -> dict:
    spec = ANUAIS[nome]
    hoje = agora().date()
    local = _ler(nome)
    if local is None:
        anos = list(range(spec["inicio"], hoje.year + 1))
    else:  # incremental: ano corrente e, na virada, o anterior
        anos = sorted({hoje.year, (hoje - timedelta(days=45)).year})
    consultas = {
        ano: f"SELECT {spec['colunas']} FROM read_parquet('{config.ONS}{spec['arquivo'].format(ano=ano)}')"
        for ano in anos
    }
    ok, falhas = _baixar(consultas)
    if not ok and local is None:
        raise RuntimeError(next(iter(falhas.values()), "sem dados"))
    partes = list(ok.values())
    if local is not None:
        partes.insert(0, local[~local[spec["data"]].dt.year.isin(list(ok))])
    total = pd.concat(partes, ignore_index=True).dropna(subset=[spec["data"]])
    total = total.drop_duplicates().sort_values(spec["data"]).reset_index(drop=True)
    _gravar(total, nome)
    return _resumo(total[spec["data"]].max(), len(total), falhas)


# ---------------------------------------------------------------- ONS: cortes de geração (mensal por usina)

CORTES = {
    "eolica": (
        "restricao_coff_eolica_tm/RESTRICAO_COFF_EOLICA_{ano}_{mes:02d}.parquet",
        (2023, 1),
    ),
    "solar": (
        "restricao_coff_fotovoltaica_tm/RESTRICAO_COFF_FOTOVOLTAICA_{ano}_{mes:02d}.parquet",
        (2024, 4),
    ),
}
# Estimativa do corte: geração de referência menos geração verificada, só nos
# intervalos de 30 minutos em que o ONS registrou restrição (MW médio x 0,5 h).
_CORTE = "greatest(val_geracaoreferencia - val_geracao, 0)"
_SQL_CORTES = f"""
SELECT '{{fonte}}' AS fonte, trim(id_subsistema) AS sub, trim(id_estado) AS uf,
       CAST(CAST(din_instante AS DATE) AS TIMESTAMP) AS data,
       sum(val_geracao) * 0.5 AS geracao_mwh,
       sum(CASE WHEN trim(cod_razaorestricao) = 'ENE' THEN {_CORTE} ELSE 0 END) * 0.5 AS corte_ene_mwh,
       sum(CASE WHEN trim(cod_razaorestricao) = 'CNF' THEN {_CORTE} ELSE 0 END) * 0.5 AS corte_cnf_mwh,
       sum(CASE WHEN trim(cod_razaorestricao) = 'REL' THEN {_CORTE} ELSE 0 END) * 0.5 AS corte_rel_mwh,
       sum(CASE WHEN cod_razaorestricao IS NOT NULL AND trim(cod_razaorestricao) NOT IN ('ENE', 'CNF', 'REL', '')
                THEN {_CORTE} ELSE 0 END) * 0.5 AS corte_outros_mwh
FROM read_parquet('{{url}}') GROUP BY ALL
"""


def _meses(inicio: tuple[int, int], fim: tuple[int, int]) -> list[tuple[int, int]]:
    ano, mes = inicio
    saida = []
    while (ano, mes) <= fim:
        saida.append((ano, mes))
        ano, mes = (ano + 1, 1) if mes == 12 else (ano, mes + 1)
    return saida


def _cortes() -> dict:
    hoje = agora().date()
    atual = (hoje.year, hoje.month)
    anterior = (hoje.year - 1, 12) if hoje.month == 1 else (hoje.year, hoje.month - 1)
    local = _ler("cortes")
    consultas = {}
    for fonte, (arquivo, inicio) in CORTES.items():
        for ano, mes in _meses(inicio, atual) if local is None else [anterior, atual]:
            url = config.ONS + arquivo.format(ano=ano, mes=mes)
            consultas[(fonte, ano, mes)] = _SQL_CORTES.format(fonte=fonte, url=url)
    ok, falhas = _baixar(consultas)
    if not ok and local is None:
        raise RuntimeError(next(iter(falhas.values()), "sem dados"))
    partes = list(ok.values())
    if local is not None:
        chave = list(zip(local["fonte"], local["data"].dt.year, local["data"].dt.month))
        partes.insert(0, local[[c not in ok for c in chave]])
    total = pd.concat(partes, ignore_index=True)
    total = (
        total.drop_duplicates(["fonte", "sub", "uf", "data"], keep="last")
        .sort_values("data")
        .reset_index(drop=True)
    )
    _gravar(total, "cortes")
    return _resumo(total["data"].max(), len(total), falhas)


# ---------------------------------------------------------------- Banco Central: IPCA


def _ipca() -> dict:
    r = HTTP.get(
        "https://api.bcb.gov.br/dados/serie/bcdata.sgs.433/dados",
        params={
            "formato": "json",
            "dataInicial": "01/01/2019",
            "dataFinal": agora().strftime("%d/%m/%Y"),
        },
        timeout=40,
    )
    r.raise_for_status()
    df = pd.DataFrame(r.json())
    df = pd.DataFrame(
        {
            "mes": pd.to_datetime(df["data"], format="%d/%m/%Y"),
            "var_pct": df["valor"].astype(float),
        }
    )
    _gravar(df, "ipca")
    return _resumo(df["mes"].max(), len(df), {})


# ---------------------------------------------------------------- ANEEL: tarifas de uso da distribuidora


def _tusd() -> dict:
    r = HTTP.get(config.ANEEL_TARIFAS, timeout=40)
    r.raise_for_status()
    url = next(
        x["url"]
        for x in r.json()["result"]["resources"]
        if x["format"].upper() == "PARQUET"
    )
    origem = f"read_parquet('{url}')"
    filtro = (
        f"SigAgente = '{config.DISTRIBUIDORA}' AND DscBaseTarifaria = 'Tarifa de Aplicação' "
        "AND DscSubGrupo LIKE 'A%' AND DscModalidadeTarifaria IN ('Azul', 'Verde') AND VlrTUSD > 0"
    )
    df = (
        _con()
        .execute(f"""
        SELECT DscREH AS resolucao, CAST(DatInicioVigencia AS TIMESTAMP) AS inicio_vigencia,
               CAST(DatFimVigencia AS TIMESTAMP) AS fim_vigencia, DscSubGrupo AS subgrupo,
               DscModalidadeTarifaria AS modalidade, NomPostoTarifario AS posto, DscUnidadeTerciaria AS unidade,
               DscClasse AS classe, DscSubClasse AS subclasse, DscDetalhe AS detalhe,
               SigAgenteAcessante AS acessante, VlrTUSD AS tusd
        FROM {origem}
        WHERE {filtro} AND DatInicioVigencia = (SELECT max(DatInicioVigencia) FROM {origem} WHERE {filtro})
        ORDER BY subgrupo, modalidade, posto, unidade
    """)
        .df()
        .drop_duplicates()
    )
    if df.empty:
        raise RuntimeError(f"sem tarifas para {config.DISTRIBUIDORA}")
    _gravar(df, "tusd")
    return _resumo(df["inicio_vigencia"].max(), len(df), {})


# ---------------------------------------------------------------- Notícias (títulos e links)


def _noticias() -> dict:
    import feedparser

    feeds = {
        tema: (
            "https://news.google.com/rss/search",
            {"q": f"{busca} when:14d", "hl": "pt-BR", "gl": "BR", "ceid": "BR:pt-419"},
        )
        for tema, busca in config.NOTICIAS_BUSCAS.items()
    }
    feeds.update({nome: (url, None) for nome, url in config.NOTICIAS_FEEDS.items()})
    filtro = re.compile(config.NOTICIAS_FILTRO, re.IGNORECASE)
    linhas, falhas = [], {}
    for nome, (url, parametros) in feeds.items():
        try:
            r = HTTP.get(url, params=parametros, timeout=40)
            r.raise_for_status()
            for item in feedparser.parse(r.content).entries:
                titulo = (item.get("title") or "").strip()
                publicado = item.get("published_parsed") or item.get("updated_parsed")
                if not titulo or not publicado:
                    continue
                direto = nome in config.NOTICIAS_FEEDS
                if direto and not filtro.search(titulo):
                    continue
                veiculo = (
                    nome if direto else (item.get("source", {}).get("title") or "")
                )
                if not direto and veiculo and titulo.endswith(f" - {veiculo}"):
                    titulo = titulo[: -len(veiculo) - 3]
                linhas.append(
                    {
                        "publicado": pd.Timestamp(
                            time.strftime("%Y-%m-%dT%H:%M:%S", publicado)
                        ),
                        "tema": "Setor" if direto else nome,
                        "titulo": titulo,
                        "veiculo": veiculo,
                        "link": item.get("link"),
                    }
                )
        except Exception as erro:
            falhas[nome] = str(erro)[:120]
    novo = pd.DataFrame(linhas)
    local = _ler("noticias")
    total = pd.concat(
        [d for d in (local, novo) if d is not None and not d.empty], ignore_index=True
    )
    if total.empty:
        raise RuntimeError("nenhum feed respondeu")
    corte = pd.Timestamp(agora().date() - timedelta(days=config.NOTICIAS_DIAS))
    total = total[total["publicado"] >= corte].drop_duplicates("titulo", keep="last")
    total = total.sort_values("publicado", ascending=False).reset_index(drop=True)
    _gravar(total, "noticias")
    return _resumo(total["publicado"].max(), len(total), falhas)


# ---------------------------------------------------------------- CCEE: PLD horário oficial

CCEE_API = "https://dadosabertos.ccee.org.br/api/3/action/package_show"
CCEE_SUBS = {"NORDESTE": "NE", "NORTE": "N", "SUDESTE": "SE", "SUL": "S"}


def _pld() -> dict:
    """PLD horário por submercado, dos arquivos anuais do portal de dados abertos da CCEE."""
    r = HTTP.get(CCEE_API, params={"id": "pld_horario"}, timeout=40)
    if r.status_code != 200 or "json" not in r.headers.get("content-type", ""):
        raise RuntimeError(f"HTTP {r.status_code}: API da CCEE recusou o acesso; o painel usa o CMO do ONS")
    recursos = {}
    for recurso in r.json()["result"]["resources"]:
        ano = re.fullmatch(r"pld_horario_(\d{4})", recurso["name"])
        if ano:
            recursos[int(ano.group(1))] = recurso["url"]
    hoje = agora().date()
    local = _ler("pld")
    anos = sorted(recursos) if local is None else sorted({hoje.year, (hoje - timedelta(days=45)).year} & set(recursos))
    partes, falhas = [], {}
    for ano in anos:
        try:
            csv = HTTP.get(recursos[ano], timeout=120)
            csv.raise_for_status()
            bruto = pd.read_csv(io.BytesIO(csv.content), sep=";", dtype={"MES_REFERENCIA": str})
            mes = bruto["MES_REFERENCIA"]
            dia = pd.to_datetime(mes + bruto["DIA"].astype(int).astype(str).str.zfill(2), format="%Y%m%d")
            partes.append(pd.DataFrame({
                "sub": bruto["SUBMERCADO"].str.strip().map(CCEE_SUBS),
                "hora": dia + pd.to_timedelta(bruto["HORA"].astype(int), unit="h"),
                "pld": bruto["PLD_HORA"].astype(float),
            }).dropna())
        except Exception as erro:
            falhas[ano] = str(erro)[:120]
    if not partes and local is None:
        raise RuntimeError(next(iter(falhas.values()), "sem dados"))
    lidos = {int(parte["hora"].dt.year.iloc[0]) for parte in partes if len(parte)}
    if local is not None:
        partes.insert(0, local[~local["hora"].dt.year.isin(lidos)])
    total = pd.concat(partes, ignore_index=True).drop_duplicates(["sub", "hora"], keep="last")
    total = total.sort_values(["hora", "sub"]).reset_index(drop=True)
    _gravar(total, "pld")
    return _resumo(total["hora"].max(), len(total), falhas)


# ---------------------------------------------------------------- CCEE: encargos, perdas e MVE


def _ccee_csv(conjunto: str, desde: int = 2023) -> tuple[pd.DataFrame, dict]:
    """Junta os arquivos (em geral anuais) de um conjunto de dados abertos da CCEE."""
    r = HTTP.get(CCEE_API, params={"id": conjunto}, timeout=40)
    if r.status_code != 200 or "json" not in r.headers.get("content-type", ""):
        raise RuntimeError(f"HTTP {r.status_code}: API da CCEE recusou o acesso a {conjunto}")
    partes, falhas = [], {}
    for recurso in r.json()["result"]["resources"]:
        anos = [int(a) for a in re.findall(r"(?<!\d)20\d{2}(?!\d)", recurso["name"])]
        if anos and max(anos) < desde:
            continue
        try:
            csv = HTTP.get(recurso["url"], timeout=120)
            csv.raise_for_status()
            try:  # a codificação e o separador variam de arquivo para arquivo
                texto = csv.content.decode("utf-8-sig")
            except UnicodeDecodeError:
                texto = csv.content.decode("latin-1")
            cabecalho = texto.split("\n", 1)[0]
            sep = ";" if cabecalho.count(";") >= cabecalho.count(",") else ","
            partes.append(pd.read_csv(io.StringIO(texto), sep=sep))
        except Exception as erro:
            falhas[recurso["name"]] = str(erro)[:120]
    if not partes:
        raise RuntimeError(next(iter(falhas.values()), f"{conjunto} sem arquivos"))
    return pd.concat(partes, ignore_index=True), falhas


def _encargos() -> dict:
    """Encargos e perdas por mês de referência, em R$ e em R$/MWh de consumo.

    ESS apurado é o encargo gerado no mês; ESS pago é o que restou para os consumidores
    depois do alívio com penalidades e sobras financeiras do mercado de curto prazo.
    """
    falhas = {}

    def tabela(conjunto: str, colunas: dict, agregar: bool = False) -> pd.DataFrame:
        bruto, erros = _ccee_csv(conjunto)
        falhas.update(erros)
        bruto = bruto.rename(columns={"MES_REFERENCIA": "mes", **colunas})[["mes", *colunas.values()]]
        bruto["mes"] = bruto["mes"].astype(int)
        return bruto.groupby("mes", as_index=False).sum() if agregar else bruto.drop_duplicates("mes")

    partes = [
        tabela(
            "encargo_horario_submercado",
            {"TOTAL_NAO_AJUSTADO_ESS": "ess_apurado_rs", "CONSUMO_REFERENCIA_ESS": "ess_consumo_mwh"},
            agregar=True,
        ),
        tabela(
            "encargo_pgto_mensal",
            {
                "PAGAMENTO_ENCARGO_ESS": "ess_pago_rs",
                "PAGAMENTO_ENCARGO_SE": "seg_energetica_rs",
                "RESERVA_ALIVIO_ESS": "alivio_rs",
                "SOBRA_EXCED_FINANCEIRO_MA": "sobra_rs",
            },
        ),
        tabela("reserva_encargo", {"ENCARGO_ENERGIA_RESERVA": "eer_rs"}),
        tabela("energia_reserva_consumo_referencia", {"TRC_SEG_ENER": "eer_consumo_mwh"}),
        tabela("perda_rb_mes", {"FATOR_PERDA_CONSUMO": "perda_consumo_pct"}),
    ]
    total = partes[0]
    for parte in partes[1:]:
        total = total.merge(parte, on="mes", how="outer")
    total["mes"] = pd.to_datetime(total["mes"].astype(str), format="%Y%m")
    total["ess_apurado_rs_mwh"] = total["ess_apurado_rs"] / total["ess_consumo_mwh"]
    total["ess_pago_rs_mwh"] = (total["ess_pago_rs"] + total["seg_energetica_rs"]) / total["ess_consumo_mwh"]
    total["eer_rs_mwh"] = total["eer_rs"] / total["eer_consumo_mwh"]
    total = total.sort_values("mes").reset_index(drop=True)
    _gravar(total, "encargos")
    return _resumo(total.loc[total["eer_rs_mwh"].notna(), "mes"].max(), len(total), falhas)


def _mve() -> dict:
    """Produtos negociados no Mecanismo de Venda de Excedentes, com preço marginal."""
    bruto, falhas = _ccee_csv("mve_resumo_produto", desde=2019)
    processamento = pd.to_datetime(bruto["PROCESSAMENTO"].astype(str), format="%Y%m")
    negociado = bruto["OCORRENCIA_NEGOCIACAO"].astype(str).str.strip().str.upper().str.startswith("S")
    df = pd.DataFrame(
        {
            "processamento": processamento,
            "produto": bruto["PRODUTO"].astype(str),
            "vigencia": bruto["VIGENCIA"].astype(str),
            "tipo_energia": bruto["TIPO_ENERGIA"].astype(str),
            "modalidade": bruto["MODALIDADE_PRECO"].astype(str),
            "sub": bruto["SUBMERCADO"].astype(str).str.strip().map(CCEE_SUBS),
            "inicio": pd.to_datetime(bruto["INICIO_SUPRIMENTO"], format="%d/%m/%Y %H:%M", errors="coerce"),
            "mwmed": pd.to_numeric(bruto["MONTANTE_NEGOCIADO_MWM"], errors="coerce"),
            "mwh": pd.to_numeric(bruto["MONTANTE_NEGOCIADO_MWH"], errors="coerce"),
            "preco": pd.to_numeric(bruto["PRECO_MARGINAL"], errors="coerce"),
        }
    )[negociado]
    df = df.sort_values(["processamento", "inicio", "produto"]).reset_index(drop=True)
    _gravar(df, "mve")
    resumo = _resumo(processamento.max(), len(df), falhas)
    resumo["mensagem"] = resumo["mensagem"].replace("linhas", "produtos negociados desde 2019")
    return resumo


# ---------------------------------------------------------------- ONS: programação do dia seguinte (DESSEM)

_SQL_DESSEM = """
    SELECT trim(cod_subsistema) AS sub,
           CAST(din_programacaodia AS TIMESTAMP) + (num_patamar - 1) * INTERVAL 30 MINUTE AS instante,
           TRY_CAST(val_demanda AS DOUBLE) AS demanda,
           TRY_CAST(val_ger_hidraulica AS DOUBLE) + coalesce(TRY_CAST(val_ger_pch AS DOUBLE), 0) AS hidraulica,
           TRY_CAST(val_ger_termica AS DOUBLE) + coalesce(TRY_CAST(val_ger_pct AS DOUBLE), 0) AS termica,
           TRY_CAST(val_ger_eolica AS DOUBLE) AS eolica,
           TRY_CAST(val_ger_fotovoltaica AS DOUBLE) AS solar,
           TRY_CAST(val_ger_mmgd AS DOUBLE) AS mmgd
    FROM read_parquet('{url}')
"""


def _dessem() -> dict:
    """Demanda e geração por fonte programadas pelo DESSEM, em base semi-horária, por subsistema."""
    hoje = pd.Timestamp(agora().date())
    local = _ler("dessem")
    inicio = hoje - pd.Timedelta(days=45 if local is None else 3)
    amanha = hoje + pd.Timedelta(days=1)
    consultas = {
        dia: _SQL_DESSEM.format(
            url=config.ONS + f"balanco_dessem_detalhe/BALANCO_DESSEM_DETALHE_{dia:%Y_%m_%d}.parquet"
        )
        for dia in pd.date_range(inicio, amanha)
    }
    ok, falhas = _baixar(consultas)
    falhas.pop(amanha, None)  # a programação de amanhã só sai no fim da tarde
    if not ok and local is None:
        raise RuntimeError(next(iter(falhas.values()), "sem dados"))
    partes = list(ok.values())
    if local is not None:
        partes.insert(0, local[~local["instante"].dt.normalize().isin(list(ok))])
    total = pd.concat(partes, ignore_index=True).drop_duplicates(["sub", "instante"], keep="last")
    total = total[total["instante"] >= hoje - pd.Timedelta(days=120)]
    total = total.sort_values(["instante", "sub"]).reset_index(drop=True)
    _gravar(total, "dessem")
    resumo = _resumo(total["instante"].max(), len(total), {})
    ausentes = [f"{dia:%d/%m}" for dia, erro in falhas.items() if "404" in erro]
    outras = [f"{dia:%d/%m}" for dia, erro in falhas.items() if "404" not in erro]
    if ausentes:
        resumo["mensagem"] += f"; ONS não publicou {', '.join(ausentes[:6])}"
    if outras:
        resumo["mensagem"] += f"; {len(outras)} sem leitura ({', '.join(outras[:4])})"
    return resumo


# ---------------------------------------------------------------- ONS: projeção do NEWAVE (PMO)

_SQL_NEWAVE = """
    SELECT CAST(strptime(cod_pmo || '-01', '%Y-%m-%d') AS TIMESTAMP) AS pmo,
           CAST(dat_inicio AS TIMESTAMP) AS mes,
           CASE cod_elemento WHEN '1' THEN 'SE' WHEN '2' THEN 'S' WHEN '3' THEN 'NE' WHEN '4' THEN 'N' END AS sub,
           nom_cenario AS cenario, val_variavel AS cmo
    FROM read_parquet('{url}')
    WHERE tip_agregacao = 'SBM' AND cod_variavel = 'CMO' AND nom_patamar = '0_Média'
"""


def _newave() -> dict:
    """CMO mensal por submercado e cenário, da simulação final do NEWAVE de cada PMO."""
    mes_atual = pd.Timestamp(agora().date()).replace(day=1)
    local = _ler("newave")
    proximo = mes_atual + pd.offsets.MonthBegin(1)
    edicoes = pd.date_range(mes_atual - pd.offsets.MonthBegin(12) if local is None else mes_atual, proximo, freq="MS")
    if local is not None:  # edição já gravada não é baixada de novo (cada arquivo leva perto de um minuto)
        edicoes = [pmo for pmo in edicoes if pmo not in set(local["pmo"])]
    consultas = {
        pmo: _SQL_NEWAVE.format(
            url=config.ONS + f"newave_resultados_pmo/NEWAVE_RESULTADOS_PMO_{pmo:%Y_%m}.parquet"
        )
        for pmo in edicoes
    }
    ok, falhas = _baixar(consultas)
    falhas.pop(proximo, None)  # o PMO do mês seguinte sai nos últimos dias do mês
    if not ok and local is None:
        raise RuntimeError(next(iter(falhas.values()), "sem dados"))
    partes = [parte for parte in ok.values() if len(parte)]
    if local is not None:
        partes.insert(0, local[~local["pmo"].isin(list(ok))])
    total = pd.concat(partes, ignore_index=True).dropna(subset=["sub"])
    total = total.drop_duplicates(["pmo", "mes", "sub", "cenario"], keep="last")
    total = total.sort_values(["pmo", "mes", "sub", "cenario"]).reset_index(drop=True)
    _gravar(total, "newave")
    faltas = {f"{d:%m/%Y}": e for d, e in falhas.items() if local is not None}
    return _resumo(total["pmo"].max(), len(total), faltas)


# ---------------------------------------------------------------- Dcide: boletim semanal (desligado por padrão)

_DCIDE_LINHA = re.compile(
    r"(Convencional|Incentivada 50%)\s+(Trimestre|Longo Prazo)[¹²]?\s+(\d{1,4},\d{2})"
    r"\s+(-?\d+,\d+)%?(?:\s*/chevron-\w+)?\s+(-?\d+,\d+)%?(?:\s*/chevron-\w+)?\s+(-?\d+,\d+)%?"
)
_DCIDE_DATA = re.compile(r"(\d{2})[/-](\d{2})[/-](\d{4})\s*/\s*Semana\s*(\d{1,2})")


def ler_boletim_dcide(caminho) -> pd.DataFrame:
    """Extrai os quatro índices da tabela do boletim (não guarda o texto do relatório)."""
    from pypdf import PdfReader

    texto = "\n".join(
        pagina.extract_text() or "" for pagina in PdfReader(caminho).pages
    )
    data = _DCIDE_DATA.search(texto)
    if not data:
        raise ValueError("data do boletim não encontrada")
    dia, mes, ano, semana = (int(x) for x in data.groups())
    numero = lambda s: float(s.replace(".", "").replace(",", "."))
    linhas = [
        {
            "data": pd.Timestamp(ano, mes, dia),
            "semana": semana,
            "fonte": fonte,
            "prazo": prazo,
            "valor": numero(valor),
            "var_semana_pct": numero(vs),
            "var_mes_pct": numero(vm),
            "var_ano_pct": numero(va),
        }
        for fonte, prazo, valor, vs, vm, va in _DCIDE_LINHA.findall(texto)
    ]
    if len(linhas) != 4:
        raise ValueError(f"esperados 4 índices, encontrados {len(linhas)}")
    return pd.DataFrame(linhas)


def _dcide() -> dict:
    """Índices da curva forward e prêmio de modulação que a Dcide mostra sem login no denergia.com.br.

    Consulta interna: o painel não leva estes dados à versão pública (ver app.py).
    """
    if not config.DCIDE_ATIVO:
        return {"estado": "desativada", "ultimo_dado": None, "mensagem": "desligada; liga com PAINEL_DCIDE=1 no arquivo .env"}
    r = HTTP.get(config.DCIDE_INDICES, timeout=40)
    r.raise_for_status()
    dados = r.json()["data"]
    oficial = dados["indices_curva_forward_por_data"]["tabela"]
    variacoes = {"var_semana_pct": "variacao_semanal", "var_mes_pct": "variacao_mensal", "var_ano_pct": "variacao_anual"}
    linhas = []
    for serie in dados["indices_curva_forward_evolucao_historica"]:
        legenda = serie["legenda"]
        prazo = next(p for p in ("Trimestre", "Longo Prazo") if legenda.endswith(p))
        datas = pd.to_datetime(serie["chart"]["categoryAxis"]["categories"], format="%d/%m/%Y")
        valores = pd.to_numeric(pd.Series(serie["chart"]["series"][0]["data"]), errors="coerce")
        da_semana = oficial.get(serie["slug"], {})
        for i, (data, valor) in enumerate(zip(datas, valores)):
            ultima = i == len(datas) - 1  # as variações oficiais só vêm para a semana mais recente
            linhas.append(
                {
                    "data": data,
                    "semana": int(data.isocalendar().week),
                    "fonte": legenda[: -len(prazo)].strip(),
                    "prazo": prazo,
                    "valor": valor,
                    **{nome: float(da_semana[chave]) if ultima and chave in da_semana else float("nan") for nome, chave in variacoes.items()},
                }
            )
    nova = pd.DataFrame(linhas).dropna(subset=["valor"])
    local = _ler("dcide")
    total = nova if local is None else pd.concat([local, nova], ignore_index=True)
    total = total.drop_duplicates(["data", "fonte", "prazo"], keep="last").sort_values("data").reset_index(drop=True)
    _gravar(total, "dcide")

    falhas = {}
    try:
        m = HTTP.get(config.DCIDE_MODULACAO, timeout=40)
        m.raise_for_status()
        corpo = m.json()["data"]["tabela"]["body"]
        mod = pd.DataFrame(
            {
                "data": pd.to_datetime([x["eolica_date"] for x in corpo], format="%d/%m/%Y"),
                "sub": [x["label"] for x in corpo],
                "eolica": [x["eolica"] for x in corpo],
                "solar": [x["solar"] for x in corpo],
                "hidraulica": [x["hidraulica"] for x in corpo],
                "pld": [x["valor_pld"] for x in corpo],
            }
        )
        antigo = _ler("modulacao")
        mod = mod if antigo is None else pd.concat([antigo, mod], ignore_index=True)
        _gravar(mod.drop_duplicates(["data", "sub"], keep="last").sort_values("data").reset_index(drop=True), "modulacao")
    except Exception as erro:
        falhas["modulação"] = str(erro)[:120]
    return _resumo(total["data"].max(), len(total), falhas)


# ---------------------------------------------------------------- CCEE: contraparte, MRE, consumo por ramo, PLD sombra


def _texto(serie: pd.Series) -> pd.Series:
    return serie.fillna("").astype(str).str.strip()


def _data_br(serie: pd.Series) -> pd.Series:
    return pd.to_datetime(serie, format="%d/%m/%Y", errors="coerce")


def _mes_ref(serie: pd.Series) -> pd.Series:
    return pd.to_datetime(serie.astype(str).str.strip(), format="%Y%m", errors="coerce")


def _contraparte() -> dict:
    """Fator de alavancagem declarado pelos agentes e desligamentos da CCEE.

    Comercializadores ficam com o histórico de eventos dos dois últimos anos; das demais
    classes fica só o evento mais recente de cada agente.
    """
    falhas = {}
    bruto, erros = _ccee_csv("fator_alavancagem", desde=agora().year - 1)
    falhas.update(erros)
    df = pd.DataFrame(
        {
            "sigla": _texto(bruto["SIGLA_AGENTE"]),
            "razao": _texto(bruto["NOME_RAZAO_SOCIAL"]),
            "classe": _texto(bruto["NOME_CLASSE"]),
            "data": _data_br(bruto["DATA_INICIO_EVENTO"]),
            "evento": _texto(bruto["TIPO_EVENTO"]),
            "fator": pd.to_numeric(bruto["FATOR_ALAVANCAGEM"], errors="coerce"),
            "observacao": _texto(bruto["OBSERVACAO_FATOR_ALAVANCAGEM"]),
            "informado": _texto(bruto["FATOR_ALAVANCAGEM_INFORMADO"]).str.upper().str.startswith("S"),
            "envio": _data_br(bruto["DATA_ENVIO_FATOR_ALAVANCAGEM"]),
        }
    ).dropna(subset=["data"])
    df = df.sort_values(["data", "envio"], na_position="first").drop_duplicates(["sigla", "data", "evento"], keep="last")
    comercial = df["classe"] == "Comercializador"
    df = pd.concat([df[comercial], df[~comercial].drop_duplicates("sigla", keep="last")], ignore_index=True)
    _gravar(df.drop(columns="envio"), "alavancagem")

    partes = []
    for conjunto in ("desligamento_compulsorio", "desligamento_voluntario"):
        bruto, erros = _ccee_csv(conjunto)
        falhas.update(erros)
        partes.append(
            pd.DataFrame(
                {
                    "agente": _texto(bruto["AGENTE_DESLIGADO"]),
                    "classe": _texto(bruto["CLASSE_DESLIGADO"]),
                    "data": _data_br(bruto["DATA_DESLIGAMENTO"]),
                    "tipo": _texto(bruto["TIPO_DESLIGAMENTO"]),
                    "sucessao": _texto(bruto["TIPO_SUCESSAO"]),
                }
            )
        )
    desligados = pd.concat(partes, ignore_index=True).dropna(subset=["data"]).drop_duplicates()
    _gravar(desligados.sort_values("data").reset_index(drop=True), "desligamentos")

    bruto, erros = _ccee_csv("desligamento_descumprimento")
    falhas.update(erros)
    proc = pd.DataFrame(
        {
            "agente": _texto(bruto["SIGLA"]),
            "classe": _texto(bruto["CLASSE"]),
            "status": _texto(bruto["STATUS"]),
            "inicio": _data_br(bruto["INICIO_MONITORAMENTO"]),
            "desligamento": _data_br(bruto["DATA_DESLIGAMENTO"]),
            "descumprimento": _texto(bruto["TIPOS_DESCUMPRIMENTOS"]),
            "publicacao": _data_br(bruto["DATA_PUBLICACAO"]),
        }
    )
    proc = proc[(proc["agente"] != "") & (proc["publicacao"] == proc["publicacao"].max())]
    _gravar(proc.reset_index(drop=True), "descumprimentos")
    resumo = _resumo(df["data"].max(), len(df), falhas)
    resumo["mensagem"] += f"; {len(desligados)} desligamentos; {len(proc)} registros de descumprimento"
    return resumo


def _mre() -> dict:
    """Geração e garantia física das hidrelétricas do MRE; a razão entre as duas é o fator de ajuste (GSF)."""
    falhas = {}

    def ler(conjunto: str) -> pd.DataFrame:
        bruto, erros = _ccee_csv(conjunto)
        falhas.update(erros)
        return bruto.assign(mes=_mes_ref(bruto["MES_REFERENCIA"]))

    mensal = ler("mre_mensal").drop_duplicates("mes").set_index("mes")
    ger, gf = ler("geracao_submercado"), ler("garantia_fisica_sazo_mre_submercado")
    for tabela in (ger, gf):
        tabela["sub"] = _texto(tabela["SUBMERCADO"]).str.upper().map(CCEE_SUBS)
    por_sub = ger.drop_duplicates(["mes", "sub"]).merge(
        gf.drop_duplicates(["mes", "sub"])[["mes", "sub", "GARANTIA_FISICA_SAZO_MRE_OPCOM"]], on=["mes", "sub"], how="left"
    )
    por_sub = por_sub.rename(columns={"GERACAO_MRE": "geracao", "GARANTIA_FISICA_SAZO_MRE_OPCOM": "gf"})
    por_sub = por_sub[["mes", "sub", "geracao", "gf"]].dropna(subset=["sub"])
    # garantia física na base da geração: aplica as perdas e a disponibilidade apuradas no mês
    ajuste = mensal["GARANTIA_FISICA_MODULADA_FDISP"] / mensal["GARANTIA_FISICA_SAZONALIZADA_MRE"]
    por_sub["gf"] = por_sub["gf"] * por_sub["mes"].map(ajuste)
    sin = por_sub.groupby("mes", as_index=False)["geracao"].sum().assign(sub="SIN")
    sin["gf"] = sin["mes"].map(mensal["GARANTIA_FISICA_MODULADA_FDISP"])
    total = pd.concat([por_sub, sin], ignore_index=True)
    total["gsf"] = total["geracao"] / total["gf"]
    total["teo"] = total["mes"].map(mensal["CUSTO_MRE"])
    total = total.dropna(subset=["geracao", "gf"]).sort_values(["mes", "sub"]).reset_index(drop=True)
    _gravar(total, "mre")
    return _resumo(total["mes"].max(), len(total), falhas)


def _consumo_ramo() -> dict:
    """Consumo no mercado livre por ramo de atividade, em MW médios."""
    bruto, falhas = _ccee_csv("consumo_ramo_atividade")
    df = pd.DataFrame(
        {
            "mes": _mes_ref(bruto["MES_REFERENCIA"]),
            "ramo": _texto(bruto["RAMO_ATIVIDADE"]),
            "livre": pd.to_numeric(bruto["CONSUMO_CL_ESP_ACL"], errors="coerce"),
            "autoprodutor": pd.to_numeric(bruto["CONSUMO_AUTOP_ACL"], errors="coerce"),
        }
    ).dropna(subset=["mes"])
    df = df.drop_duplicates(["mes", "ramo"]).sort_values(["mes", "ramo"]).reset_index(drop=True)
    _gravar(df, "consumo_ramo")
    return _resumo(df["mes"].max(), len(df), falhas)


def _pld_sombra() -> dict:
    """PLD sombra: preço horário calculado pela CCEE com uma metodologia em teste, ao lado do oficial."""
    bruto, falhas = _ccee_csv("pld_sombra", desde=2022)
    dia = pd.to_datetime(
        bruto["MES_REFERENCIA"].astype(str).str.strip() + bruto["DIA"].astype(int).astype(str).str.zfill(2),
        format="%Y%m%d",
        errors="coerce",
    )
    df = pd.DataFrame(
        {
            "sub": _texto(bruto["SUBMERCADO"]).str.upper().map(CCEE_SUBS),
            "hora": dia + pd.to_timedelta(pd.to_numeric(bruto["HORA"], errors="coerce"), unit="h"),
            "tipo": _texto(bruto["TIPO_SOMBRA"]),
            "pld_sombra": pd.to_numeric(bruto["PLD_SOMBRA"], errors="coerce"),
        }
    ).dropna()
    df = df.drop_duplicates(["sub", "hora", "tipo"]).sort_values(["hora", "sub"]).reset_index(drop=True)
    _gravar(df, "pld_sombra")
    return _resumo(df["hora"].max(), len(df), falhas)


# ---------------------------------------------------------------- ONS: térmicas, vertimento e capacidade

_SQL_TERMICA = """
SELECT CAST(CAST(din_instante AS DATE) AS TIMESTAMP) AS data, trim(id_subsistema) AS sub,
       CAST(cod_usinaplanejamento AS INTEGER) AS cod, any_value(trim(nom_usina)) AS usina, any_value(trim(ceg)) AS ceg,
       avg(TRY_CAST(val_verifgeracao AS DOUBLE)) AS geracao,
       avg(TRY_CAST(val_verifordemdemeritoacimadainflex AS DOUBLE)) AS merito,
       avg(TRY_CAST(val_verifinflexibilidade AS DOUBLE)) AS inflexibilidade,
       avg(TRY_CAST(val_verifrazaoeletrica AS DOUBLE)) AS razao_eletrica,
       avg(TRY_CAST(val_verifgarantiaenergetica AS DOUBLE)) AS garantia_energetica
FROM read_parquet('{url}')
GROUP BY 1, 2, 3
"""
_SQL_CVU = """
SELECT CAST(dat_iniciosemana AS TIMESTAMP) AS semana, trim(id_subsistema) AS sub,
       CAST(cod_usinaplanejamento AS INTEGER) AS cod, trim(nom_usina) AS usina, TRY_CAST(val_cvu AS DOUBLE) AS cvu
FROM read_parquet('{url}')
"""
_SQL_POTENCIA = """
SELECT trim(ceg) AS ceg, sum(val_potenciaefetiva) AS potencia
FROM read_parquet('{url}')
WHERE dat_desativacao IS NULL AND trim(nom_tipousina) IN ('TÉRMICA', 'NUCLEAR')
GROUP BY 1
"""


def _mensal_ons(nome: str, modelo: str, sql: str, primeira_carga: int, manter: int) -> tuple[pd.DataFrame, dict]:
    """Arquivos mensais do ONS agregados por dia: carga inicial de alguns meses, depois mês atual e anterior."""
    hoje = agora().date()
    local = _ler(nome)
    atras = primeira_carga if local is None else 1
    inicio = hoje.replace(day=1)
    for _ in range(atras):
        inicio = (inicio - timedelta(days=1)).replace(day=1)
    consultas = {
        (ano, mes): sql.format(url=config.ONS + modelo.format(ano=ano, mes=mes))
        for ano, mes in _meses((inicio.year, inicio.month), (hoje.year, hoje.month))
    }
    ok, falhas = _baixar(consultas)
    if not ok and local is None:
        raise RuntimeError(next(iter(falhas.values()), "sem dados"))
    partes = list(ok.values())
    if local is not None:
        chaves = local["data"].dt.year * 100 + local["data"].dt.month
        partes.insert(0, local[~chaves.isin([ano * 100 + mes for ano, mes in ok])])
    total = pd.concat(partes, ignore_index=True).dropna(subset=["data"])
    corte = pd.Timestamp(hoje) - pd.DateOffset(months=manter)
    total = total[total["data"] >= corte].sort_values("data").reset_index(drop=True)
    _gravar(total, nome)
    falhas = {f"{mes:02d}/{ano}": erro for (ano, mes), erro in falhas.items() if (ano, mes) != (hoje.year, hoje.month)}
    return total, falhas


def _termicas() -> dict:
    """Custo variável (CVU) por usina, potência instalada e geração térmica verificada por motivo de despacho."""
    hoje = agora().date()
    despacho, falhas = _mensal_ons(
        "termica_despacho",
        "geracao_termica_despacho_2_ho/GERACAO_TERMICA_DESPACHO-2_{ano}_{mes:02d}.parquet",
        _SQL_TERMICA,
        primeira_carga=13,
        manter=25,
    )
    ok, erros = _baixar(
        {
            ano: _SQL_CVU.format(url=f"{config.ONS}cvu_usitermica_se/CVU_USINA_TERMICA_{ano}.parquet")
            for ano in (hoje.year - 1, hoje.year)
        }
    )
    if not ok:
        raise RuntimeError(next(iter(erros.values()), "CVU sem dados"))
    cvu = pd.concat(ok.values(), ignore_index=True).dropna(subset=["semana", "cvu"])
    cvu = cvu.drop_duplicates(["semana", "cod"], keep="last").sort_values(["semana", "cvu"]).reset_index(drop=True)
    _gravar(cvu, "cvu")

    potencia, erro_pot = _baixar({"potencia": _SQL_POTENCIA.format(url=f"{config.ONS}capacidade-geracao/CAPACIDADE_GERACAO.parquet")})
    falhas.update(erro_pot)
    atual = cvu[cvu["semana"] == cvu["semana"].max()][["cod", "sub", "usina", "cvu"]]
    recente = despacho[despacho["data"] > despacho["data"].max() - pd.Timedelta(days=30)]
    por_usina = recente.groupby("cod", as_index=False).agg(ceg=("ceg", "last"), geracao_30d=("geracao", "mean"))
    usinas = atual.merge(por_usina, on="cod", how="left")
    if "potencia" in potencia:
        usinas = usinas.merge(potencia["potencia"], on="ceg", how="left")
    else:
        usinas["potencia"] = float("nan")
    _gravar(usinas.sort_values("cvu").reset_index(drop=True), "termicas")
    resumo = _resumo(despacho["data"].max(), len(despacho), falhas)
    resumo["mensagem"] += f"; CVU de {len(usinas)} usinas na semana de {cvu['semana'].max():%d/%m}"
    return resumo


_SQL_VERTIMENTO = """
SELECT CAST(CAST(din_instante AS DATE) AS TIMESTAMP) AS data, trim(id_subsistema) AS sub,
       sum(TRY_CAST(val_energiavertidaturbinavel AS DOUBLE)) / count(DISTINCT din_instante) AS vertida_mwmed,
       sum(TRY_CAST(val_geracao AS DOUBLE)) / count(DISTINCT din_instante) AS geracao_mwmed
FROM read_parquet('{url}')
GROUP BY 1, 2
"""


def _vertimento() -> dict:
    """Energia que as hidrelétricas verteram mas poderiam ter turbinado, por subsistema e dia."""
    total, falhas = _mensal_ons(
        "vertimento",
        "energia_vertida_turbinavel_ho/ENERGIA_VERTIDA_TURBINAVEL_{ano}_{mes:02d}.parquet",
        _SQL_VERTIMENTO,
        primeira_carga=24,
        manter=37,
    )
    return _resumo(total["data"].max(), len(total), falhas)


_FONTE_CAPACIDADE = {"HIDROELÉTRICA": "hidraulica", "TÉRMICA": "termica", "NUCLEAR": "termica", "EOLIELÉTRICA": "eolica", "FOTOVOLTAICA": "solar"}


def _capacidade() -> dict:
    """Potência instalada das usinas despachadas pelo ONS, por subsistema e fonte, mês a mês desde 2015."""
    sql = (
        "SELECT trim(id_subsistema) AS sub, trim(nom_tipousina) AS tipo, TRY_CAST(dat_entradaoperacao AS DATE) AS entrada, "
        "TRY_CAST(dat_desativacao AS DATE) AS saida, TRY_CAST(val_potenciaefetiva AS DOUBLE) AS mw "
        f"FROM read_parquet('{config.ONS}capacidade-geracao/CAPACIDADE_GERACAO.parquet')"
    )
    ok, falhas = _baixar({"capacidade": sql})
    if not ok:
        raise RuntimeError(next(iter(falhas.values()), "sem dados"))
    u = ok["capacidade"].dropna(subset=["entrada", "mw"])
    u["fonte"] = u["tipo"].map(_FONTE_CAPACIDADE)
    u = u[u["sub"].isin(config.SUBS)].dropna(subset=["fonte"])
    for coluna in ("entrada", "saida"):
        u[coluna] = pd.to_datetime(u[coluna]).dt.to_period("M").dt.to_timestamp()
    meses = pd.date_range("2015-01-01", pd.Timestamp(agora().date()).replace(day=1), freq="MS")

    def acumulado(coluna: str) -> pd.DataFrame:
        tabela = u.dropna(subset=[coluna]).pivot_table(index=coluna, columns=["sub", "fonte"], values="mw", aggfunc="sum")
        return tabela.sort_index().fillna(0).cumsum().reindex(meses, method="ffill").fillna(0)

    entrou = acumulado("entrada")
    ativa = entrou - acumulado("saida").reindex(columns=entrou.columns).fillna(0)
    df = ativa.stack(["sub", "fonte"], future_stack=True).rename("mw").reset_index()
    df.columns = ["mes", "sub", "fonte", "mw"]
    _gravar(df, "capacidade")
    return _resumo(u["entrada"].max(), len(df), {})


# ---------------------------------------------------------------- NOAA: El Niño

_ONI_TRIMESTRES = ["DJF", "JFM", "FMA", "MAM", "AMJ", "MJJ", "JJA", "JAS", "ASO", "SON", "OND", "NDJ"]


def _oni() -> dict:
    """Índice oceânico do El Niño (ONI): anomalia de temperatura do Pacífico equatorial em médias de 3 meses."""
    r = HTTP.get(config.NOAA_ONI, timeout=40)
    r.raise_for_status()
    linhas = []
    for linha in r.text.splitlines()[1:]:
        campos = linha.split()
        if len(campos) == 4 and campos[0] in _ONI_TRIMESTRES:
            mes = _ONI_TRIMESTRES.index(campos[0]) + 1  # mês central do trimestre
            linhas.append((pd.Timestamp(int(campos[1]), mes, 1), campos[0], float(campos[2]), float(campos[3])))
    if not linhas:
        raise RuntimeError("tabela do ONI veio em formato inesperado")
    df = pd.DataFrame(linhas, columns=["mes", "trimestre", "temperatura", "anomalia"]).sort_values("mes")
    _gravar(df.reset_index(drop=True), "oni")
    return _resumo(df["mes"].max(), len(df), {})


# ---------------------------------------------------------------- NOAA: previsão de chuva (GEFS)

GEFS = "https://noaa-gefs-pds.s3.amazonaws.com/gefs.{dia:%Y%m%d}/00/atmos/pgrb2ap5/geavg.t00z.pgrb2a.0p50.f{hora:03d}"
_HORAS_GEFS = list(range(6, 385, 6))  # chuva acumulada de 6 em 6 horas, até 16 dias


def _gefs_chuva(dia, hora: int) -> bytes:
    """Baixa só o campo de chuva (média do conjunto) de um arquivo de previsão, pelo índice de posições."""
    url = GEFS.format(dia=dia, hora=hora)
    indice = HTTP.get(url + ".idx", timeout=40)
    indice.raise_for_status()
    linhas = indice.text.splitlines()
    for i, linha in enumerate(linhas):
        campos = linha.split(":")
        if len(campos) > 3 and campos[3] == "APCP":
            fim = int(linhas[i + 1].split(":")[1]) - 1 if i + 1 < len(linhas) else ""
            campo = HTTP.get(url, headers={"Range": f"bytes={campos[1]}-{fim}"}, timeout=120)
            campo.raise_for_status()
            return campo.content
    raise RuntimeError(f"arquivo f{hora:03d} sem campo de chuva")


def _media_bacias(mensagem: bytes) -> dict:
    """Chuva média (mm) em cada retângulo de config.CHUVA_BACIAS, ponderada pela área das células."""
    import eccodes  # só esta fonte depende da biblioteca

    gid = eccodes.codes_new_from_message(mensagem)
    try:
        ni, nj = eccodes.codes_get(gid, "Ni"), eccodes.codes_get(gid, "Nj")
        lats = np.linspace(
            eccodes.codes_get(gid, "latitudeOfFirstGridPointInDegrees"),
            eccodes.codes_get(gid, "latitudeOfLastGridPointInDegrees"),
            nj,
        )
        lons = np.linspace(
            eccodes.codes_get(gid, "longitudeOfFirstGridPointInDegrees"),
            eccodes.codes_get(gid, "longitudeOfLastGridPointInDegrees"),
            ni,
        )
        valores = eccodes.codes_get_values(gid).reshape(nj, ni)
    finally:
        eccodes.codes_release(gid)
    medias = {}
    for sub, (_, (sul, norte, oeste, leste)) in config.CHUVA_BACIAS.items():
        la, lo = (lats >= sul) & (lats <= norte), (lons >= oeste % 360) & (lons <= leste % 360)
        pesos = np.cos(np.radians(lats[la]))[:, None] * np.ones(lo.sum())
        medias[sub] = float((valores[np.ix_(la, lo)] * pesos).sum() / pesos.sum())
    return medias


def _chuva() -> dict:
    """Previsão de chuva por bacia para 16 dias: média do conjunto GEFS da NOAA, rodada das 00h UTC."""
    local = _ler("chuva")
    hoje = datetime.now(ZoneInfo("UTC")).date()
    for atras in range(3):
        dia = hoje - timedelta(days=atras)
        if local is not None and (local["rodada"] == pd.Timestamp(dia)).any():
            return _resumo(local["rodada"].max(), len(local), {})  # a rodada mais recente já está gravada
        if HTTP.head(GEFS.format(dia=dia, hora=_HORAS_GEFS[-1]) + ".idx", timeout=30).status_code == 200:
            break
    else:
        raise RuntimeError("nenhuma rodada do GEFS disponível nos últimos 3 dias")

    def baixar(hora: int):
        for tentativa in (1, 2):
            try:
                return hora, _gefs_chuva(dia, hora)
            except Exception as erro:
                if tentativa == 2:
                    return hora, erro

    with ThreadPoolExecutor(8) as executor:
        campos = dict(executor.map(baixar, _HORAS_GEFS))
    falhas = [hora for hora, c in campos.items() if isinstance(c, Exception)]
    if falhas:  # rodada incompleta subestimaria a chuva dos dias afetados
        raise RuntimeError(f"rodada de {dia:%d/%m} incompleta: {len(falhas)} de {len(campos)} arquivos sem leitura")
    linhas = []
    for hora, mensagem in campos.items():
        dia_previsto = pd.Timestamp(dia) + pd.Timedelta(days=(hora - 1) // 24)
        linhas += [(pd.Timestamp(dia), sub, dia_previsto, mm) for sub, mm in _media_bacias(mensagem).items()]
    nova = pd.DataFrame(linhas, columns=["rodada", "sub", "dia", "mm"]).groupby(["rodada", "sub", "dia"], as_index=False).sum()
    total = nova if local is None else pd.concat([local, nova], ignore_index=True)
    recentes = sorted(total["rodada"].unique())[-20:]
    total = total[total["rodada"].isin(recentes)].sort_values(["rodada", "sub", "dia"]).reset_index(drop=True)
    _gravar(total, "chuva")
    return _resumo(total["rodada"].max(), len(total), {})


# ---------------------------------------------------------------- CCEE: mercado, garantias e agentes

# arquivo gravado: (conjunto da CCEE, colunas de origem e nome que recebem)
_MERCADO = {
    "contratos_tipo": ("contrato_montante_mensal_tipo", {"TIPO_CONTRATO": "tipo", "MONTANTE_MODULADO_CONTRATO": "mwmed"}),
    "contratos_classe": (
        "contrato_montante_classe",
        {"TIPO_CONTRATO": "tipo", "CLASSE_VENDEDORA": "vendedora", "CLASSE_COMPRADORA": "compradora",
         "QUANTIDADE_CONTRATO_RELACAO_CLASSE": "contratos", "MONTANTE_MODULADO_CONTRATO": "mwmed"},
    ),
    "contratos_prazo": (
        "contrato_montante_periodo",
        {"RANGE_DURACAO_CONTRATO": "prazo", "MONTANTE_CCEAL_COMPRA": "mwmed", "MONTANTE_CCEAL_COMPRA_CL_CE": "mwmed_consumidores"},
    ),
    "liquidacao": ("sumario_mensal_liquidacao", {"VALOR_TOTAL_LIQ_PRE": "a_liquidar", "VALOR_TOTAL_LIQ_POS": "liquidado", "VALOR_INAD": "nao_pago"}),
    "garantias": (
        "nao_aporte_garantia_financeira",
        {"REPRESENTANTE": "representante", "SIGLA_AGENTE": "sigla", "RAZAO_SOCIAL": "razao", "CLASSE": "classe",
         "GARANTIA_CALCULADA": "calculada", "GARANTIA_NAO_APORTADA": "nao_aportada"},
    ),
    "exposicao": (
        "exposicao_financeira_mensal",
        {"EXCEDENTE_FINANCEIRO": "excedente", "TOTAL_EXPOSICAO_NEGATIVA": "exposicao_negativa",
         "COBERTURA_EXPOSICAO_NEGATIVA": "cobertura", "RESERVA_ALIVIO_ESS": "alivio_ess"},
    ),
    "mcp_submercado": (
        "sumario_mensal_compra_venda_submercado",
        {"SUBMERCADO": "sub", "BE_POSITIVO": "sobra_mwh", "BE_NEGATIVO": "falta_mwh", "RESULTADO_MCP_VENDA": "venda", "RESULTADO_MCP_COMPRA": "compra"},
    ),
    "ess_tipo": (
        "encargo_ess_ancilar",
        {"ENCARGO_CONST_ON": "restricao_on", "ENCARGO_CONST_OFF": "restricao_off", "ENCARGO_REST_OP_UNIT_COMT": "unit_commitment",
         "RECEBIMENTO_ENCARGO_DH": "deslocamento_hidraulico", "ENCARGO_SEG_ENER": "seguranca_energetica", "ENCARGO_CS": "compensacao_sincrona",
         "OUTROS_SERVICOS_ANCILARES": "ancilares", "ENCARGO_IMPORTACAO": "importacao", "RECEBIMENTO_ENCARGO_RESERVA_OP": "reserva_operativa",
         "RESSARCIMENTO_SERVICOS_ANCILARES": "ress_ancilares", "RESSARCIMENTO_CUSTO_OP_MNT_EQUIP": "ress_equip",
         "RESSARCIMENTO_CUSTO_OP_MNT_EQUIP_CAG": "ress_cag", "RESSARCIMENTO_CUSTO_IMPL_OP_MNT_SEP": "ress_sep",
         "RESSARCIMENTO_CUSTO_EMERGENCIAL": "ress_emergencial", "RESSARCIMENTO_DIST_IMPL_OP_MNT": "ress_dist"},
    ),
    "coner": (
        "reserva_saldo_coner",
        {"SALDO_ANTERIOR": "saldo_anterior", "LIQUIDACAO_MCP": "liquidacao_mcp", "PAGAMENTO_AO_GERADOR": "pagamento_gerador",
         "OUTROS": "outros", "SALDO_CONER": "saldo"},
    ),
    "encargo_reserva": (
        "reserva_encargo",
        {"ENCARGO_ENERGIA_RESERVA": "encargo", "TOTAL_PAGAMENTO_LIQ_ER": "pagamento", "SALDO_EFETIVO_CONER": "saldo_efetivo"},
    ),
    "penalidades": (
        "penalidade_classe_mensal",
        {"CLASSE_AGENTE": "classe", "TOTAL_PENALIDADE_INSUF_ENER": "insuficiencia", "MONTANTE_FINANCEIRO_PENALIDADE_MED": "medicao",
         "MONTANTE_FINANCEIRO_N_APORTE_GFIN": "nao_aporte", "MONTANTE_FINANCEIRO_MULTA_INAD_MCP": "multa_inadimplencia"},
    ),
}
_TEXTOS = {"tipo", "vendedora", "compradora", "prazo", "representante", "sigla", "razao", "classe", "sub"}


def _ccee_mercado() -> dict:
    """Conjuntos mensais pequenos da CCEE: contratos, liquidação, garantias, submercados, encargos e penalidades."""
    falhas, ultimos, linhas = {}, [], 0
    for arquivo, (conjunto, colunas) in _MERCADO.items():
        try:
            bruto, erros = _ccee_csv(conjunto, desde=agora().year - 3)
        except Exception as erro:
            falhas[conjunto] = str(erro)[:120]
            continue
        falhas.update(erros)
        df = pd.DataFrame({"mes": _mes_ref(bruto["MES_REFERENCIA"])})
        for origem, nome in colunas.items():
            df[nome] = _texto(bruto[origem]) if nome in _TEXTOS else pd.to_numeric(bruto[origem], errors="coerce")
        if "sub" in df:
            df["sub"] = df["sub"].str.upper().map(CCEE_SUBS)
        df = df.dropna(subset=["mes"]).drop_duplicates().sort_values("mes").reset_index(drop=True)
        _gravar(df, arquivo)
        linhas += len(df)
        ultimos.append(df["mes"].max())
    if not ultimos:
        raise RuntimeError(next(iter(falhas.values()), "sem leitura"))
    return _resumo(min(ultimos), linhas, falhas)  # o mês do conjunto mais atrasado


def _ccee_pacote(conjunto: str) -> dict:
    r = HTTP.get(CCEE_API, params={"id": conjunto}, timeout=40)
    if r.status_code != 200 or "json" not in r.headers.get("content-type", ""):
        raise RuntimeError(f"HTTP {r.status_code}: API da CCEE recusou o acesso a {conjunto}")
    return r.json()["result"]


def _ccee_partes(conjunto: str, desde: int, colunas: list[str]):
    """Um arquivo de cada vez, só com as colunas pedidas: os conjuntos por agente passam de 50 MB por ano."""
    for recurso in sorted(_ccee_pacote(conjunto)["resources"], key=lambda x: x["name"]):
        anos = [int(a) for a in re.findall(r"(?<!\d)20\d{2}(?!\d)", recurso["name"])]
        if anos and max(anos) < desde:
            continue
        csv = HTTP.get(recurso["url"], timeout=600)
        csv.raise_for_status()
        try:
            texto = csv.content.decode("utf-8-sig")
        except UnicodeDecodeError:
            texto = csv.content.decode("latin-1")
        yield pd.read_csv(io.StringIO(texto), sep=";", usecols=colunas, dtype=str)


def _cnpj(serie: pd.Series) -> pd.Series:
    return serie.fillna("").astype(str).str.replace(r"\D", "", regex=True).str.zfill(14)


def _ccee_agentes() -> dict:
    """Consumo por carga, contratos e resultado no mercado de curto prazo por agente (CCEE).

    Fica o detalhe das cargas do submercado em foco e, do país todo, as do ramo de
    config.RAMO_ATIVIDADE. Do restante ficam os totais por estado e ramo e o volume
    contratado por comercializadora.
    """
    conjuntos = ["parcela_carga_consumo", "contrato_montante_compra_venda_perfil_agente",
                 "contabilizacao_montante_perfil_agente", "lista_agente_associado"]
    destino = config.DADOS / "posicao.parquet"
    if destino.exists():  # são 400 MB: só baixa de novo quando a CCEE republica algum conjunto
        gravado = pd.Timestamp(destino.stat().st_mtime, unit="s", tz="UTC")
        if all(pd.Timestamp(_ccee_pacote(c)["metadata_modified"], tz="UTC") < gravado for c in conjuntos):
            local = _ler("cargas")
            return _resumo(local["mes"].max(), len(local), {})
    desde = agora().year - 1

    cargas, totais = [], []
    for p in _ccee_partes(
        "parcela_carga_consumo", desde,
        ["MES_REFERENCIA", "COD_PERF_AGENTE", "SIGLA_PERFIL_AGENTE", "NOME_EMPRESARIAL", "COD_PARCELA_CARGA", "SIGLA_PARCELA_CARGA",
         "CIDADE", "ESTADO_UF", "RAMO_ATIVIDADE", "SUBMERCADO", "SIGLA_PERFIL_AGENTE_CONECTADO", "CAPACIDADE_CARGA", "CONSUMO_ACL"],
    ):
        mes = _mes_ref(p["MES_REFERENCIA"])
        p = pd.DataFrame(
            {
                "mes": mes,
                "perfil": pd.to_numeric(p["COD_PERF_AGENTE"], errors="coerce"),
                "sigla": _texto(p["SIGLA_PERFIL_AGENTE"]),
                "empresa": _texto(p["NOME_EMPRESARIAL"]),
                "cod_carga": _texto(p["COD_PARCELA_CARGA"]),
                "carga": _texto(p["SIGLA_PARCELA_CARGA"]),
                "cidade": _texto(p["CIDADE"]),
                "uf": _texto(p["ESTADO_UF"]),
                "ramo": _texto(p["RAMO_ATIVIDADE"]),
                "sub": _texto(p["SUBMERCADO"]).str.upper().map(CCEE_SUBS),
                "conectado": _texto(p["SIGLA_PERFIL_AGENTE_CONECTADO"]),
                "capacidade": pd.to_numeric(p["CAPACIDADE_CARGA"], errors="coerce"),
                # o arquivo traz MWh no mês; o painel trabalha em MW médios
                "mwmed": pd.to_numeric(p["CONSUMO_ACL"], errors="coerce") / (mes.dt.days_in_month * 24),
            }
        ).dropna(subset=["mes", "perfil"])
        totais.append(p.groupby(["mes", "uf", "sub", "ramo"], as_index=False).agg(mwmed=("mwmed", "sum"), cargas=("cod_carga", "nunique")))
        cargas.append(p[(p["sub"] == config.FOCO) | (p["ramo"] == config.RAMO_ATIVIDADE)])
    cargas = pd.concat(cargas, ignore_index=True).astype({"perfil": "int64"})
    totais = pd.concat(totais, ignore_index=True)
    perfis = set(cargas["perfil"])

    contratos, comerciais = [], []
    for p in _ccee_partes(
        "contrato_montante_compra_venda_perfil_agente", desde,
        ["MES_REFERENCIA", "NOME_EMPRESARIAL", "CODIGO_PERFIL_AGENTE", "CNPJ", "CONTRATACAO_VENDA", "CONTRATACAO_COMPRA"],
    ):
        p = pd.DataFrame(
            {
                "mes": _mes_ref(p["MES_REFERENCIA"]),
                "perfil": pd.to_numeric(p["CODIGO_PERFIL_AGENTE"], errors="coerce"),
                "razao": _texto(p["NOME_EMPRESARIAL"]),
                "cnpj": _cnpj(p["CNPJ"]),
                "venda": pd.to_numeric(p["CONTRATACAO_VENDA"], errors="coerce").fillna(0),
                "compra": pd.to_numeric(p["CONTRATACAO_COMPRA"], errors="coerce").fillna(0),
            }
        ).dropna(subset=["mes", "perfil"])
        contratos.append(p[p["perfil"].isin(perfis)][["mes", "perfil", "venda", "compra"]])
        comerciais.append(p.groupby(["mes", "cnpj"], as_index=False).agg(razao=("razao", "first"), venda=("venda", "sum"), compra=("compra", "sum")))
    contratos = pd.concat(contratos, ignore_index=True).groupby(["mes", "perfil"], as_index=False).sum()

    resultados = []
    for p in _ccee_partes(
        "contabilizacao_montante_perfil_agente", desde,
        ["MES_REFERENCIA", "COD_PERF_AGENTE", "VALOR_TM_MCP", "VALOR_ENCARGO", "RESULTADO_FINAL"],
    ):
        p = pd.DataFrame(
            {
                "mes": _mes_ref(p["MES_REFERENCIA"]),
                "perfil": pd.to_numeric(p["COD_PERF_AGENTE"], errors="coerce"),
                "mcp": pd.to_numeric(p["VALOR_TM_MCP"], errors="coerce"),
                "encargos": pd.to_numeric(p["VALOR_ENCARGO"], errors="coerce"),
                "resultado": pd.to_numeric(p["RESULTADO_FINAL"], errors="coerce"),
            }
        ).dropna(subset=["mes", "perfil"])
        resultados.append(p[p["perfil"].isin(perfis)])
    resultados = pd.concat(resultados, ignore_index=True).groupby(["mes", "perfil"], as_index=False).sum(min_count=1)
    posicao = contratos.merge(resultados, on=["mes", "perfil"], how="outer").astype({"perfil": "int64"})

    cadastro = pd.concat(
        list(_ccee_partes("lista_agente_associado", desde, ["CNPJ", "MES_REFERENCIA", "SIGLA_AGENTE", "CLASSE_AGENTE"])), ignore_index=True
    )
    cadastro = cadastro[cadastro["MES_REFERENCIA"] == cadastro["MES_REFERENCIA"].max()]
    cadastro = pd.DataFrame({"cnpj": _cnpj(cadastro["CNPJ"]), "sigla": _texto(cadastro["SIGLA_AGENTE"]), "classe": _texto(cadastro["CLASSE_AGENTE"])})
    cadastro = cadastro[cadastro["classe"] == "Comercializador"].drop_duplicates("cnpj")
    comerciais = pd.concat(comerciais, ignore_index=True).merge(cadastro[["cnpj", "sigla"]], on="cnpj")

    _gravar(cargas.sort_values(["mes", "perfil"]).reset_index(drop=True), "cargas")
    _gravar(totais.sort_values("mes").reset_index(drop=True), "consumo_uf")
    _gravar(comerciais.drop(columns="cnpj").sort_values(["mes", "venda"]).reset_index(drop=True), "comercializadoras")
    _gravar(posicao.sort_values(["mes", "perfil"]).reset_index(drop=True), "posicao")  # por último: marca a leitura completa
    resumo = _resumo(cargas["mes"].max(), len(cargas), {})
    resumo["mensagem"] += f"; posição de {len(perfis)} perfis; {comerciais['sigla'].nunique()} comercializadoras"
    return resumo


# ---------------------------------------------------------------- orquestração

# A CCEE responde HTTP 403 aos servidores do GitHub. Lá (PAINEL_SEM_CCEE=1) estas fontes não são
# coletadas: os arquivos chegam prontos de uma máquina com acesso, enviados por publicar.sh.
FONTES_CCEE = {"pld", "encargos", "mve", "contraparte", "mre", "consumo_ramo", "pld_sombra", "ccee_mercado", "ccee_agentes"}
ARQUIVOS_CCEE = ["pld", "encargos", "mve", "alavancagem", "desligamentos", "descumprimentos", "mre", "consumo_ramo", "pld_sombra",
                 "comercializadoras", *_MERCADO]
STATUS_CCEE = config.DADOS / "status_ccee.json"
# Com o site completo (config.SITE_COMPLETO) vão junto a posição dos agentes e os índices da Dcide.
FONTES_COMPLETO = {"dcide"}
ARQUIVOS_COMPLETO = ["cargas", "consumo_uf", "posicao", "dcide", "modulacao"]


def _fontes_enviadas() -> set:
    return FONTES_CCEE | (FONTES_COMPLETO if config.SITE_COMPLETO else set())


def empacotar_ccee(destino: str) -> None:
    """Grava em `destino` (.tar.gz) os dados desta máquina que o GitHub não coleta, para o site.

    Sem o site completo, as linhas da empresa indicada em PAINEL_EMPRESA_CCEE não entram.
    """
    import tarfile
    import tempfile
    from pathlib import Path

    estado = {nome: info for nome, info in ler_status().items() if nome in _fontes_enviadas()}
    arquivos = ARQUIVOS_CCEE + (ARQUIVOS_COMPLETO if config.SITE_COMPLETO else [])
    with tempfile.TemporaryDirectory() as pasta, tarfile.open(destino, "w:gz") as pacote:
        resumo = Path(pasta) / STATUS_CCEE.name
        resumo.write_text(json.dumps(estado, ensure_ascii=False, indent=1), encoding="utf-8")
        pacote.add(resumo, arcname=resumo.name)
        for nome in arquivos:
            dados = pd.read_parquet(config.DADOS / f"{nome}.parquet")
            if config.EMPRESA_CCEE and not config.SITE_COMPLETO:
                texto = dados.select_dtypes(include=["object", "string"])
                da_empresa = pd.Series(False, index=dados.index)
                for coluna in texto:
                    da_empresa |= texto[coluna].astype(str).str.strip().str.upper() == config.EMPRESA_CCEE
                dados = dados[~da_empresa]
            arquivo = Path(pasta) / f"{nome}.parquet"
            dados.to_parquet(arquivo, index=False)
            pacote.add(arquivo, arcname=arquivo.name)


FONTES = {
    **{nome: (lambda n=nome: _ons_anual(n)) for nome in ANUAIS},
    "cortes": _cortes,
    "ipca": _ipca,
    "tusd": _tusd,
    "noticias": _noticias,
    "pld": _pld,
    "encargos": _encargos,
    "mve": _mve,
    "dessem": _dessem,
    "newave": _newave,
    "contraparte": _contraparte,
    "mre": _mre,
    "consumo_ramo": _consumo_ramo,
    "pld_sombra": _pld_sombra,
    "termicas": _termicas,
    "vertimento": _vertimento,
    "capacidade": _capacidade,
    "oni": _oni,
    "chuva": _chuva,
    "ccee_mercado": _ccee_mercado,
    "ccee_agentes": _ccee_agentes,
    "dcide": _dcide,
}
ROTULOS = {
    "cmo": "ONS: CMO semi-horário",
    "cmo_semanal": "ONS: CMO semanal",
    "ear": "ONS: energia armazenada",
    "ena": "ONS: energia natural afluente",
    "carga": "ONS: carga",
    "balanco": "ONS: balanço por subsistema",
    "intercambio": "ONS: intercâmbio entre subsistemas",
    "cortes": "ONS: cortes eólicos e solares",
    "ipca": "Banco Central: IPCA",
    "tusd": "ANEEL: tarifas de uso",
    "noticias": "Notícias",
    "pld": "CCEE: PLD horário oficial",
    "encargos": "CCEE: encargos e perdas",
    "mve": "CCEE: venda de excedentes (MVE)",
    "dessem": "ONS: programação do dia seguinte",
    "newave": "ONS: projeção do NEWAVE",
    "contraparte": "CCEE: alavancagem e desligamentos",
    "mre": "CCEE: risco hidrológico (MRE)",
    "consumo_ramo": "CCEE: consumo por ramo de atividade",
    "pld_sombra": "CCEE: PLD sombra",
    "termicas": "ONS: custo e despacho das térmicas",
    "vertimento": "ONS: energia vertida turbinável",
    "capacidade": "ONS: capacidade instalada",
    "oni": "NOAA: índice do El Niño",
    "chuva": "NOAA: previsão de chuva (GEFS)",
    "ccee_mercado": "CCEE: contratos, liquidação e encargos",
    "ccee_agentes": "CCEE: cargas, agentes e comercializadoras",
    "dcide": "Dcide: índices públicos da curva forward (uso interno)",
}


def ler_status() -> dict:
    try:
        return json.loads(STATUS.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def desatualizado(horas: float) -> bool:
    """True quando alguma fonte nunca foi coletada ou a última coleta passou do intervalo."""
    status = ler_status()
    if set(FONTES) - set(status):
        return True
    limite = agora() - timedelta(hours=horas)
    return (
        min(datetime.fromisoformat(s["coletado_em"]) for s in status.values()) < limite
    )


def coletar(fontes: list[str] | None = None, log=print) -> dict:
    config.DADOS.mkdir(parents=True, exist_ok=True)
    if TRAVA.exists() and time.time() - TRAVA.stat().st_mtime < 1800:
        log("coleta já em andamento; nada a fazer")
        return ler_status()
    TRAVA.write_text(str(os.getpid()))
    try:
        duckdb.connect().execute("INSTALL httpfs")
        status = {nome: info for nome, info in ler_status().items() if nome in FONTES}
        if config.SEM_CCEE and STATUS_CCEE.exists():
            status.update(json.loads(STATUS_CCEE.read_text(encoding="utf-8")))
        for nome in fontes or list(FONTES):
            if config.SEM_CCEE and nome in _fontes_enviadas():
                continue
            inicio = time.time()
            try:
                resultado = {"estado": "ok", **FONTES[nome]()}
            except Exception as erro:
                anterior = status.get(nome, {})
                resultado = {
                    "estado": "erro",
                    "mensagem": str(erro).splitlines()[0][:200],
                    "ultimo_dado": anterior.get("ultimo_dado"),
                }
            resultado["coletado_em"] = agora().isoformat(timespec="seconds")
            status[nome] = resultado
            STATUS.write_text(json.dumps(status, ensure_ascii=False, indent=1))
            log(
                f"{nome:12s} {resultado['estado']:10s} {time.time() - inicio:5.1f}s  "
                f"{resultado.get('ultimo_dado') or '-':19s}  {resultado['mensagem']}"
            )
        try:  # alertas e resumo diário usam os dados recém-coletados
            import alertas

            alertas.processar(log)
        except Exception as erro:
            log(f"{'alertas':12s} erro       {str(erro).splitlines()[0][:160]}")
        return status
    finally:
        TRAVA.unlink(missing_ok=True)


if __name__ == "__main__":
    coletar(sys.argv[1:] or None)
