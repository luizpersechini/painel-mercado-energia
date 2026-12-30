#!/bin/sh
# Envia ao GitHub os dados coletados nesta máquina (CCEE e índices da Dcide) e pede a atualização do site.
# Os servidores do GitHub não têm acesso à CCEE; as outras fontes eles atualizam sozinhos, todo dia.
set -e
cd "$(dirname "$0")"
REPO=luizpersechini/painel-mercado-energia
PACOTE="$(mktemp -d)/ccee.tar.gz"
.venv/bin/python coleta.py pld encargos mve contraparte mre consumo_ramo pld_sombra ccee_mercado ccee_agentes dcide
.venv/bin/python - "$PACOTE" <<'PY'
import sys
import coleta

coleta.empacotar_ccee(sys.argv[1])
PY
gh release view dados-ccee --repo "$REPO" >/dev/null 2>&1 || gh release create dados-ccee --repo "$REPO" \
  --title "Dados enviados ao painel" --notes "Dados abertos da CCEE e índices públicos da Dcide usados pelo painel, enviados de uma máquina com acesso à CCEE."
gh release upload dados-ccee "$PACOTE" --clobber --repo "$REPO"
gh workflow run atualizar.yml --repo "$REPO"
echo "dados enviados; a atualização do site leva cerca de 3 minutos"
