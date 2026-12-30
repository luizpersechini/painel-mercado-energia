"""Versão estática do painel, para hospedar como página simples (GitHub Pages).

Executa app.py trocando o Streamlit por um substituto que escreve HTML: o conteúdo e os
cálculos são os mesmos do painel, e os seletores ficam na opção padrão. O que é só para
consulta interna (posição da empresa, índices da Dcide) fica fora: ver config.ESTATICO.

Uso: python site.py [pasta de destino]   (padrão: site/)
"""

from __future__ import annotations

import contextlib
import html
import os
import re
import runpy
import sys
import types
import unicodedata
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

os.environ["PAINEL_ESTATICO"] = "1"  # antes de importar config
RAIZ = Path(__file__).resolve().parent
NUMERO = re.compile(r"^(R\$ ?)?[-+–]?[\d.,]+ ?(%|mi|MW|MW médios|mm|p\.p\.)?$|^–$")

CSS = """
:root{--tinta:#1f2937;--suave:#6b7280;--linha:#e5e7eb;--fundo:#f8fafc;--destaque:#c2410c}
*{box-sizing:border-box}
body{margin:0;background:var(--fundo);color:var(--tinta);font:15px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif}
main{max-width:1240px;margin:0 auto;padding:20px 20px 48px}
h1{font-size:28px;margin:8px 0 4px}
h2,h3,h4{margin:22px 0 8px}
h5{font-size:16px;margin:26px 0 8px}
.col>h5{font-size:15.5px}
.col>h5:first-child{margin-top:0}
h6{font-size:14px;margin:20px 0 6px;color:var(--tinta)}
p{margin:6px 0}
a{color:#0369a1}
hr{border:0;border-top:1px solid var(--linha);margin:28px 0}
.cap{color:var(--suave);font-size:13px;margin:6px 0 10px}
.escolha{display:inline-block;font-size:13px;color:var(--suave);background:#fff;border:1px solid var(--linha);border-radius:6px;padding:3px 10px;margin:4px 0}
.escolha b{color:var(--tinta);font-weight:600}
.linha{display:grid;gap:14px 18px;align-items:start;margin:10px 0}
.linha:has(>.col>.metrica){align-items:stretch}
.col{min-width:0}
.fig{width:100%}
.metrica{background:#fff;border:1px solid var(--linha);border-radius:8px;padding:10px 14px;height:100%}
.metrica .r{font-size:13px;color:var(--suave)}
.metrica .v{font-size:23px;font-weight:600;line-height:1.3}
.metrica .d{font-size:12.5px;color:var(--suave)}
.metrica .d.bom{color:#15803d}
.metrica .d.ruim{color:#b91c1c}
.aviso{border-radius:8px;padding:10px 14px;margin:10px 0;background:#eff6ff;border:1px solid #bfdbfe;font-size:14px}
.aviso.warning{background:#fffbeb;border-color:#fde68a}
.aviso.error{background:#fef2f2;border-color:#fecaca}
.aviso.success{background:#f0fdf4;border-color:#bbf7d0}
.tabela{overflow:auto;background:#fff;border:1px solid var(--linha);border-radius:8px;margin:8px 0}
table{border-collapse:collapse;width:100%;font-size:13.5px}
th,td{padding:6px 10px;border-bottom:1px solid var(--linha);text-align:left;white-space:nowrap}
td{white-space:normal}
th{position:sticky;top:0;background:#f1f5f9;font-weight:600;z-index:1}
td.n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
tr:last-child td{border-bottom:0}
details{background:#fff;border:1px solid var(--linha);border-radius:8px;padding:8px 14px;margin:10px 0}
summary{cursor:pointer;font-weight:600;font-size:14px}
pre{white-space:pre-wrap;background:#fff;border:1px solid var(--linha);border-radius:8px;padding:10px 14px;font-size:13px}
.nav{display:flex;gap:6px;overflow-x:auto;scrollbar-width:none;border-bottom:1px solid var(--linha);margin:12px 0 0;position:sticky;top:0;background:var(--fundo);z-index:6;padding:8px 2px}
.nav::-webkit-scrollbar,.indice::-webkit-scrollbar{display:none}
.nav button{flex:none;font:inherit;font-size:14.5px;font-weight:600;line-height:1.3;border:1px solid var(--linha);background:#fff;color:#374151;padding:8px 14px;border-radius:8px;cursor:pointer;white-space:nowrap}
.nav button:hover{background:#fff7ed;border-color:#fdba74;color:var(--destaque)}
.nav button.ativa{background:var(--destaque);border-color:var(--destaque);color:#fff}
.nav button:focus-visible,.indice button:focus-visible{outline:2px solid #0369a1;outline-offset:1px}
.nav.mais::after,.indice.mais::after{content:"";position:sticky;right:-2px;flex:none;width:40px;margin-left:-40px;align-self:stretch;background:linear-gradient(90deg,transparent,var(--fundo));pointer-events:none}
.indice{display:flex;align-items:center;gap:2px;overflow-x:auto;scrollbar-width:none;position:sticky;top:var(--nav-h,55px);z-index:5;background:var(--fundo);padding:6px 2px;border-bottom:1px solid var(--linha)}
.indice span{flex:none;font-size:11.5px;color:var(--suave);margin-right:6px;text-transform:uppercase;letter-spacing:.05em}
.indice button{flex:none;font:inherit;font-size:13px;color:#4b5563;background:none;border:0;border-radius:999px;padding:4px 10px;cursor:pointer;white-space:nowrap}
.indice button:hover{background:#eef2f6;color:var(--tinta)}
.indice button.atual{background:#ffedd5;color:#9a3412}
.abas>section{display:none;padding-top:4px}
.abas>section.ativa{display:block}
.abas>section>h5{font-size:17px;margin:30px 0 10px;padding-top:22px;border-top:1px solid var(--linha)}
.abas>section>.linha:has(>.col>h5){margin-top:30px;padding-top:22px;border-top:1px solid var(--linha)}
.abas>section>:is(h5,.linha):first-child,.abas>section>.indice+:is(h5,.linha),.abas>section>.escolha:first-child+:is(h5,.linha),.abas>section>.indice+.escolha+:is(h5,.linha){margin-top:14px;padding-top:0;border-top:0}
.abas>section>hr{display:none}
footer{margin-top:36px;color:var(--suave);font-size:12.5px;border-top:1px solid var(--linha);padding-top:12px}
@media (max-width:820px){.linha{grid-template-columns:minmax(0,1fr)!important}.linha:has(>.col>.metrica){grid-template-columns:repeat(2,minmax(0,1fr))!important}.linha:has(>.col>.metrica)>.col:last-child:nth-child(odd){grid-column:1/-1}.linha>.col+.col>h5:first-child{margin-top:14px}main{padding:12px}h1{font-size:22px}.nav,.indice{margin-inline:-12px;padding-inline:12px}.nav button{padding:11px 14px}.indice button{padding:7px 10px}}
"""

JS = """
const feitas = new Set();
function desenhar(raiz) {
  raiz.querySelectorAll('.fig').forEach(el => {
    if (feitas.has(el.id) || el.offsetParent === null) return;
    feitas.add(el.id);
    const f = FIGS[el.id];
    Plotly.newPlot(el, f.data, f.layout, {displayModeBar: false, responsive: true, locale: 'pt-BR'});
  });
}
const calmo = matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth';
const principal = document.querySelector('main > .abas');
const barra = principal && principal.querySelector(':scope > .nav');
const indices = new Map();
let pendente = false;

// Mostra o esmaecido da borda direita enquanto houver itens escondidos na faixa.
function sobra(faixa) {
  const ver = () => faixa.classList.toggle('mais', faixa.scrollWidth - faixa.clientWidth - faixa.scrollLeft > 4);
  faixa.addEventListener('scroll', ver, {passive: true});
  addEventListener('resize', ver);
  ver();
  return ver;
}
function centrar(faixa, item, modo) {
  faixa.scrollTo({left: item.offsetLeft - (faixa.clientWidth - item.offsetWidth) / 2, behavior: modo});
}
function ativar(abas, botao, opcoes = {}) {
  abas.querySelectorAll(':scope > .nav > button, :scope > section').forEach(x => {
    const ligada = x.dataset.aba === botao.dataset.aba;
    x.classList.toggle('ativa', ligada);
    if (x.tagName === 'BUTTON') { x.setAttribute('aria-selected', ligada); x.tabIndex = ligada ? 0 : -1; }
  });
  centrar(botao.parentElement, botao, opcoes.inicial ? 'auto' : calmo);
  if (abas === principal && !opcoes.inicial) {
    if (opcoes.endereco !== false) history.replaceState(null, '', '#' + botao.dataset.slug);
    const topo = abas.getBoundingClientRect().top + scrollY;
    if (scrollY > topo) scrollTo({top: topo});
  }
  desenhar(abas);
  marcar();
}
function rotulo(titulo) {
  let r = titulo.split(/, | [(]/)[0].trim();
  const corte = r.indexOf(': ');
  if (r.length > 34 && corte >= 12) r = r.slice(0, corte);
  return r.length > 40 ? r.slice(0, r.lastIndexOf(' ', 39)) + '…' : r;
}
// Destaca no índice a seção que está no topo da tela.
function marcar() {
  pendente = false;
  const secao = principal && principal.querySelector(':scope > section.ativa');
  const dados = secao && indices.get(secao);
  if (!dados) return;
  dados.ver();
  const limite = barra.offsetHeight + dados.indice.offsetHeight + 28;
  const topos = dados.pares.map(([h]) => h.getBoundingClientRect().top);
  const passados = topos.filter(t => t <= limite);
  const noFim = scrollY > 0 && innerHeight + scrollY >= document.documentElement.scrollHeight - 2;
  const ref = noFim ? topos[topos.length - 1] : passados.length ? Math.max(...passados) : null;
  let primeiro = null;
  dados.pares.forEach(([, b], i) => {
    const atual = ref !== null && Math.abs(topos[i] - ref) < 4;
    b.classList.toggle('atual', atual);
    if (atual) b.setAttribute('aria-current', 'true'); else b.removeAttribute('aria-current');
    if (atual && !primeiro) primeiro = b;
  });
  if (primeiro !== dados.visto) {
    dados.visto = primeiro;
    if (primeiro) centrar(dados.indice, primeiro, 'auto');
  }
}
function ajustar() {
  if (barra) document.documentElement.style.setProperty('--nav-h', barra.offsetHeight + 'px');
}
function pelaUrl(inicial) {
  let slug = location.hash.slice(1);
  try { slug = decodeURIComponent(slug); } catch (erro) {}
  const b = slug && principal && [...principal.querySelectorAll(':scope > .nav > button')].find(x => x.dataset.slug === slug);
  if (b && !b.classList.contains('ativa')) ativar(principal, b, {inicial, endereco: false});
}

document.querySelectorAll('.abas').forEach(abas => {
  const botoes = [...abas.querySelectorAll(':scope > .nav > button')];
  const n = botoes.length;
  botoes.forEach(b => b.addEventListener('click', () => ativar(abas, b)));
  botoes[0].parentElement.addEventListener('keydown', e => {
    const i = botoes.indexOf(document.activeElement);
    const alvo = i < 0 ? null : {ArrowRight: botoes[(i + 1) % n], ArrowLeft: botoes[(i + n - 1) % n], Home: botoes[0], End: botoes[n - 1]}[e.key];
    if (!alvo) return;
    e.preventDefault();
    alvo.focus({preventScroll: true});
    ativar(abas, alvo);
  });
  sobra(botoes[0].parentElement);
});
// Índice das seções, nas abas com quatro ou mais.
if (principal) principal.querySelectorAll(':scope > section').forEach(secao => {
  const titulos = [...secao.querySelectorAll('h5')].filter(h => !h.closest('details'));
  if (titulos.length < 4) return;
  const indice = document.createElement('nav');
  indice.className = 'indice';
  indice.setAttribute('aria-label', 'Seções desta aba');
  indice.innerHTML = '<span>Nesta aba</span>';
  const pares = titulos.map(h => {
    const b = document.createElement('button');
    b.type = 'button';
    b.textContent = rotulo(h.textContent);
    b.title = h.textContent;
    b.addEventListener('click', () => scrollTo({top: h.getBoundingClientRect().top + scrollY - barra.offsetHeight - indice.offsetHeight - 12, behavior: calmo}));
    indice.append(b);
    return [h, b];
  });
  secao.prepend(indice);
  indices.set(secao, {indice, pares, ver: sobra(indice), visto: null});
});
addEventListener('scroll', () => { if (!pendente) { pendente = true; requestAnimationFrame(marcar); } }, {passive: true});
addEventListener('resize', () => { ajustar(); marcar(); });
addEventListener('hashchange', () => pelaUrl(false));
document.querySelectorAll('details').forEach(d => d.addEventListener('toggle', () => desenhar(d)));
ajustar();
pelaUrl(true);
desenhar(document);
marcar();
"""


def _md(texto) -> str:
    """Marcação em linha do Markdown que o painel usa: negrito, código e links."""
    t = html.escape(str(texto), quote=False).replace("\\$", "$")
    t = re.sub(
        r"\[([^\]]+)\]\((https?://[^)\s]+)\)",
        r'<a href="\2" target="_blank" rel="noopener noreferrer">\1</a>',
        t,
    )
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    return re.sub(r"`([^`]+)`", r"<code>\1</code>", t)


def _slug(texto) -> str:
    """Nome da aba no endereço da página: minúsculas, sem acento, com hífen."""
    simples = (
        unicodedata.normalize("NFKD", str(texto)).encode("ascii", "ignore").decode()
    )
    return re.sub(r"[^a-z0-9]+", "-", simples.lower()).strip("-")


def _markdown(texto) -> str:
    partes = []
    for linha in str(texto).strip().split("\n"):
        linha = linha.strip()
        titulo = re.match(r"(#{1,6}) (.*)", linha)
        if titulo:
            n = len(titulo.group(1))
            partes.append(f"<h{n}>{_md(titulo.group(2))}</h{n}>")
        elif linha.startswith("- "):
            partes.append(f"<p>• {_md(linha[2:])}</p>")
        elif linha:
            partes.append(f"<p>{_md(linha)}</p>")
    return "".join(partes)


class Bloco:
    """Trecho da página. Serve de contexto (`with coluna:`) e aceita as chamadas do Streamlit (`coluna.metric(...)`)."""

    def __init__(self, pagina: "Pagina", abre: str = "", fecha: str = ""):
        self.pagina, self.abre, self.fecha, self.itens = pagina, abre, fecha, []

    def __enter__(self):
        self.pagina.pilha.append(self)
        return self

    def __exit__(self, *erro):
        self.pagina.pilha.pop()
        return False

    def __getattr__(self, nome):
        if nome.startswith("_"):
            raise AttributeError(nome)
        funcao = getattr(self.pagina, nome)

        def chamada(*args, **kwargs):
            with self:
                return funcao(*args, **kwargs)

        return chamada

    def html(self) -> str:
        return (
            self.abre
            + "".join(i.html() if isinstance(i, Bloco) else i for i in self.itens)
            + self.fecha
        )


class Pagina:
    """Substituto do módulo streamlit com o que app.py e secoes.py usam."""

    def __init__(self):
        self.raiz = Bloco(self)
        self.pilha = [self.raiz]
        self.figuras: dict[str, str] = {}
        self.titulo = "Painel"
        self.session_state: dict = {}
        self.column_config = types.SimpleNamespace(
            LinkColumn=lambda *a, **k: ("link", k.get("display_text"))
        )

    def _add(self, item):
        self.pilha[-1].itens.append(item)
        return item

    # --- sem efeito na versão estática
    def set_page_config(self, page_title: str = "Painel", **_):
        self.titulo = page_title

    def cache_data(self, funcao=None, **_):
        return funcao if callable(funcao) else (lambda f: f)

    cache_resource = cache_data

    def spinner(self, *_, **__):
        return contextlib.nullcontext()

    def rerun(self):
        pass

    def button(self, *_, **__) -> bool:
        return False

    def toggle(self, rotulo, value: bool = False, **_) -> bool:
        return value

    checkbox = toggle

    # --- texto
    def title(self, texto, **_):
        self._add(f"<h1>{_md(texto)}</h1>")

    def markdown(self, texto, **_):
        self._add(_markdown(texto))

    def caption(self, texto, **_):
        self._add(f'<p class="cap">{_md(texto)}</p>')

    def write(self, *args, **_):
        self._add("".join(f"<p>{_md(a)}</p>" for a in args))

    def text(self, texto, **_):
        self._add(f"<pre>{html.escape(str(texto))}</pre>")

    def divider(self, **_):
        self._add("<hr>")

    def _aviso(self, tipo: str):
        return lambda texto, **_: self._add(
            f'<div class="aviso {tipo}">{_md(texto)}</div>'
        )

    def __getattr__(self, nome):
        if nome in ("info", "warning", "error", "success"):
            return self._aviso(nome)
        raise AttributeError(f"site.py não trata st.{nome}; acrescente em Pagina")

    def metric(
        self,
        label,
        value,
        delta=None,
        delta_color: str = "normal",
        delta_arrow: str = "auto",
        **_,
    ):
        extra = ""
        if delta not in (None, ""):
            texto = str(delta).strip()
            negativo = texto.startswith(("-", "–"))
            classe = (
                ""
                if delta_color == "off"
                else ("ruim" if negativo != (delta_color == "inverse") else "bom")
            )
            seta = "" if delta_arrow == "off" else ("↓ " if negativo else "↑ ")
            numero = re.match(r"[-–+]?[\d.,]+", texto)
            if numero and not re.search(
                r"[1-9]", numero.group(0)
            ):  # variação nula: sem seta nem cor
                classe, seta = "", ""
            extra = f'<div class="d {classe}">{seta}{html.escape(texto)}</div>'
        self._add(
            f'<div class="metrica"><div class="r">{_md(label)}</div><div class="v">{html.escape(str(value))}</div>{extra}</div>'
        )

    # --- estrutura
    def columns(self, spec, **_):
        pesos = [1] * spec if isinstance(spec, int) else list(spec)
        grade = " ".join(f"minmax(0,{p}fr)" for p in pesos)
        linha = self._add(
            Bloco(
                self,
                f'<div class="linha" style="grid-template-columns:{grade}">',
                "</div>",
            )
        )
        colunas = [Bloco(self, '<div class="col">', "</div>") for _ in pesos]
        linha.itens.extend(colunas)
        return colunas

    def tabs(self, nomes, **_):
        bloco = self._add(Bloco(self, '<div class="abas">', "</div>"))
        botoes, abas = [], []
        for i, nome in enumerate(nomes):
            slug = _slug(nome)
            classe, marcada, foco = (
                ("ativa", "true", 0) if i == 0 else ("", "false", -1)
            )
            botoes.append(
                f'<button type="button" role="tab" id="aba-{slug}" aria-controls="painel-{slug}" aria-selected="{marcada}" '
                f'tabindex="{foco}" class="{classe}" data-aba="{i}" data-slug="{slug}">{html.escape(nome)}</button>'
            )
            abas.append(
                Bloco(
                    self,
                    f'<section role="tabpanel" id="painel-{slug}" aria-labelledby="aba-{slug}" class="{classe}" data-aba="{i}">',
                    "</section>",
                )
            )
        bloco.itens.append(
            f'<div class="nav" role="tablist" aria-label="Partes do painel">{"".join(botoes)}</div>'
        )
        bloco.itens.extend(abas)
        return abas

    def expander(self, rotulo, expanded: bool = False, **_):
        return self._add(
            Bloco(
                self,
                f"<details{' open' if expanded else ''}><summary>{_md(rotulo)}</summary>",
                "</details>",
            )
        )

    # --- seletores: ficam na opção padrão, mostrada na página
    def selectbox(self, rotulo, options, index=0, format_func=str, **_):
        opcoes = list(options)
        valor = opcoes[index or 0]
        self._add(
            f'<p class="escolha">{html.escape(str(rotulo))}: <b>{html.escape(str(format_func(valor)))}</b></p>'
        )
        return valor

    radio = selectbox

    def _fixo(self, rotulo, texto: str) -> None:
        self._add(
            f'<p class="escolha">{html.escape(str(rotulo))}: <b>{html.escape(texto)}</b></p>'
        )

    def multiselect(self, rotulo, options, default=None, format_func=str, **_):
        valores = list(default or [])
        self._fixo(rotulo, ", ".join(str(format_func(v)) for v in valores))
        return valores

    def slider(
        self, rotulo, min_value=None, max_value=None, value=None, step=None, **_
    ):
        valor = min_value if value is None else value
        self._fixo(rotulo, f"{valor:g}".replace(".", ","))
        return valor

    def number_input(
        self, rotulo, min_value=None, max_value=None, value=None, step=None, **_
    ):
        valor = min_value if value is None else value
        self._fixo(rotulo, f"{valor:g}".replace(".", ","))
        return valor

    # --- gráficos e tabelas
    def plotly_chart(self, fig, **_):
        ident = f"f{len(self.figuras)}"
        self.figuras[ident] = fig.to_json().replace("</", "<\\/")
        self._add(
            f'<div class="fig" id="{ident}" style="height:{fig.layout.height or 330}px"></div>'
        )

    def dataframe(self, df, column_config=None, height=None, **_):
        links = {
            c: v[1]
            for c, v in (column_config or {}).items()
            if isinstance(v, tuple) and v[0] == "link"
        }
        cabecalho = "".join(f"<th>{html.escape(str(c))}</th>" for c in df.columns)
        linhas = []
        for linha in df.itertuples(index=False):
            celulas = []
            for coluna, valor in zip(df.columns, linha):
                texto = "" if valor is None or valor != valor else str(valor)
                if coluna in links and texto.startswith(("http://", "https://")):
                    rotulo = links[coluna] if isinstance(links[coluna], str) else texto
                    celulas.append(
                        f'<td><a href="{html.escape(texto)}" target="_blank" rel="noopener noreferrer">{html.escape(rotulo)}</a></td>'
                    )
                else:
                    celulas.append(
                        f"<td{' class=n' if NUMERO.match(texto) else ''}>{html.escape(texto)}</td>"
                    )
            linhas.append(f"<tr>{''.join(celulas)}</tr>")
        self._add(
            f'<div class="tabela" style="max-height:{height or 440}px"><table><thead><tr>{cabecalho}</tr></thead>'
            f"<tbody>{''.join(linhas)}</tbody></table></div>"
        )


def gerar(destino: Path) -> Path:
    from plotly.offline import get_plotlyjs

    pagina = Pagina()
    sys.modules["streamlit"] = (
        pagina  # app.py e secoes.py fazem `import streamlit as st`
    )
    sys.path.insert(0, str(RAIZ))
    runpy.run_path(str(RAIZ / "app.py"), run_name="__main__")
    from relatorio import LOCALE  # dicionário pt-BR dos gráficos

    agora = datetime.now(ZoneInfo("America/Sao_Paulo"))
    figuras = "{" + ",".join(f'"{k}":{v}' for k, v in pagina.figuras.items()) + "}"
    documento = (
        '<!DOCTYPE html><html lang="pt-BR"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="robots" content="noindex">'
        f"<title>{html.escape(pagina.titulo)}</title><style>{CSS}</style></head><body><main>{pagina.raiz.html()}"
        f"<footer>Versão estática gerada em {agora:%d/%m/%Y às %H:%M} (horário de Brasília) a partir de dados públicos da CCEE, do ONS, "
        "da ANEEL, do Banco Central e da NOAA. Os seletores ficam na opção padrão. Material informativo, sem recomendação de contratação.</footer>"
        f'</main><script src="plotly.min.js"></script><script>{LOCALE}</script><script>const FIGS = {figuras};{JS}</script></body></html>'
    )
    destino.mkdir(parents=True, exist_ok=True)
    (destino / "index.html").write_text(documento, encoding="utf-8")
    (destino / "plotly.min.js").write_text(get_plotlyjs(), encoding="utf-8")
    (destino / ".nojekyll").write_text("", encoding="utf-8")
    return destino / "index.html"


if __name__ == "__main__":
    saida = gerar(Path(sys.argv[1]) if len(sys.argv) > 1 else RAIZ / "site")
    print(f"{saida} ({saida.stat().st_size / 1e6:.1f} MB)")
