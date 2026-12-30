#!/bin/sh
# Pede ao GitHub uma atualização do site agora. A atualização diária roda sozinha (.github/workflows/atualizar.yml).
exec gh workflow run atualizar.yml --repo luizpersechini/painel-mercado-energia
