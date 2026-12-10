# -*- coding: utf-8 -*-
"""
DEC7523 Modelagem e Simulação - Trabalho 2 - Parte 2: testes do modelo

Executa os experimentos com o modelo de roteador (roteador_simpy.py), com
10 replicações por cenário, e grava na pasta "resultados":
  - exp1_carga_resumo.txt / exp1_carga_replicacoes.txt
  - exp2_buffer_resumo.txt / exp2_buffer_replicacoes.txt
  - exp3_melhoria_resumo.txt / exp3_melhoria_replicacoes.txt
  - gráficos PNG (se o matplotlib estiver instalado)

Experimento 1: carga de entrada baixa, média, alta e altíssima.
Experimento 2: tamanho do buffer, de zero a infinito, sob carga alta e altíssima.
Experimento 3: roteador original x roteador melhorado (crossbar + prioridade para
               a voz + descarte seletivo), adicionando uma alteração por vez.

Uso:
    python experimentos.py                 # todos os experimentos
    python experimentos.py carga           # só o experimento 1
    python experimentos.py buffer          # só o experimento 2
    python experimentos.py melhoria        # só o experimento 3
    python experimentos.py --paralelo      # usa todos os núcleos do processador
    python experimentos.py --rep 10 --tempo 10

Para os gráficos:  python -m pip install matplotlib
"""
from __future__ import annotations

import argparse
import math
import os
import sys
import time
from dataclasses import replace

from roteador_simpy import Config, simular, tamanho_medio

PASTA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "resultados")

# Níveis de carga (rho = carga oferecida a cada porta de saída)
CARGAS = [("Baixa", 0.30), ("Média", 0.70), ("Alta", 0.95), ("Altíssima", 1.20)]
# Tamanhos de buffer testados (pacotes, aplicados à entrada e à saída); None = infinito
BUFFERS = [0, 8, 32, 64, 256, None]
CARGAS_BUFFER = [0.95, 1.20]
# Experimento 3: alterações acrescentadas uma a uma ao roteador original
VARIANTES = [
    ("Original", dict()),
    ("+ Crossbar", dict(comutacao="crossbar")),
    ("+ Crossbar + Prioridade", dict(comutacao="crossbar", escalonador="PRIORIDADE")),
    ("Melhorado", dict(comutacao="crossbar", escalonador="PRIORIDADE", expulsao_voz=True)),
]

# Quantis t de Student (0,975) para o intervalo de confiança de 95%
T975 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306,
        9: 2.262, 10: 2.228, 11: 2.201, 12: 2.179, 13: 2.160, 14: 2.145, 15: 2.131,
        16: 2.120, 17: 2.110, 18: 2.101, 19: 2.093, 20: 2.086, 21: 2.080, 22: 2.074,
        23: 2.069, 24: 2.064, 25: 2.060, 26: 2.056, 27: 2.052, 28: 2.048, 29: 2.045,
        30: 2.042}

# chave: (rótulo, formato)
METRICAS = {
    "gerados": ("Pacotes gerados", "{:.0f}"),
    "perda_pct": ("Perda total (%)", "{:.3f}"),
    "perda_entrada_pct": ("Perda entrada (%)", "{:.3f}"),
    "perda_saida_pct": ("Perda saída (%)", "{:.3f}"),
    "perda_voz_pct": ("Perda voz (%)", "{:.3f}"),
    "perda_dados_pct": ("Perda dados (%)", "{:.3f}"),
    "retidos_pct": ("Retidos no fim (%)", "{:.3f}"),
    "atraso_medio_ms": ("Atraso médio", "{:.3f}"),
    "atraso_p95_ms": ("Atraso p95", "{:.3f}"),
    "atraso_voz_medio_ms": ("Voz: médio", "{:.3f}"),
    "atraso_voz_p95_ms": ("Voz: p95", "{:.3f}"),
    "atraso_dados_medio_ms": ("Dados: médio", "{:.3f}"),
    "espera_entrada_ms": ("Fila entrada", "{:.3f}"),
    "espera_comutacao_ms": ("Espera comutação", "{:.3f}"),
    "espera_saida_ms": ("Fila saída", "{:.3f}"),
    "jitter_voz_ms": ("Voz: desvio", "{:.3f}"),
    "carga_oferecida_mbps": ("Oferecida (Mbps)", "{:.2f}"),
    "vazao_total_mbps": ("Vazão (Mbps)", "{:.3f}"),
    "util_saida_media": ("Util. saídas", "{:.3f}"),
    "util_comutacao": ("Util. comutação", "{:.3f}"),
    "fila_media_entrada": ("Fila méd. entrada", "{:.3f}"),
    "fila_media_saida": ("Fila méd. saída", "{:.3f}"),
}

TABELAS = [
    ("Perdas de pacotes (Retidos = pacotes que ainda estavam no roteador no fim da simulação)",
     ["gerados", "perda_pct", "perda_entrada_pct", "perda_saida_pct", "perda_voz_pct",
      "perda_dados_pct", "retidos_pct"]),
    ("Atraso no roteador (ms)", ["atraso_medio_ms", "atraso_p95_ms", "atraso_voz_medio_ms",
                                 "atraso_voz_p95_ms", "atraso_dados_medio_ms"]),
    ("Composição do atraso: tempo médio de espera em cada etapa (ms)",
     ["espera_entrada_ms", "espera_comutacao_ms", "espera_saida_ms", "jitter_voz_ms"]),
    ("Vazão e ocupação dos recursos (filas em pacotes)",
     ["carga_oferecida_mbps", "vazao_total_mbps", "util_saida_media", "util_comutacao",
      "fila_media_entrada", "fila_media_saida"]),
]

COLUNAS_REPLICACAO = ["gerados", "perda_pct", "perda_entrada_pct", "perda_saida_pct", "retidos_pct",
                      "atraso_medio_ms", "atraso_voz_medio_ms", "atraso_voz_p95_ms",
                      "vazao_total_mbps", "util_saida_media", "util_comutacao",
                      "fila_media_saida"]


# =============================================================================
# Execução das replicações
# =============================================================================
def _rodar(cfg: Config) -> dict:
    r = simular(cfg)
    g = r["gerados"] or 1
    r["perda_entrada_pct"] = 100.0 * r["desc_entrada"] / g
    r["perda_saida_pct"] = 100.0 * r["desc_saida"] / g
    r["retidos_pct"] = 100.0 * r["em_transito"] / g
    r["util_saida_media"] = sum(r["util_saida"]) / len(r["util_saida"])
    r["carga_oferecida_mbps"] = sum(r["carga_oferecida_saida"]) * cfg.taxa_enlace / 1e6
    return r


def executar(cenarios, n_rep, paralelo=False):
    """cenarios: lista de (rótulo, Config). A replicação k usa a semente k em todos
    os cenários (números aleatórios comuns), o que torna a comparação mais justa."""
    tarefas = [(rot, replace(cfg, semente=s)) for rot, cfg in cenarios for s in range(1, n_rep + 1)]
    inicio = time.time()
    if paralelo:
        from concurrent.futures import ProcessPoolExecutor
        with ProcessPoolExecutor() as ex:
            saidas = list(ex.map(_rodar, [c for _, c in tarefas]))
    else:
        saidas = []
        for k, (rot, cfg) in enumerate(tarefas, 1):
            print(f"\r  [{k}/{len(tarefas)}] {rot} - replicação {cfg.semente}".ljust(70), end="", flush=True)
            saidas.append(_rodar(cfg))
        print()
    print(f"  {len(tarefas)} simulações em {time.time() - inicio:.1f} s")
    dados = {rot: [] for rot, _ in cenarios}
    for (rot, _), r in zip(tarefas, saidas):
        dados[rot].append(r)
    return dados


def resumo(valores):
    """Média, desvio padrão e meia-largura do IC 95% (t de Student)."""
    n = len(valores)
    m = sum(valores) / n
    if n < 2:
        return m, float("nan"), float("nan")
    s = math.sqrt(sum((x - m) ** 2 for x in valores) / (n - 1))
    return m, s, T975.get(n - 1, 1.96) * s / math.sqrt(n)


def media_metrica(dados, rotulo, chave):
    return resumo([r[chave] for r in dados[rotulo]])[0]


def serie(dados, rotulos, chave):
    """Médias e meias-larguras do IC de uma métrica, na ordem dos rótulos."""
    medias, ics = [], []
    for rot in rotulos:
        m, _, hw = resumo([r[chave] for r in dados[rot]])
        medias.append(m)
        ics.append(hw)
    return medias, ics


# =============================================================================
# Arquivos TXT
# =============================================================================
def descrever_config(cfg: Config):
    b = lambda x: "infinito" if x is None else f"{x} pacotes"
    return [
        f"Roteador 3x3: enlaces de saída de {cfg.taxa_enlace / 1e6:.0f} Mbps, comutação por "
        f"{cfg.comutacao} a {cfg.taxa_comutacao / 1e6:.0f} Mbps",
        f"Buffers (padrão): entrada {b(cfg.buffer_entrada)}, saída {b(cfg.buffer_saida)}; "
        f"escalonador {cfg.escalonador}; descarte {cfg.descarte}",
        f"Tráfego: 3 fontes Poisson, destinos uniformes, {cfg.frac_voz:.0%} voz ({cfg.tam_voz} B) "
        f"e {1 - cfg.frac_voz:.0%} dados (64/576/1500 B); tamanho médio {tamanho_medio(cfg):.1f} B",
        f"Tempo simulado {cfg.tempo_sim:g} s por replicação, aquecimento de {cfg.aquecimento:g} s",
    ]


def tabela_txt(titulo, rotulos, dados, chaves):
    cab = ["Cenário"] + [METRICAS[c][0] for c in chaves]
    linhas = []
    for rot in rotulos:
        lin = [rot]
        for c in chaves:
            m, _, hw = resumo([r[c] for r in dados[rot]])
            fmt = METRICAS[c][1]
            lin.append(f"{fmt.format(m)} ± {fmt.format(hw)}")
        linhas.append(lin)
    larg = [max(len(cab[i]), *(len(l[i]) for l in linhas)) for i in range(len(cab))]
    sep = "-" * (sum(larg) + 3 * (len(larg) - 1))
    out = [titulo, sep,
           " | ".join(cab[i].ljust(larg[i]) if i == 0 else cab[i].rjust(larg[i]) for i in range(len(cab))),
           sep]
    for l in linhas:
        out.append(" | ".join(l[i].ljust(larg[i]) if i == 0 else l[i].rjust(larg[i]) for i in range(len(l))))
    out.append(sep)
    return "\n".join(out)


def gravar_resumo(nome, titulo, cfg_base, rotulos, dados, n_rep, notas=()):
    caminho = os.path.join(PASTA, nome)
    linhas = ["=" * 100, titulo, "=" * 100]
    linhas += descrever_config(cfg_base)
    linhas.append(f"Replicações: {n_rep} por cenário (sementes 1 a {n_rep}, as mesmas em todos os cenários)")
    linhas.append(f"Valores: média ± meia-largura do intervalo de confiança de 95% (t de Student, "
                  f"{n_rep - 1} graus de liberdade)")
    linhas += list(notas)
    linhas.append("")
    for tit, chaves in TABELAS:
        linhas.append(tabela_txt(tit, rotulos, dados, chaves))
        linhas.append("")
    with open(caminho, "w", encoding="utf-8") as f:
        f.write("\n".join(linhas))
    print(f"  gravado: {caminho}")


def gravar_replicacoes(nome, titulo, rotulos, dados):
    caminho = os.path.join(PASTA, nome)
    cab = ["Cenário", "Rep"] + COLUNAS_REPLICACAO
    linhas = []
    for rot in rotulos:
        for k, r in enumerate(dados[rot], 1):
            linhas.append([rot, str(k)] + [METRICAS.get(c, ("", "{:.3f}"))[1].format(r[c])
                                           for c in COLUNAS_REPLICACAO])
    larg = [max(len(cab[i]), *(len(l[i]) for l in linhas)) for i in range(len(cab))]
    fmt = lambda l: "  ".join(l[i].ljust(larg[i]) if i == 0 else l[i].rjust(larg[i]) for i in range(len(l)))
    with open(caminho, "w", encoding="utf-8") as f:
        f.write(titulo + " - resultados de cada replicação\n\n")
        f.write(fmt(cab) + "\n")
        f.write("\n".join(fmt(l) for l in linhas) + "\n")
    print(f"  gravado: {caminho}")


# =============================================================================
# Gráficos
# =============================================================================
AZUL, LARANJA, AQUA, AMARELO = "#257de0", "#f47230", "#00b894", "#f2a600"
TXT1, TXT2, GRADE = "#191919", "#666666", "#e3e3e3"


def _plt():
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.ticker import FuncFormatter
    except ImportError:
        print("  (matplotlib não instalado: gráficos não gerados. "
              "Instale com: python -m pip install matplotlib)")
        return None, None
    plt.rcParams.update({
        "font.size": 9.5, "font.family": "DejaVu Sans",
        "axes.edgecolor": "#9a9a9a", "axes.linewidth": 0.8, "axes.labelcolor": TXT1,
        "axes.titlesize": 10.5, "axes.titleweight": "bold", "axes.titlecolor": TXT1,
        "axes.titlelocation": "left", "axes.spines.top": False, "axes.spines.right": False,
        "axes.grid": True, "axes.grid.axis": "y", "grid.color": GRADE, "grid.linewidth": 0.7,
        "axes.axisbelow": True, "xtick.color": TXT2, "ytick.color": TXT2,
        "xtick.major.size": 0, "legend.frameon": False, "legend.fontsize": 8.5,
        "savefig.dpi": 200, "savefig.bbox": "tight", "savefig.facecolor": "white",
    })
    virgula = FuncFormatter(lambda v, _: f"{v:g}".replace(".", ","))
    return plt, virgula


def _num(v, casas=2):
    return f"{v:.{casas}f}".replace(".", ",")


def _subtitulo(ax, texto):
    ax.text(0, 1.02, texto, transform=ax.transAxes, fontsize=8, color=TXT2, va="bottom")


def barras_agrupadas(ax, categorias, series, casas=2):
    """series: lista de (nome, medias, ics, cor)."""
    n = len(series)
    larg = 0.78 / n
    topo = 0
    for k, (nome, medias, ics, cor) in enumerate(series):
        xs = [i - 0.39 + larg * (k + 0.5) for i in range(len(categorias))]
        ics_ok = [0 if (ic != ic) else ic for ic in ics]   # NaN -> 0
        ax.bar(xs, medias, width=larg, color=cor, edgecolor="white", linewidth=1.2, label=nome,
               yerr=ics_ok, error_kw=dict(ecolor=TXT1, elinewidth=0.8, capsize=2.5, capthick=0.8))
        for x, m, ic in zip(xs, medias, ics_ok):
            ax.annotate(_num(m, casas), (x, m + ic), xytext=(0, 2.5), textcoords="offset points",
                        ha="center", va="bottom", fontsize=7.5, color=TXT1)
            topo = max(topo, m + ic)
    ax.set_xticks(range(len(categorias)))
    ax.set_xticklabels(categorias)
    ax.set_ylim(0, topo * 1.18 if topo > 0 else 1)


def graficos_carga(dados, rotulos, n_rep):
    plt, virgula = _plt()
    if plt is None:
        return
    cats = [f"{nome}\nρ = {_num(rho)}" for nome, rho in CARGAS]
    sub = f"{n_rep} replicações por cenário; barras de erro: IC 95%"

    def salvar(fig, nome):
        caminho = os.path.join(PASTA, nome)
        fig.savefig(caminho)
        plt.close(fig)
        print(f"  gravado: {caminho}")

    # 1) atraso por classe de tráfego
    fig, ax = plt.subplots(figsize=(6.4, 3.6))
    m_v, ic_v = serie(dados, rotulos, "atraso_voz_medio_ms")
    m_d, ic_d = serie(dados, rotulos, "atraso_dados_medio_ms")
    barras_agrupadas(ax, cats, [("Voz", m_v, ic_v, AZUL), ("Dados", m_d, ic_d, LARANJA)])
    ax.set_title("Atraso médio no roteador por nível de carga", pad=16)
    _subtitulo(ax, sub)
    ax.set_ylabel("Atraso médio (ms)")
    ax.yaxis.set_major_formatter(virgula)
    ax.legend(loc="upper left")
    salvar(fig, "graf_carga_atraso.png")

    # 2) composição do atraso (participação de cada etapa)
    fig, ax = plt.subplots(figsize=(6.4, 3.8))
    tot, _ = serie(dados, rotulos, "atraso_medio_ms")
    ent, _ = serie(dados, rotulos, "espera_entrada_ms")
    com, _ = serie(dados, rotulos, "espera_comutacao_ms")
    sai, _ = serie(dados, rotulos, "espera_saida_ms")
    serv = [t - a - b - c for t, a, b, c in zip(tot, ent, com, sai)]
    partes = [("Fila de entrada", ent, AZUL), ("Espera pela comutação", com, LARANJA),
              ("Fila de saída", sai, AQUA), ("Processamento e transmissão", serv, AMARELO)]
    base = [0.0] * len(cats)
    for nome, vals, cor in partes:
        pct = [100 * v / t for v, t in zip(vals, tot)]
        ax.bar(range(len(cats)), pct, bottom=base, width=0.55, color=cor, edgecolor="white",
               linewidth=1.5, label=nome)
        base = [b + p for b, p in zip(base, pct)]
    for i, t in enumerate(tot):
        ax.text(i, 101.5, f"total {_num(t)} ms", ha="center", va="bottom", fontsize=7.5, color=TXT1)
    ax.set_xticks(range(len(cats)))
    ax.set_xticklabels(cats)
    ax.set_ylim(0, 110)
    ax.set_yticks([0, 25, 50, 75, 100])
    ax.set_ylabel("Participação no atraso médio (%)")
    ax.set_title("Onde o pacote espera dentro do roteador", pad=16)
    _subtitulo(ax, f"Média de {n_rep} replicações; acima de cada barra, o atraso médio total")
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.2), ncol=2)
    salvar(fig, "graf_carga_composicao_atraso.png")

    # 3) perdas por local
    fig, ax = plt.subplots(figsize=(6.4, 3.6))
    m_e, ic_e = serie(dados, rotulos, "perda_entrada_pct")
    m_s, ic_s = serie(dados, rotulos, "perda_saida_pct")
    barras_agrupadas(ax, cats, [("Na porta de entrada", m_e, ic_e, AZUL),
                                ("Na porta de saída", m_s, ic_s, LARANJA)])
    ax.set_title("Pacotes descartados por nível de carga", pad=16)
    _subtitulo(ax, sub)
    ax.set_ylabel("Pacotes descartados (% dos gerados)")
    ax.yaxis.set_major_formatter(virgula)
    ax.legend(loc="upper left")
    salvar(fig, "graf_carga_perda.png")

    # 4) vazão
    fig, ax = plt.subplots(figsize=(6.4, 3.6))
    m_o, ic_o = serie(dados, rotulos, "carga_oferecida_mbps")
    m_t, ic_t = serie(dados, rotulos, "vazao_total_mbps")
    barras_agrupadas(ax, cats, [("Tráfego oferecido", m_o, ic_o, AZUL),
                                ("Vazão entregue", m_t, ic_t, LARANJA)], casas=1)
    ax.axhline(30, color=TXT2, linewidth=0.9, linestyle=(0, (4, 3)))
    ax.text(0.75, 30.6, "capacidade total de saída (3 × 10 Mbps)", fontsize=7.5, color=TXT2,
            va="bottom", ha="center")
    ax.set_title("Tráfego oferecido e vazão do roteador", pad=16)
    _subtitulo(ax, sub)
    ax.set_ylabel("Mbps")
    ax.yaxis.set_major_formatter(virgula)
    ax.set_ylim(0, 46)
    ax.legend(loc="upper left")
    salvar(fig, "graf_carga_vazao.png")

    # 5) utilização
    fig, ax = plt.subplots(figsize=(6.4, 3.6))
    m_u, ic_u = serie(dados, rotulos, "util_saida_media")
    m_c, ic_c = serie(dados, rotulos, "util_comutacao")
    barras_agrupadas(ax, cats, [("Enlaces de saída", m_u, ic_u, AZUL),
                                ("Elemento de comutação", m_c, ic_c, LARANJA)])
    ax.set_title("Utilização dos recursos por nível de carga", pad=16)
    _subtitulo(ax, sub)
    ax.set_ylabel("Utilização (fração do tempo ocupado)")
    ax.yaxis.set_major_formatter(virgula)
    ax.set_ylim(0, 1.22)
    ax.legend(loc="upper left")
    salvar(fig, "graf_carga_utilizacao.png")


def graficos_buffer(dados, n_rep):
    plt, virgula = _plt()
    if plt is None:
        return
    from matplotlib.lines import Line2D
    cats = ["∞" if b is None else str(b) for b in BUFFERS]
    xs = list(range(len(BUFFERS)))
    cores = [AZUL, LARANJA]
    alcas = [Line2D([], [], color=c, linewidth=2, marker="o", markersize=6, markeredgecolor="white",
                    markeredgewidth=1.5, label=f"ρ = {_num(rho)}") for rho, c in zip(CARGAS_BUFFER, cores)]

    def linhas(ax, chave):
        for rho, cor in zip(CARGAS_BUFFER, cores):
            rots = [rotulo_buffer(rho, b) for b in BUFFERS]
            m, ic = serie(dados, rots, chave)
            ic = [0 if (v != v) else v for v in ic]
            ax.errorbar(xs, m, yerr=ic, color=cor, linewidth=2, marker="o", markersize=6,
                        markeredgecolor="white", markeredgewidth=1.5, capsize=2.5,
                        elinewidth=0.8, ecolor=TXT1, label=f"ρ = {_num(rho)}")
        ax.set_xticks(xs)
        ax.set_xticklabels(cats)
        ax.set_xlabel("Tamanho do buffer em cada porta de entrada e de saída (pacotes)")

    def salvar(fig, nome):
        caminho = os.path.join(PASTA, nome)
        fig.savefig(caminho)
        plt.close(fig)
        print(f"  gravado: {caminho}")

    sub = f"{n_rep} replicações por cenário; barras de erro: IC 95%"

    fig, ax = plt.subplots(figsize=(6.4, 3.6))
    linhas(ax, "perda_pct")
    ax.set_title("Perda de pacotes em função do tamanho do buffer", pad=16)
    _subtitulo(ax, sub)
    ax.set_ylabel("Pacotes descartados (%)")
    ax.yaxis.set_major_formatter(virgula)
    ax.set_ylim(0, 78)
    ax.legend(handles=alcas, loc="upper right")
    # buffer infinito com rho > 1: nada é descartado, mas a fila cresce sem limite
    ret = media_metrica(dados, rotulo_buffer(1.20, None), "retidos_pct")
    ax.annotate(f"buffer infinito com ρ = 1,2: nenhum descarte,\nmas {_num(ret, 1)}% dos pacotes "
                f"ainda estavam\nna fila no fim da simulação",
                xy=(5, 0.5), xytext=(4.9, 22), ha="right", va="bottom", fontsize=7.5, color=TXT1,
                arrowprops=dict(arrowstyle="-", color=TXT2, linewidth=0.8))
    salvar(fig, "graf_buffer_perda.png")

    fig, ax = plt.subplots(figsize=(6.4, 3.6))
    linhas(ax, "atraso_voz_p95_ms")
    ax.set_yscale("log")
    ax.yaxis.set_major_formatter(virgula)
    ax.axhline(150, color=TXT2, linewidth=0.9, linestyle=(0, (4, 3)))
    ax.text(-0.15, 135, "150 ms: atraso máximo recomendado para voz,\nfim a fim (ITU-T G.114)",
            fontsize=7.5, color=TXT2, va="top")
    ax.set_title("Atraso da voz (p95) por tamanho de buffer", pad=16)
    _subtitulo(ax, sub + "; eixo vertical em escala logarítmica")
    ax.set_ylabel("Atraso p95 da voz (ms)")
    ax.set_ylim(0.3, 6000)
    ax.legend(handles=alcas, loc="upper left")
    salvar(fig, "graf_buffer_atraso_voz.png")


# =============================================================================
# Experimentos
# =============================================================================
def rotulo_buffer(rho, b):
    return f"rho={rho:.2f} B={'inf' if b is None else b}"


def experimento_carga(args):
    print("\nExperimento 1 - variação da carga de entrada")
    base = Config(tempo_sim=args.tempo, aquecimento=args.aquecimento)
    cenarios = [(f"{nome} (rho={rho:.2f})", replace(base, rho=rho)) for nome, rho in CARGAS]
    rotulos = [r for r, _ in cenarios]
    dados = executar(cenarios, args.rep, args.paralelo)
    titulo = "EXPERIMENTO 1 - Desempenho do roteador sob carga baixa, média, alta e altíssima"
    gravar_resumo("exp1_carga_resumo.txt", titulo, base, rotulos, dados, args.rep, notas=[
        "rho = carga oferecida a cada porta de saída (tráfego oferecido / capacidade do enlace)",
        "Com rho > 1 o tráfego oferecido é maior que a capacidade: perdas são inevitáveis.",
    ])
    gravar_replicacoes("exp1_carga_replicacoes.txt", titulo, rotulos, dados)
    graficos_carga(dados, rotulos, args.rep)


def experimento_buffer(args):
    print("\nExperimento 2 - variação do tamanho do buffer")
    base = Config(tempo_sim=args.tempo, aquecimento=args.aquecimento)
    cenarios = [(rotulo_buffer(rho, b), replace(base, rho=rho, buffer_entrada=b, buffer_saida=b))
                for rho in CARGAS_BUFFER for b in BUFFERS]
    rotulos = [r for r, _ in cenarios]
    dados = executar(cenarios, args.rep, args.paralelo)
    titulo = "EXPERIMENTO 2 - Efeito do tamanho do buffer (de zero a infinito)"
    gravar_resumo("exp2_buffer_resumo.txt", titulo, base, rotulos, dados, args.rep, notas=[
        "B = tamanho do buffer (pacotes em espera) aplicado a todas as portas de entrada e de saída",
        "Com rho > 1 e buffer infinito não há regime permanente: a fila cresce sem limite e o",
        "atraso medido depende do tempo simulado.",
    ])
    gravar_replicacoes("exp2_buffer_replicacoes.txt", titulo, rotulos, dados)
    graficos_buffer(dados, args.rep)


def rotulo_melhoria(nome_carga, nome_var):
    return f"{nome_carga} | {nome_var}"


def graficos_melhoria(dados, n_rep):
    plt, virgula = _plt()
    if plt is None:
        return
    cats = [f"{nome}\nρ = {_num(rho)}" for nome, rho in CARGAS]
    comparar = [("Original", AZUL, "Original (barramento, FIFO, drop-tail)"),
                ("Melhorado", LARANJA, "Melhorado (crossbar, prioridade, descarte seletivo)")]

    def painel(ax, chave, titulo, ylabel, casas):
        series = []
        for var, cor, nome in comparar:
            m, ic = serie(dados, [rotulo_melhoria(c, var) for c, _ in CARGAS], chave)
            series.append((nome, m, ic, cor))
        barras_agrupadas(ax, cats, series, casas=casas)
        ax.set_title(titulo, fontsize=9.5, pad=6)
        ax.set_ylabel(ylabel)
        ax.yaxis.set_major_formatter(virgula)
        ax.tick_params(axis="x", labelsize=8)
        for t in ax.texts:
            t.set_fontsize(6.8)

    def figura(chaves, titulo, nome):
        fig, axs = plt.subplots(1, 2, figsize=(9.2, 3.6))
        for ax, (chave, tit, yl, casas) in zip(axs, chaves):
            painel(ax, chave, tit, yl, casas)
        alcas, rots = axs[0].get_legend_handles_labels()
        fig.legend(alcas, rots, loc="lower center", ncol=2, bbox_to_anchor=(0.5, -0.06))
        fig.suptitle(titulo, x=0.01, ha="left", fontsize=10.5, fontweight="bold", color=TXT1)
        fig.text(0.01, 0.915, f"{n_rep} replicações por cenário; barras de erro: IC 95%",
                 fontsize=8, color=TXT2)
        fig.tight_layout(rect=(0, 0.04, 1, 0.92))
        caminho = os.path.join(PASTA, nome)
        fig.savefig(caminho)
        plt.close(fig)
        print(f"  gravado: {caminho}")

    figura([("atraso_voz_medio_ms", "Atraso médio da voz", "ms", 1),
            ("perda_voz_pct", "Perda de pacotes de voz", "% dos pacotes de voz", 1)],
           "Tráfego de voz: roteador original x melhorado", "graf_melhoria_voz.png")
    figura([("atraso_dados_medio_ms", "Atraso médio dos dados", "ms", 1),
            ("perda_dados_pct", "Perda de pacotes de dados", "% dos pacotes de dados", 1)],
           "Tráfego de dados: roteador original x melhorado", "graf_melhoria_dados.png")


def experimento_melhoria(args):
    print("\nExperimento 3 - roteador original x melhorado")
    base = Config(tempo_sim=args.tempo, aquecimento=args.aquecimento)
    cenarios = [(rotulo_melhoria(nc, nv), replace(base, rho=rho, **kw))
                for nc, rho in CARGAS for nv, kw in VARIANTES]
    rotulos = [r for r, _ in cenarios]
    dados = executar(cenarios, args.rep, args.paralelo)
    titulo = "EXPERIMENTO 3 - Roteador original x roteador melhorado (uma alteração por vez)"
    gravar_resumo("exp3_melhoria_resumo.txt", titulo, base, rotulos, dados, args.rep, notas=[
        "Original              : comutação por barramento (30 Mbps), escalonador FIFO, descarte drop-tail",
        "+ Crossbar            : troca o barramento por crossbar (30 Mbps por ponto de cruzamento)",
        "+ Crossbar + Prioridade: além do crossbar, fila de prioridade estrita para a voz na saída",
        "Melhorado             : crossbar + prioridade + descarte seletivo (com o buffer de saída cheio,",
        "                        a voz que chega toma o lugar do último pacote de dados da fila)",
        "Cargas: Baixa rho=0.30, Média rho=0.70, Alta rho=0.95, Altíssima rho=1.20",
    ])
    gravar_replicacoes("exp3_melhoria_replicacoes.txt", titulo, rotulos, dados)
    graficos_melhoria(dados, args.rep)


def main():
    p = argparse.ArgumentParser(description="Experimentos do Trabalho 2 (roteador em SimPy)")
    p.add_argument("qual", nargs="?", default="todos", choices=["todos", "carga", "buffer", "melhoria"])
    p.add_argument("--rep", type=int, default=10, help="replicações por cenário (padrão 10)")
    p.add_argument("--tempo", type=float, default=10.0, help="tempo simulado por replicação (s)")
    p.add_argument("--aquecimento", type=float, default=1.0, help="aquecimento (s)")
    p.add_argument("--paralelo", action="store_true", help="roda as replicações em paralelo")
    args = p.parse_args()
    os.makedirs(PASTA, exist_ok=True)
    if args.qual in ("todos", "carga"):
        experimento_carga(args)
    if args.qual in ("todos", "buffer"):
        experimento_buffer(args)
    if args.qual in ("todos", "melhoria"):
        experimento_melhoria(args)
    print(f"\nPronto. Resultados em: {PASTA}")


if __name__ == "__main__":
    main()
