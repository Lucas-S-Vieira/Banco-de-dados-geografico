# Mapa temático: onde Minas Gerais conhece seus mamíferos?

Entrega do **Exercício de criação de mapa temático** de CSI803 – Banco de Dados Geográficos (UFOP, Prof. Bruno R. Monteiro).

Grupo: Edson Paschoal Neto (22.1.8003), Gabriel Soares Avelino (22.1.8114), Gustavo Guimarães de Oliveira Dias (22.2.8020) e Lucas Salgado Vieira (22.2.8083).

**Arquivo de entrega:** [`Mapa_tematico_mamiferos_MG.pdf`](Mapa_tematico_mamiferos_MG.pdf), com 2 páginas A4 em paisagem (página 1: fonte, preparação e interpretação; página 2: mapa).

![Mapa](saida/mapa_mamiferos_mg.png)

## O que o mapa mostra

O mapa mostra a riqueza de espécies nativas de mamíferos com registro no GBIF, por hexágono de 25 km. Ele revela **onde há esforço de registro**, e não a distribuição real das espécies: 76,3% dos hexágonos não têm nenhum registro, e as maiores riquezas ficam em Viçosa (universidade) e em torno de UCs de proteção integral.

## Dados

| Dado | Fonte | Onde está |
|---|---|---|
| Ocorrências de mamíferos | GBIF.org, download de 23/11/2026, DOI [10.15468/dl.k5vaf5](https://doi.org/10.15468/dl.k5vaf5) (CC BY 4.0) | `../dados/tratados/ocorrencia_mamifero.csv`, `taxon.csv` (tratados por `../scripts/preparar_dados.py`) |
| Unidades de conservação | IDE-Sisema/SEMAD-MG (IEF e ICMBio) | `../dados/tratados/unidade_conservacao.csv` |
| Limite de MG e dos estados vizinhos | IBGE, [API de malhas v3](https://servicodados.ibge.gov.br/api/docs/malhas?versao=3), malha de UFs, qualidade intermediária, baixada em 07/12/2026 | `dados/ufs_brasil_ibge.geojson` |

URL usada para baixar a malha do IBGE:

```
https://servicodados.ibge.gov.br/api/v3/malhas/paises/BR?intrarregiao=UF&formato=application/vnd.geo%2Bjson&qualidade=intermediaria
```

## Procedimento (`gerar_mapa.py`)

1. Une as ocorrências à tabela de táxons (`taxon_key`) e remove os registros sem espécie (1.775).
2. Remove 12 espécies domésticas, exóticas ou de cativeiro (254 registros), entre elas *Bos taurus*, *Sus scrofa*, *Canis familiaris*, *Felis catus*, *Equus caballus*, *Panthera leo*, *Lepus europaeus*, *Mus musculus* e *Rattus* spp.
3. Reprojeta tudo para SIRGAS 2000 / Policônica do Brasil (EPSG:5880).
4. Recorta os pontos pelo polígono de MG do IBGE. O tratamento anterior usava só um retângulo envolvente, e esse recorte remove mais 274 pontos de estados vizinhos. Restam 11.009 registros de 236 espécies.
5. Gera uma grade de hexágonos de topo plano com 25 km entre lados opostos (cerca de 541 km²), recortada pelo limite estadual (1.206 células).
6. Conta as espécies distintas por hexágono e classifica em 6 faixas manuais: 0, 1–2, 3–5, 6–10, 11–20 e 21 ou mais.
7. Desenha o mapa com as UCs de proteção integral (PAR, ESEC, REBIO, MONA e RVS) em contorno, além de legenda, escala, norte e fontes. Também gera a página de texto com os números calculados.

Saídas em `saida/`:
- `mapa_mamiferos_mg.png`: o mapa em 300 dpi;
- `hexagonos_riqueza.gpkg`: a grade com `riqueza`, `registros`, `faixa` e `toca_uc_pi`, para abrir no QGIS;
- `estatisticas.txt`: os números citados no texto.

## Como reproduzir

Na raiz do repositório:

```bash
pip install -r mapa_tematico/requirements.txt
python mapa_tematico/gerar_mapa.py
```
