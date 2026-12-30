"""Alertas e resumo diário do painel, com envio opcional por Teams e por e-mail.

Roda sozinho ao fim de cada coleta. Os destinos ficam em variáveis de ambiente ou no
arquivo .env desta pasta (modelo em .env.example), nunca no código:
  PAINEL_TEAMS_WEBHOOK    endereço do webhook de entrada do canal do Teams
  PAINEL_SMTP_HOST, PAINEL_SMTP_PORTA, PAINEL_SMTP_USUARIO, PAINEL_SMTP_SENHA
  PAINEL_EMAIL_DE, PAINEL_EMAIL_PARA (vários endereços separados por vírgula)
Sem destino configurado nada é enviado: alertas e resumo ficam só no painel.

Uso: python alertas.py          monta o resumo e envia o que for novo
     python alertas.py teste    envia uma mensagem de teste aos destinos configurados
"""

from __future__ import annotations

import json
import os
import smtplib
import sys
from email.message import EmailMessage
from urllib.parse import urlparse

import pandas as pd
import requests

import analise
import config
from analise import FOCO, REF, mes_ano, num, reais

ESTADO = config.DADOS / "alertas.json"
RESUMO = config.DADOS / "resumo.txt"


# ---------------------------------------------------------------- destinos e envio


def _carregar_env() -> None:
    """Lê pares CHAVE=valor do arquivo .env desta pasta, sem sobrepor o ambiente."""
    arquivo = config.RAIZ / ".env"
    if not arquivo.exists():
        return
    for linha in arquivo.read_text().splitlines():
        linha = linha.strip()
        if linha and not linha.startswith("#") and "=" in linha:
            chave, valor = linha.split("=", 1)
            os.environ.setdefault(chave.strip(), valor.strip().strip("\"'"))


def destinos() -> list[str]:
    _carregar_env()
    lista = []
    if os.environ.get("PAINEL_TEAMS_WEBHOOK"):
        lista.append("Teams")
    if os.environ.get("PAINEL_SMTP_HOST") and os.environ.get("PAINEL_EMAIL_PARA"):
        lista.append("e-mail")
    return lista


def _teams(titulo: str, linhas: list[str]) -> None:
    url = os.environ["PAINEL_TEAMS_WEBHOOK"]
    partes = urlparse(url)
    if partes.scheme != "https" and partes.hostname not in ("localhost", "127.0.0.1"):
        raise ValueError("PAINEL_TEAMS_WEBHOOK precisa ser um endereço https")
    cartao = {
        "type": "message",
        "attachments": [
            {
                "contentType": "application/vnd.microsoft.card.adaptive",
                "contentUrl": None,
                "content": {
                    "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
                    "type": "AdaptiveCard",
                    "version": "1.4",
                    "body": [
                        {
                            "type": "TextBlock",
                            "text": titulo,
                            "weight": "Bolder",
                            "size": "Medium",
                            "wrap": True,
                        },
                        *(
                            {"type": "TextBlock", "text": linha, "wrap": True}
                            for linha in linhas
                        ),
                    ],
                },
            }
        ],
    }
    requests.post(url, json=cartao, timeout=20).raise_for_status()


def _email(titulo: str, linhas: list[str]) -> None:
    usuario = os.environ.get("PAINEL_SMTP_USUARIO", "")
    mensagem = EmailMessage()
    mensagem["Subject"] = titulo
    mensagem["From"] = os.environ.get("PAINEL_EMAIL_DE") or usuario
    mensagem["To"] = os.environ["PAINEL_EMAIL_PARA"]
    mensagem.set_content("\n".join(linhas))
    porta = int(os.environ.get("PAINEL_SMTP_PORTA", "587"))
    with smtplib.SMTP(os.environ["PAINEL_SMTP_HOST"], porta, timeout=30) as smtp:
        smtp.starttls()
        if usuario:
            smtp.login(usuario, os.environ.get("PAINEL_SMTP_SENHA", ""))
        smtp.send_message(mensagem)


def enviar(titulo: str, linhas: list[str]) -> dict:
    """Envia a cada destino configurado. Devolve {destino: None se enviou, ou o erro}."""
    resultado = {}
    for destino, funcao in (("Teams", _teams), ("e-mail", _email)):
        if destino in destinos():
            try:
                funcao(titulo, linhas)
                resultado[destino] = None
            except Exception as erro:
                resultado[destino] = f"{type(erro).__name__}: {str(erro)[:160]}"
    return resultado


# ---------------------------------------------------------------- resumo diário


def montar_resumo(
    hoje: pd.Timestamp, horario, diario, oficial: bool, avisos: list, problemas: list
) -> list[str]:
    """Resumo do dia em texto simples: a primeira linha é o título."""
    completos = diario[diario["horas"] == 24]
    foco = completos[completos["sub"] == FOCO].set_index("dia")["preco"]
    ultimo = foco.index.max()
    mes_ini = hoje.replace(day=1)
    no_mes = horario[(horario["dia"] >= mes_ini) & (horario["dia"] <= ultimo)]
    m_foco = no_mes.loc[no_mes["sub"] == FOCO, "preco"].mean()
    m_ref = no_mes.loc[no_mes["sub"] == REF, "preco"].mean()
    piso = no_mes.loc[no_mes["sub"] == FOCO, "no_piso"].mean()
    rotulo = mes_ano(mes_ini)
    amanha = hoje + pd.Timedelta(days=1)

    linhas = [f"Mercado livre de energia · {config.SUBS[FOCO]} · {hoje:%d/%m/%Y}"]
    origem = (
        "PLD" if oficial else "Preço (CMO do ONS com piso e teto; PLD oficial não lido)"
    )
    do_dia = (
        f"hoje {reais(foco.get(hoje))}"
        if hoje in foco.index
        else f"em {ultimo:%d/%m} {reais(foco[ultimo])}"
    )
    de_amanha = (
        f"amanhã ({amanha:%d/%m}) {reais(foco[amanha])}"
        if amanha in foco.index
        else "amanhã ainda não publicado"
    )
    linhas.append(f"{origem} médio do {FOCO}, R$/MWh: {do_dia}; {de_amanha}.")
    linhas.append(
        f"{rotulo} até {ultimo:%d/%m}: {FOCO} {reais(m_foco)}, {REF} {reais(m_ref)}, "
        f"spread {reais(m_foco - m_ref)}; {num(100 * piso, 0)}% das horas do {FOCO} no piso."
    )
    f = analise.fechamento_mes(horario, diario, FOCO, mes_ini)
    if f["faltam"] > 0:
        linhas.append(
            f"Fechamento projetado de {rotulo} no {FOCO}: {reais(f['projecao'])} "
            f"(faixa de {reais(f['baixo'])} a {reais(f['alto'])}; faltam {f['faltam']} horas)."
        )
    else:
        linhas.append(f"{rotulo} fechou em {reais(f['conhecido'])} no {FOCO}.")

    ear, ena, cortes = analise.ler("ear"), analise.ler("ena"), analise.ler("cortes")
    if ear is not None and ena is not None:
        nivel = ear.sort_values("data").groupby("sub").tail(1).set_index("sub")
        afluencia = (
            ena[ena["sub"] == FOCO].sort_values("data")["ena_pct_mlt"].tail(7).mean()
        )
        linhas.append(
            f"Reservatórios em {nivel.loc[FOCO, 'data']:%d/%m}: {FOCO} {num(nivel.loc[FOCO, 'ear_pct'], 1)}%, "
            f"{REF} {num(nivel.loc[REF, 'ear_pct'], 1)}%. Afluência do {FOCO} em 7 dias: "
            f"{num(afluencia, 0)}% da média histórica."
        )
    if cortes is not None:
        k = cortes[(cortes["sub"] == FOCO) & (cortes["data"] >= mes_ini)]
        cortado = (
            k[[f"corte_{r}_mwh" for r in ("ene", "cnf", "rel", "outros")]].sum().sum()
        )
        potencial = cortado + k["geracao_mwh"].sum()
        if potencial:
            linhas.append(
                f"Cortes eólicos e solares no {FOCO} em {rotulo}: {num(cortado / 1000, 0)} GWh "
                f"({num(100 * cortado / potencial, 1)}% do potencial)."
            )
    linhas.append(
        "Alertas: "
        + (
            " ".join(texto for _, texto in avisos)
            if avisos
            else "nenhum alerta de mercado ativo."
        )
    )
    if problemas:
        linhas.append(
            "Fontes com problema: "
            + "; ".join(f"{rotulo_f} ({msg})" for _, rotulo_f, msg in problemas)
            + "."
        )
    return linhas


# ---------------------------------------------------------------- ciclo


def ler_estado() -> dict:
    try:
        return json.loads(ESTADO.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def processar(log=print) -> dict:
    """Atualiza o resumo, envia alertas novos e, uma vez por dia, o resumo."""
    import coleta

    agora = coleta.agora()
    hoje = pd.Timestamp(agora.date())
    horario, diario, oficial = analise.precos()
    avisos = analise.alertas_mercado(horario, diario, analise.ler("ear"), hoje)
    problemas = analise.fontes_com_problema(coleta.ler_status(), coleta.ROTULOS, hoje)
    linhas = montar_resumo(hoje, horario, diario, oficial, avisos, problemas)
    RESUMO.write_text("\n".join(linhas))

    ativos = dict(avisos) | {
        f"fonte:{nome}": f"{rotulo}: {msg}" for nome, rotulo, msg in problemas
    }
    estado = ler_estado()
    notificados = {
        k: v for k, v in estado.get("notificados", {}).items() if k in ativos
    }
    novos = {k: v for k, v in ativos.items() if k not in notificados}
    onde, erros, feito = destinos(), {}, []
    carimbo = agora.isoformat(timespec="seconds")

    if onde and novos:
        resultado = enviar(
            f"Alerta de mercado · {config.SUBS[FOCO]}", list(novos.values())
        )
        erros.update({d: e for d, e in resultado.items() if e})
        if any(e is None for e in resultado.values()):
            notificados.update(novos)
            estado["ultimo_alerta"] = carimbo
            feito.append(f"{len(novos)} alerta(s) enviado(s)")
    if (
        onde
        and estado.get("resumo_de") != f"{hoje:%Y-%m-%d}"
        and agora.hour >= config.RESUMO_HORA
    ):
        resultado = enviar(linhas[0], linhas[1:])
        erros.update({d: e for d, e in resultado.items() if e})
        if any(e is None for e in resultado.values()):
            estado["resumo_de"] = f"{hoje:%Y-%m-%d}"
            estado["ultimo_resumo"] = carimbo
            feito.append("resumo do dia enviado")

    estado.update(
        notificados=notificados, destinos=onde, erros=erros, verificado_em=carimbo
    )
    ESTADO.write_text(json.dumps(estado, ensure_ascii=False, indent=1))
    if feito:
        situacao = "; ".join(feito)
    elif not onde:
        situacao = "sem destino configurado; resumo só no painel"
    else:
        situacao = "envio falhou, nova tentativa na próxima coleta" if erros else "nada novo a enviar"
    if erros:
        situacao += "; falha em " + ", ".join(f"{d} ({e})" for d, e in erros.items())
    log(
        f"{'alertas':12s} {'erro' if erros else 'ok':10s} {len(ativos)} ativo(s); {situacao}"
    )
    return estado


if __name__ == "__main__":
    if sys.argv[1:] == ["teste"]:
        if not destinos():
            print(
                "Nenhum destino configurado: preencha o arquivo .env (modelo em .env.example)."
            )
        for destino, erro in enviar(
            "Teste do painel de energia", ["Mensagem de teste dos alertas automáticos."]
        ).items():
            print(f"{destino}: {erro or 'enviado'}")
    else:
        processar()
