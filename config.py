"""Parâmetros do painel de mercado livre de energia (fase 1: fontes públicas)."""

import os
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
DADOS = RAIZ / "dados"


def _carregar_env() -> None:
    """Lê pares CHAVE=valor do arquivo .env desta pasta, sem sobrepor o ambiente."""
    arquivo = RAIZ / ".env"
    if not arquivo.exists():
        return
    for linha in arquivo.read_text(encoding="utf-8").splitlines():
        linha = linha.strip()
        if linha and not linha.startswith("#") and "=" in linha:
            chave, valor = linha.split("=", 1)
            os.environ.setdefault(chave.strip(), valor.strip().strip("\"'"))


_carregar_env()
FUSO = "America/Bahia"

# Submercado de interesse e referência de comparação
FOCO = "NE"
REFERENCIA = "SE"
SUBS = {"NE": "Nordeste", "SE": "Sudeste/Centro-Oeste", "S": "Sul", "N": "Norte"}
CORES = {"NE": "#C2410C", "SE": "#1D4ED8", "S": "#64748B", "N": "#15803D"}
CORES_FONTE = {
    "hidraulica": "#2563EB",
    "termica": "#78716C",
    "eolica": "#0D9488",
    "solar": "#F59E0B",
}
CORES_CORTE = {
    "ENE": "#B45309",
    "CNF": "#7C3AED",
    "REL": "#0891B2",
    "outros": "#94A3B8",
}
NOMES_CORTE = {
    "ENE": "Razão energética",
    "CNF": "Confiabilidade",
    "REL": "Razão elétrica",
    "outros": "Outras",
}

# ONS dados abertos (bucket público)
ONS = "https://ons-aws-prod-opendata.s3.amazonaws.com/dataset/"

# Limites do PLD por ano (R$/MWh): piso, teto estrutural, teto horário.
# Pisos de todos os anos e tetos de 2023, 2025, 2026 e 2027 conferidos (fonte ou
# série oficial do PLD). Tetos de 2021 e 2022 e teto estrutural de 2024 foram
# reconstruídos pelo reajuste de IPCA e seguem sem conferência em fonte oficial.
LIMITES_PLD = {
    2021: (49.77, 583.88, 1197.87),
    2022: (55.70, 646.58, 1326.50),
    2023: (69.04, 684.73, 1404.77),
    2024: (61.07, 716.80, 1470.57),
    2025: (58.60, 751.73, 1542.23),
    2026: (57.31, 785.27, 1611.04),
    2027: (46.32, 823.09, 1688.63),
}

# Distribuidora cujas tarifas de uso (TUSD) aparecem no painel
DISTRIBUIDORA = "COELBA"
ANEEL_TARIFAS = "https://dadosabertos.aneel.gov.br/api/3/action/package_show?id=tarifas-distribuidoras-energia-eletrica"

# Boletim semanal da Dcide: o PDF traz aviso de que é exclusivo para clientes e
# que reprodução ou divulgação dependem de aprovação prévia da Dcide.
# Ligar somente depois de a empresa ter essa autorização ou assinatura.
# Retângulos aproximados sobre as bacias que mais pesam em cada subsistema: (sul, norte, oeste, leste), em graus.
CHUVA_BACIAS = {
    "NE": ("São Francisco, acima de Sobradinho", (-20.5, -9.5, -47.0, -41.0)),
    "SE": ("Paraná: Grande, Paranaíba, Tietê e Paranapanema", (-24.5, -15.5, -53.5, -43.5)),
    "S": ("Iguaçu e Uruguai", (-29.5, -25.0, -54.5, -49.0)),
    "N": ("Tocantins e Xingu", (-14.0, -3.0, -54.0, -46.0)),
}
NOAA_ONI = "https://www.cpc.ncep.noaa.gov/data/indices/oni.ascii.txt"
# Ramo de atividade destacado na comparação de consumo (nomes da CCEE). Premissa a confirmar.
# Versão estática para a web (site.py): sem coleta em segundo plano e sem a posição da empresa, até liberar aqui.
ESTATICO = os.environ.get("PAINEL_ESTATICO") == "1"
# Coleta em servidor que a CCEE recusa (GitHub): as fontes da CCEE chegam prontas de outra máquina.
SEM_CCEE = os.environ.get("PAINEL_SEM_CCEE") == "1"
# Versão para a web: a posição da empresa na CCEE e os índices da Dcide só entram com PAINEL_SITE_COMPLETO=1.
SITE_COMPLETO = os.environ.get("PAINEL_SITE_COMPLETO") == "1"
RESERVADO = ESTATICO and not SITE_COMPLETO
# Nome empresarial no cadastro de cargas da CCEE, para a aba CCEE mostrar a posição da empresa.
# Fica no arquivo .env (PAINEL_EMPRESA_CCEE), fora do código.
EMPRESA_CCEE = os.environ.get("PAINEL_EMPRESA_CCEE", "").strip().upper()
RAMO_ATIVIDADE = "EXTRAÇÃO DE MINERAIS METÁLICOS"

# Índices que a Dcide mostra sem login no denergia.com.br. Consulta interna: ficam fora do site público
# e só são coletados onde o arquivo .env traz PAINEL_DCIDE=1.
DCIDE_ATIVO = os.environ.get("PAINEL_DCIDE") == "1"
DCIDE_INDICES = "https://widget-api.denergia.com.br/indices-curva-forward"
DCIDE_MODULACAO = "https://modulacao-api.denergia.com.br/api/indices/table/public"

# Notícias: buscas no Google News (RSS) e feeds diretos
NOTICIAS_BUSCAS = {
    "Preço e PLD": '"PLD" energia preço',
    "Nordeste e cortes": '(curtailment OR "cortes de geração" OR "submercado Nordeste") energia',
    "Regulação": '(ANEEL OR CCEE OR MME) ("mercado livre" OR encargos OR "preço de liquidação")',
    "Mercado livre": '"mercado livre de energia"',
}
NOTICIAS_FEEDS = {
    "MegaWhat": "https://megawhat.energy/feed/",
    "Agência iNFRA": "https://agenciainfra.com/blog/feed/",
}
NOTICIAS_FILTRO = r"energia|elétric|eletric|PLD|ANEEL|CCEE|\bONS\b|leil[ãa]o|transmiss|curtailment|reservat"
NOTICIAS_DIAS = 30

# Coleta automática enquanto o painel está no ar
INTERVALO_COLETA_H = 2

# Atraso tolerado (dias) entre hoje e o último dado de cada fonte
TOLERANCIA_DIAS = {
    "pld": 0,
    "cmo": 0,
    "cmo_semanal": 9,
    "ear": 4,
    "ena": 4,
    "carga": 4,
    "balanco": 4,
    "intercambio": 4,
    "cortes": 5,
    "ipca": 75,
    "noticias": 3,
    "encargos": 100,
    "mve": 75,
    "dessem": 0,
    "newave": 45,
    "contraparte": 21,
    "mre": 110,
    "consumo_ramo": 110,
    "termicas": 10,
    "vertimento": 10,
    "oni": 120,
    "chuva": 2,
    "ccee_mercado": 110,
    "ccee_agentes": 110,
    "dcide": 10,
}

# Limiares dos alertas automáticos
ALERTA_SPREAD = 20.0  # |NE - SE| médio de 7 dias, R$/MWh
ALERTA_PISO = 0.5  # fração de horas no piso em 7 dias
ALERTA_VARIACAO = 0.30  # variação do preço do dia contra a média de 7 dias

# Perfis de consumo comparados com a carga constante:
# (hora inicial, hora final exclusiva, só de segunda a sexta). Feriados não são tratados.
PERFIS_CARGA = {
    "Constante, 24 horas": (0, 24, False),
    "Dois turnos, 6h–22h, dias úteis": (6, 22, True),
    "Comercial, 8h–18h, dias úteis": (8, 18, True),
    "Noturno, 22h–6h": (22, 6, False),
    "Horas de sol, 9h–16h": (9, 16, False),
}

# Custo all-in de referência: premissas iniciais da tela (ajustáveis nos seletores)
CUSTO_SUBGRUPO = "A4"
CUSTO_MODALIDADE = "Azul"
CUSTO_FATOR_CARGA = 0.85  # consumo médio sobre a demanda contratada
CUSTO_PARCELA_PONTA = 0.09  # parte do consumo no horário de ponta (carga constante: cerca de 9%)

# Alertas e resumo diário. Os destinos (webhook do Teams, servidor de e-mail) ficam em
# variáveis de ambiente ou no arquivo .env, nunca neste arquivo: ver alertas.py.
RESUMO_HORA = 18  # hora local a partir da qual o resumo do dia é enviado
