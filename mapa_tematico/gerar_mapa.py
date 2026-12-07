#!/usr/bin/env python3
"""Mapa temático: riqueza de espécies nativas de mamíferos registradas no GBIF em MG.

Uso (a partir da raiz do repositório):
    pip install -r mapa_tematico/requirements.txt
    python mapa_tematico/gerar_mapa.py

Entradas:
    dados/tratados/ocorrencia_mamifero.csv, taxon.csv, unidade_conservacao.csv
        (gerados por scripts/preparar_dados.py a partir do download GBIF e da IDE-Sisema)
    mapa_tematico/dados/ufs_brasil_ibge.geojson
        (malha de UFs do IBGE, API de malhas v3; baixada uma vez e versionada)

Saídas:
    mapa_tematico/Mapa_tematico_mamiferos_MG.pdf   entrega: 2 páginas A4 paisagem (texto + mapa)
  em mapa_tematico/saida/:
    mapa_mamiferos_mg.png     só o mapa, em 300 dpi
    hexagonos_riqueza.gpkg    grade com a riqueza por hexágono (para abrir no QGIS)
    estatisticas.txt          números citados no texto

O script é determinístico.
"""
import re
import tempfile
from pathlib import Path

import geopandas as gpd
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import pymupdf
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate
from shapely import wkb
from shapely.geometry import Polygon

RAIZ = Path(__file__).resolve().parent.parent
TRATADOS = RAIZ / "dados" / "tratados"
AQUI = Path(__file__).resolve().parent
SAIDA = AQUI / "saida"
UFS = AQUI / "dados" / "ufs_brasil_ibge.geojson"
ENTREGA = AQUI / "Mapa_tematico_mamiferos_MG.pdf"  # PDF de entrega (2 páginas)

CRS_GEO = "EPSG:4674"      # SIRGAS 2000
CRS_PROJ = "EPSG:5880"     # SIRGAS 2000 / Policônica do Brasil (metros)
COD_MG = "31"
LARGURA_HEX = 25_000       # distância entre lados opostos do hexágono (m)

# Espécies domésticas, exóticas ou de cativeiro presentes no download
EXOTICAS = {
    "Bos taurus": "gado", "Sus scrofa": "porco/javali", "Canis familiaris": "cão",
    "Canis lupus": "cão/lobo", "Felis catus": "gato", "Equus caballus": "cavalo",
    "Panthera leo": "leão (cativeiro)", "Lepus europaeus": "lebre-europeia",
    "Mus musculus": "camundongo", "Rattus rattus": "rato-preto",
    "Rattus norvegicus": "ratazana", "Rattus tanezumi": "rato-asiático",
}

# Unidades de conservação de proteção integral (SNUC)
PROTECAO_INTEGRAL = {"PAR", "ESEC", "REBIO", "MONA", "RVS"}

CLASSES = [  # (mín, máx, rótulo, cor)
    (0, 0, "Sem registro", "#e6e3da"),
    (1, 2, "1–2", "#fde3a0"),
    (3, 5, "3–5", "#f5a05a"),
    (6, 10, "6–10", "#de5a5f"),
    (11, 20, "11–20", "#8f2a6e"),
    (21, 10_000, "21 ou mais", "#2b0f45"),
]

# Rótulos do mapa: hexágono que contém o ponto (lon, lat) e deslocamento do texto (km).
# Pontos escolhidos a partir dos hexágonos mais ricos listados em saida/estatisticas.txt.
DESTAQUES = [
    ("Viçosa", (-42.84, -20.72), (150, -40)),
    ("Lagoa Santa", (-43.96, -19.56), (-190, 70)),
    ("Serra do Cipó", (-43.56, -19.32), (150, 90)),
    ("Serra do Rola Moça", (-43.93, -20.01), (-230, 0)),
    ("P.E. do Rio Preto", (-43.43, -18.09), (150, 40)),
    ("P.E. da Lapa Grande", (-43.92, -16.77), (-200, 40)),
    ("Juiz de Fora", (-43.39, -21.76), (170, -15)),
    ("Ibitipoca", (-43.81, -21.79), (-170, -60)),
]

COR_TEXTO = "#24163a"
COR_TITULO_SECAO = "#9c2f6f"

plt.rcParams["font.family"] = ["Segoe UI", "DejaVu Sans"]
import logging
logging.getLogger("matplotlib.font_manager").setLevel(logging.ERROR)  # fontes ausentes caem no fallback


# --------------------------------------------------------------------------- dados
def carrega_ocorrencias():
    occ = pd.read_csv(TRATADOS / "ocorrencia_mamifero.csv", dtype={"taxon_key": str})
    tax = pd.read_csv(TRATADOS / "taxon.csv", dtype={"taxon_key": str})
    est = {"inicial": len(occ)}
    df = occ.merge(tax[["taxon_key", "especie", "familia", "ordem"]], on="taxon_key", how="left")
    est["sem_especie"] = int(df["especie"].isna().sum())
    df = df[df["especie"].notna()]
    exo = df["especie"].isin(EXOTICAS)
    est["exoticas"] = int(exo.sum())
    df = df[~exo]
    xy = df["geom"].str.extract(r"POINT\(([-\d.]+) ([-\d.]+)\)").astype(float)
    gdf = gpd.GeoDataFrame(df, geometry=gpd.points_from_xy(xy[0], xy[1]), crs=CRS_GEO)
    return gdf.to_crs(CRS_PROJ), est


def carrega_ufs():
    ufs = gpd.read_file(UFS).set_crs("EPSG:4326", allow_override=True).to_crs(CRS_PROJ)
    mg = ufs[ufs["codarea"] == COD_MG].geometry.union_all()
    return ufs, mg


def carrega_ucs():
    uc = pd.read_csv(TRATADOS / "unidade_conservacao.csv")
    uc = uc[uc["cod_categoria"].isin(PROTECAO_INTEGRAL)]
    geom = uc["geom"].apply(lambda h: wkb.loads(h, hex=True))
    return gpd.GeoDataFrame(uc.drop(columns="geom"), geometry=geom, crs=CRS_GEO).to_crs(CRS_PROJ)


def grade_hexagonal(limite, largura):
    """Hexágonos de topo plano, com `largura` entre lados opostos, recortados pelo limite."""
    r = largura / np.sqrt(3)                     # raio (= lado)
    dx, dy = 1.5 * r, largura
    xmin, ymin, xmax, ymax = limite.bounds
    angulos = np.radians(np.arange(0, 360, 60))
    hexes = []
    for i, x in enumerate(np.arange(xmin - r, xmax + 2 * r, dx)):
        deslocamento = dy / 2 if i % 2 else 0
        for y in np.arange(ymin - dy, ymax + dy, dy):
            cy = y + deslocamento
            hexes.append(Polygon(zip(x + r * np.cos(angulos), cy + r * np.sin(angulos))))
    g = gpd.GeoDataFrame(geometry=hexes, crs=CRS_PROJ)
    g = g[g.intersects(limite)].copy()
    g["geometry"] = g.intersection(limite)
    g = g[g.area > 0].reset_index(drop=True)
    g["id_hex"] = g.index + 1
    return g


def classifica(n):
    for i, (lo, hi, _, _) in enumerate(CLASSES):
        if lo <= n <= hi:
            return i
    raise ValueError(n)


# --------------------------------------------------------------------------- mapa
def desenha_mapa(fig, hexes, ufs, mg, ucs, pts, est):
    ax = fig.add_axes([0.03, 0.10, 0.94, 0.76])
    ax.set_axis_off()
    ax.set_aspect("equal")

    xmin, ymin, xmax, ymax = mg.bounds
    mx, my = 0.10 * (xmax - xmin), 0.06 * (ymax - ymin)
    ax.set_xlim(xmin - 3.2 * mx, xmax + 1.6 * mx)
    ax.set_ylim(ymin - my, ymax + my)

    vizinhos = ufs[ufs["codarea"] != COD_MG]
    vizinhos.plot(ax=ax, facecolor="#f7f6f2", edgecolor="#cfcabd", linewidth=0.5, zorder=0)
    cores = [CLASSES[c][3] for c in hexes["classe"]]
    hexes.plot(ax=ax, color=cores, edgecolor="white", linewidth=0.35, zorder=1)
    ucs.boundary.plot(ax=ax, color="#1f6f5c", linewidth=0.55, zorder=2)
    gpd.GeoSeries([mg], crs=CRS_PROJ).boundary.plot(ax=ax, color="#3d3550", linewidth=0.9, zorder=3)

    # nomes dos estados vizinhos
    siglas = {"29": "BA", "50": "MS", "51": "MT", "52": "GO", "53": "DF", "32": "ES",
              "33": "RJ", "35": "SP"}
    for cod, sig in siglas.items():
        geom = ufs.loc[ufs["codarea"] == cod].geometry.union_all()
        p = geom.representative_point()
        if cod == "29":
            p = gpd.points_from_xy([-42.0], [-14.6], crs=CRS_GEO).to_crs(CRS_PROJ)[0]
        if cod == "52":
            p = gpd.points_from_xy([-48.6], [-16.2], crs=CRS_GEO).to_crs(CRS_PROJ)[0]
        if cod == "35":
            p = gpd.points_from_xy([-47.6], [-21.9], crs=CRS_GEO).to_crs(CRS_PROJ)[0]
        if cod == "33":
            p = gpd.points_from_xy([-42.6], [-22.3], crs=CRS_GEO).to_crs(CRS_PROJ)[0]
        if cod == "32":
            p = gpd.points_from_xy([-40.55], [-19.6], crs=CRS_GEO).to_crs(CRS_PROJ)[0]
        if cod == "53":
            p = gpd.points_from_xy([-47.8], [-15.6], crs=CRS_GEO).to_crs(CRS_PROJ)[0]
        x0, x1 = ax.get_xlim()
        y0, y1 = ax.get_ylim()
        if x0 < p.x < x1 and y0 < p.y < y1:
            ax.text(p.x, p.y, sig, ha="center", va="center", fontsize=8.5,
                    color="#a9a294", fontweight="bold", zorder=4)

    # destaques
    for nome, (lon, lat), (ox, oy) in DESTAQUES:
        alvo = gpd.points_from_xy([lon], [lat], crs=CRS_GEO).to_crs(CRS_PROJ)[0]
        h = hexes.loc[hexes.geometry.distance(alvo).idxmin()]
        c = h.geometry.centroid
        ax.annotate(f"{nome} ({h['riqueza']})", xy=(c.x, c.y),
                    xytext=(c.x + ox * 1000, c.y + oy * 1000),
                    fontsize=8.5, color=COR_TEXTO, ha="left" if ox > 0 else "right", va="center",
                    arrowprops=dict(arrowstyle="-", color=COR_TEXTO, lw=0.6, shrinkA=0, shrinkB=2),
                    bbox=dict(boxstyle="round,pad=0.2", fc="white", ec="none", alpha=0.85),
                    zorder=6)

    # legenda
    contagem = hexes["classe"].value_counts()
    itens = [Patch(facecolor=cor, edgecolor="none", label=f"{rot}  ({contagem.get(i, 0)})")
             for i, (_, _, rot, cor) in enumerate(CLASSES)]
    leg = ax.legend(handles=itens, title="Espécies nativas por hexágono\n(nº de hexágonos)",
                    loc="upper left", bbox_to_anchor=(0.0, 0.98), frameon=False, fontsize=9,
                    title_fontsize=9.5, alignment="left", handlelength=1.6, handleheight=1.0)
    ax.add_artist(leg)
    leg2 = ax.legend(handles=[
        Line2D([], [], color="#1f6f5c", lw=1.0, label="UC de proteção integral\n(parques, ESEC, REBIO, MONA, RVS)"),
        Line2D([], [], color="#3d3550", lw=1.2, label="Limite estadual (IBGE)"),
    ], loc="upper left", bbox_to_anchor=(0.0, 0.62), frameon=False, fontsize=8.5)
    ax.add_artist(leg2)

    # escala e norte
    x1 = xmax + 1.2 * mx
    y0 = ymin - 0.4 * my
    for k, cor in enumerate(["black", "white", "black", "white"]):
        ax.add_patch(plt.Rectangle((x1 - 200_000 + k * 50_000, y0), 50_000, 7_000, facecolor=cor,
                                   edgecolor="black", linewidth=0.6, zorder=7))
    for xx, t in [(x1 - 200_000, "0"), (x1 - 100_000, "100"), (x1, "200 km")]:
        ax.text(xx, y0 + 13_000, t, ha="center", va="bottom", fontsize=8)
    nx, ny = xmax + 0.8 * mx, ymax - 0.02 * (ymax - ymin)
    ax.annotate("", xy=(nx, ny), xytext=(nx, ny - 55_000),
                arrowprops=dict(arrowstyle="-|>", color="black", lw=1.2))
    ax.text(nx, ny - 75_000, "N", ha="center", va="top", fontsize=10, fontweight="bold")

    fig.text(0.05, 0.93, "Onde Minas Gerais conhece seus mamíferos?", fontsize=20,
             fontweight="bold", color=COR_TEXTO)
    n_reg = f"{est['registros_final']:,}".replace(",", ".")
    fig.text(0.05, 0.895, f"Riqueza de espécies nativas com registro no GBIF, por hexágono de 25 km "
             f"({est['ano_min']}–{est['ano_max']}; {n_reg} registros de {est['especies']} espécies)",
             fontsize=11, color="#5b5566")
    fig.text(0.05, 0.035,
             "Fontes: GBIF.org (23/11/2026), doi.org/10.15468/dl.k5vaf5; IDE-Sisema/SEMAD-MG (UCs: IEF e ICMBio); "
             "IBGE, malha de UFs (API de malhas v3). Projeção: SIRGAS 2000 / Policônica do Brasil (EPSG:5880).\n"
             "Elaboração: Avelino, Dias, Paschoal Neto e Vieira (CSI803/UFOP, 2026), "
             "github.com/Lucas-S-Vieira/Banco-de-dados-geografico.",
             fontsize=7.5, color="#6b6577", linespacing=1.5)


# --------------------------------------------------------------------------- texto
PASTA_FONTES = Path("C:/Windows/Fonts")


def registra_fontes():
    """Calibri quando disponível (Windows); senão, Helvetica embutida."""
    arquivos = {"Texto": "calibri.ttf", "Texto-B": "calibrib.ttf", "Texto-I": "calibrii.ttf",
                "Texto-BI": "calibriz.ttf"}
    if not all((PASTA_FONTES / a).exists() for a in arquivos.values()):
        return "Helvetica", "Helvetica-Bold"
    for nome, arq in arquivos.items():
        pdfmetrics.registerFont(TTFont(nome, str(PASTA_FONTES / arq)))
    pdfmetrics.registerFontFamily("Texto", normal="Texto", bold="Texto-B", italic="Texto-I",
                                  boldItalic="Texto-BI")
    return "Texto", "Texto-B"


def pagina_texto(caminho, est):
    """Página 1 (texto) em A4 paisagem."""
    f = lambda n: f"{n:,}".replace(",", ".")
    p = lambda x: f"{x:.1f}".replace(".", ",")
    secoes = [
        ("Fonte dos dados", [
            f"Ocorrências de mamíferos em Minas Gerais do **GBIF** (download de 23/11/2026, DOI 10.15468/dl.k5vaf5, "
            f"licença CC BY 4.0), tratadas pelo próprio grupo no repositório "
            f"*github.com/Lucas-S-Vieira/Banco-de-dados-geografico*, em trabalho anterior da disciplina. As unidades "
            f"de conservação vêm da IDE-Sisema/SEMAD-MG (IEF e ICMBio) e o limite estadual vem da **malha de UFs do "
            f"IBGE** (API de malhas v3). Os registros do GBIF são pontos com coordenadas, mas a unidade de análise é "
            f"a grade hexagonal."]),
        ("Extração e preparação", [
            f"O tratamento anterior já havia descartado registros duplicados, fósseis, com incerteza de coordenada "
            f"acima de 10 km e fora de um retângulo envolvente de MG ({f(est['inicial'])} registros restantes). Em "
            f"seguida, as ocorrências foram unidas à tabela de táxons pelo identificador do táxon e foram removidos os "
            f"registros sem espécie identificada ({f(est['sem_especie'])}), assim como os de animais domésticos, "
            f"exóticos ou de cativeiro ({f(est['exoticas'])}, como gado, cães, gatos e porcos). Como o retângulo inclui "
            f"partes dos estados vizinhos, os pontos foram recortados pelo polígono de MG do IBGE, o que eliminou "
            f"mais {f(est['fora_mg'])}. Ficaram **{f(est['registros_final'])} registros de {est['especies']} espécies**.",
            f"As camadas foram reprojetadas para a Policônica do Brasil (SIRGAS 2000, EPSG:5880), em metros. Foi criada "
            f"uma grade de {f(est['n_hex'])} hexágonos com 25 km entre lados opostos (≈541 km²), recortada pelo limite "
            f"estadual; em cada um foi contado o número de *espécies distintas*, classificado em seis faixas manuais. "
            f"Hexágonos sem registro aparecem em cinza para separar falta de dado de valores baixos, e as UCs de "
            f"proteção integral aparecem em contorno verde."]),
        ("O que o mapa mostra", [
            f"O conhecimento registrado sobre os mamíferos mineiros é muito desigual. **{p(est['pct_vazio'])}% dos "
            f"hexágonos ({f(est['n_vazio'])} de {f(est['n_hex'])}) não têm nenhuma espécie registrada**, e entre os "
            f"que têm a mediana é de {est['mediana']:g} espécies. A maior riqueza ({est['max']} espécies) está em "
            f"Viçosa, onde há universidade e coleções de pesquisa, fora de qualquer UC. As demais manchas ficam em "
            f"torno de Belo Horizonte (Lagoa Santa, Serra do Rola Moça, Serra do Cipó), no Espinhaço (P.E. do Rio "
            f"Preto) e na Zona da Mata (Juiz de Fora, Ibitipoca): **{p(est['pct_hex_uc_top'])}% dos hexágonos com 21 "
            f"espécies ou mais tocam uma UC de proteção integral**, contra {p(est['pct_hex_uc_todos'])}% do total. "
            f"O Noroeste, o Triângulo e o Jequitinhonha aparecem quase vazios."]),
        ("Como ler com cuidado", [
            f"O mapa mostra **esforço de registro**, não a distribuição real das espécies: cinza não significa "
            f"ausência de mamíferos. Cerca de {p(est['pct_sisbio'])}% dos registros vêm do SISBio/ICMBio, ligados a "
            f"pesquisas autorizadas, muitas em unidades de conservação, e {p(est['pct_2010'])}% são de 2010 em diante. "
            f"Há muitos registros em poucos pontos (um único ponto reúne {f(est['max_ponto'])}), então a contagem de "
            f"espécies, e não de registros, reduz esse viés. Sinônimos e identificações antigas podem alterar o total. "
            f"Os hexágonos da borda foram recortados pelo limite e têm área menor, o que tende a subestimar sua riqueza."]),
    ]
    normal, negrito = registra_fontes()
    estilo = lambda nome, fonte, tam, cor, antes=0, depois=0: ParagraphStyle(
        nome, fontName=fonte, fontSize=tam, leading=tam * 1.38, textColor=HexColor(cor),
        spaceBefore=antes, spaceAfter=depois)
    h1 = estilo("h1", negrito, 22, COR_TEXTO, depois=2)
    sub = estilo("sub", normal, 11.5, "#5b5566")
    autores = estilo("autores", normal, 9.5, "#7a7484", depois=4)
    h2 = estilo("h2", negrito, 12.5, COR_TITULO_SECAO, antes=8, depois=2)
    corpo_st = estilo("corpo", normal, 10.3, "#1d1a22", depois=3)
    rodape = estilo("rodape", normal, 8, "#7a7484", antes=8)

    def rico(t):
        t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
        return re.sub(r"\*(.+?)\*", r"<i>\1</i>", t)

    fluxo = [
        Paragraph("Onde Minas Gerais conhece seus mamíferos?", h1),
        Paragraph("Riqueza de espécies nativas registradas no GBIF por hexágono de 25 km, "
                  f"{est['ano_min']}–{est['ano_max']}", sub),
        Paragraph("CSI803 Banco de Dados Geográficos (UFOP) · Edson Paschoal Neto, Gabriel Soares Avelino, "
                  "Gustavo Guimarães de Oliveira Dias e Lucas Salgado Vieira", autores),
    ]
    for titulo, paragrafos in secoes:
        fluxo.append(Paragraph(titulo, h2))
        fluxo.extend(Paragraph(rico(t), corpo_st) for t in paragrafos)
    fluxo.append(Paragraph(
        "Software e projeção: dados preparados e mapa gerado em Python (pandas, GeoPandas, Shapely, pyproj, "
        "Matplotlib e ReportLab), script mapa_tematico/gerar_mapa.py; grade também exportada em GeoPackage para o "
        "QGIS. Mapa em SIRGAS 2000 / Policônica do Brasil (EPSG:5880). Mapa na página 2.", rodape))
    SimpleDocTemplate(str(caminho), pagesize=landscape(A4), leftMargin=46, rightMargin=46,
                      topMargin=34, bottomMargin=28, title="Onde Minas Gerais conhece seus mamíferos?").build(fluxo)


# --------------------------------------------------------------------------- main
def main():
    SAIDA.mkdir(exist_ok=True)
    pts, est = carrega_ocorrencias()
    ufs, mg = carrega_ufs()
    ucs = carrega_ucs()

    dentro = pts.within(mg)
    est["fora_mg"] = int((~dentro).sum())
    pts = pts[dentro].copy()
    est["registros_final"] = len(pts)
    est["especies"] = pts["especie"].nunique()
    est["ano_min"], est["ano_max"] = int(pts["ano"].min()), int(pts["ano"].max())

    hexes = grade_hexagonal(mg, LARGURA_HEX)
    junta = gpd.sjoin(pts[["especie", "geometry"]], hexes[["id_hex", "geometry"]],
                      predicate="intersects", how="inner")
    junta = junta[~junta.index.duplicated()]  # ponto na fronteira entre dois hexágonos conta uma vez
    riqueza = junta.groupby("id_hex")["especie"].nunique()
    registros = junta.groupby("id_hex").size()
    hexes["riqueza"] = hexes["id_hex"].map(riqueza).fillna(0).astype(int)
    hexes["registros"] = hexes["id_hex"].map(registros).fillna(0).astype(int)
    hexes["classe"] = hexes["riqueza"].apply(classifica)
    hexes["faixa"] = hexes["classe"].map(lambda c: CLASSES[c][2])
    hexes["toca_uc_pi"] = hexes.intersects(ucs.geometry.union_all())

    com = hexes[hexes["riqueza"] > 0]
    top = hexes[hexes["riqueza"] >= 21]
    xy = pts.geometry.apply(lambda g: (round(g.x), round(g.y)))
    est.update(
        n_hex=len(hexes), n_vazio=int((hexes["riqueza"] == 0).sum()),
        pct_vazio=100 * (hexes["riqueza"] == 0).mean(), mediana=float(com["riqueza"].median()),
        max=int(hexes["riqueza"].max()),
        pct_hex_uc_top=100 * top["toca_uc_pi"].mean(), pct_hex_uc_todos=100 * hexes["toca_uc_pi"].mean(),
        pct_sisbio=100 * pts["instituicao"].fillna("").str.contains("SISBIO|ICMBio", case=False).mean(),
        pct_2010=100 * (pts["ano"] >= 2010).sum() / pts["ano"].notna().sum(),
        max_ponto=int(xy.value_counts().iloc[0]),
    )

    hexes.drop(columns="classe").to_file(SAIDA / "hexagonos_riqueza.gpkg", layer="hexagonos", driver="GPKG")
    with open(SAIDA / "estatisticas.txt", "w", encoding="utf-8") as fh:
        for k, v in est.items():
            fh.write(f"{k}: {v}\n")
        fh.write("\nclasses:\n")
        for i, (_, _, rot, _) in enumerate(CLASSES):
            fh.write(f"  {rot}: {(hexes['classe'] == i).sum()}\n")
        fh.write("\nhexágonos mais ricos:\n")
        for _, h in hexes.nlargest(10, "riqueza").iterrows():
            c = gpd.GeoSeries([h.geometry.centroid], crs=CRS_PROJ).to_crs(CRS_GEO)[0]
            fh.write(f"  {h['riqueza']:3d} espécies  {h['registros']:5d} registros  ({c.x:.2f}, {c.y:.2f})\n")
    print(open(SAIDA / "estatisticas.txt", encoding="utf-8").read())

    a4 = (11.69, 8.27)
    fig_mapa = plt.figure(figsize=a4)
    desenha_mapa(fig_mapa, hexes, ufs, mg, ucs, pts, est)
    fig_mapa.savefig(SAIDA / "mapa_mamiferos_mg.png", dpi=300, facecolor="white")

    # junta a página de texto (ReportLab) com a do mapa (Matplotlib)
    with tempfile.TemporaryDirectory() as tmp:
        texto_pdf = Path(tmp) / "texto.pdf"
        mapa_pdf = Path(tmp) / "mapa.pdf"
        pagina_texto(texto_pdf, est)
        fig_mapa.savefig(mapa_pdf, facecolor="white")
        with pymupdf.open(texto_pdf) as doc, pymupdf.open(mapa_pdf) as mapa:
            if len(doc) != 1:
                raise RuntimeError("o texto passou de uma página")
            doc.insert_pdf(mapa)
            doc.save(ENTREGA, garbage=3, deflate=True)


if __name__ == "__main__":
    main()
